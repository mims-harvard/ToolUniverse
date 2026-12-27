import json
import requests
from typing import Any, Dict, Optional
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tooluniverse.tool_registry import register_tool
from tooluniverse.base_rest_tool import BaseRESTTool
from tooluniverse.species_forms import SCIENTIFIC, species_params
from tooluniverse.exceptions import (
    ToolError,
    ToolAuthError,
    ToolRateLimitError,
    ToolUnavailableError,
    ToolValidationError,
    ToolConfigError,
    ToolDependencyError,
    ToolServerError,
)


def _encode_error_message(payload: Dict[str, Any]) -> str:
    """ENCODE's error document, as one line."""
    code = payload.get("code")
    title = payload.get("title") or "Error"
    detail = payload.get("description") or payload.get("detail") or ""
    return f"{code} {title}: {detail}".strip()


def _is_encode_error_document(parsed: Any) -> bool:
    """True for ENCODE's error documents.

    ENCODE names the classes of whatever it serves in `@type`: a file is
    ["File", "Item"], an experiment ["Experiment", "Dataset", "Item"], and an
    error ["HTTPNotFound", "Error"]. A real object never lists "Error" there,
    which is why this keys off @type rather than off the body's own `status`
    -- that field carries the object's lifecycle state for real resources
    ("released", "archived"), not a call outcome.
    """
    if not isinstance(parsed, dict):
        return False
    types = parsed.get("@type")
    return isinstance(types, list) and "Error" in types


def _http_get(
    url: str,
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    req = Request(url, headers=headers or {})
    try:
        with urlopen(req, timeout=timeout) as resp:
            data = resp.read()
            try:
                parsed = json.loads(data.decode("utf-8", errors="ignore"))
            except Exception:
                return {"raw": data.decode("utf-8", errors="ignore")}
    except HTTPError as e:
        # ENCODE serves some real payloads with a non-200 status, so the body
        # is read rather than re-raised.
        try:
            data = e.read()
            parsed = json.loads(data.decode("utf-8", errors="ignore"))
        except Exception:
            # If we can't parse, re-raise the original error
            raise
    # ...but it also answers a missing accession with an error document, and
    # returning that as the resource told the caller status: "success" and
    # handed it {"@type": ["HTTPNotFound", "Error"], "status": "error",
    # "code": 404, "title": "Not Found", ...} to read as a file or experiment.
    if _is_encode_error_document(parsed):
        # ToolUnavailableError rather than a new exception class: it is what
        # _handle_encode_error already maps "404" and "not found" to, and the
        # callers' existing `except Exception` turns it into an error envelope.
        raise ToolUnavailableError(_encode_error_message(parsed))
    return parsed


# Top-level keys in an ENCODE `/search/` response that describe the search
# UI/facet machinery (available filter options across the *entire* ENCODE
# database) rather than the query results themselves. They add tens of KB per
# call and are irrelevant to a caller just looking for matching experiments.
_ENCODE_SEARCH_UI_KEYS = {
    "@context",
    "@id",
    "columns",
    "facets",
    "facet_groups",
    "non_sortable",
    "filters",
    "clear_filters",
    "sort",
    "actions",
    "views",
}


# Fields ENCODE gives every record type.
_PARAM_MAP_ALL = {
    "biosample_type": "biosample_ontology.classification",
    "biosample_term": "biosample_ontology.term_name",
    "biosample": "biosample_ontology.term_name",
    "biosample_term_name": "biosample_ontology.term_name",
    "target": "target.label",
}

# Fields whose name depends on the record type being searched.
_PARAM_MAP_BY_TYPE = {
    "Experiment": {
        "organism": "replicates.library.biosample.donor.organism.scientific_name",
    },
    "File": {
        "organism": "replicates.library.biosample.donor.organism.scientific_name",
    },
    "Biosample": {
        "organism": "organism.scientific_name",
        "treatment": "treatments.treatment_term_name",
    },
}


def _trim_encode_search_response(data: Any) -> Any:
    """Strip search-UI metadata and per-item compliance `audit` blocks.

    ENCODE's raw `/search/` JSON is meant to drive their web UI: besides the
    matching records (`@graph`), every response repeats the full facet/column
    schema for the whole database, and every matched record carries a nested
    `audit` block of internal QC/compliance notices. None of that is needed to
    answer "which experiments match this query" and can turn a handful of
    real hits into a 100KB+ payload for a caller.
    """
    if not isinstance(data, dict):
        return data
    # `data` is a freshly-parsed JSON object owned solely by this call, so
    # it's safe (and avoids copying every key/record) to strip it in place
    # rather than rebuilding a new dict/list.
    for key in _ENCODE_SEARCH_UI_KEYS:
        data.pop(key, None)
    graph = data.get("@graph")
    if isinstance(graph, list):
        for item in graph:
            if isinstance(item, dict):
                item.pop("audit", None)
        if data.get("total") == 0 or (not graph and "total" not in data):
            data["notification"] = (
                "No matching ENCODE records for this query. ENCODE search "
                "fields require exact values (e.g. target.label must be the "
                "official gene symbol; biosample_ontology.term_name must be "
                "an exact ontology term such as 'K562', not a loose synonym)."
            )
    return data


def _handle_encode_error(exception: Exception) -> ToolError:
    """Shared error handler for all ENCODE tools - eliminates code duplication."""
    error_str = str(exception).lower()
    if any(
        kw in error_str
        for kw in ["auth", "unauthorized", "401", "403", "api key", "token"]
    ):
        return ToolAuthError(f"Authentication failed: {exception}")
    elif any(
        kw in error_str for kw in ["rate limit", "429", "quota", "limit exceeded"]
    ):
        return ToolRateLimitError(f"Rate limit exceeded: {exception}")
    elif any(
        kw in error_str
        for kw in [
            "unavailable",
            "timeout",
            "connection",
            "network",
            "not found",
            "404",
        ]
    ):
        return ToolUnavailableError(f"Tool unavailable: {exception}")
    elif any(
        kw in error_str for kw in ["validation", "invalid", "schema", "parameter"]
    ):
        return ToolValidationError(f"Validation error: {exception}")
    elif any(kw in error_str for kw in ["config", "configuration", "setup"]):
        return ToolConfigError(f"Configuration error: {exception}")
    elif any(kw in error_str for kw in ["import", "module", "dependency", "package"]):
        return ToolDependencyError(f"Dependency error: {exception}")
    else:
        return ToolServerError(f"Unexpected error: {exception}")


@register_tool(
    "ENCODESearchTool",
    config={
        "name": "ENCODE_search_experiments",
        "type": "ENCODESearchTool",
        "description": "Search ENCODE experiments",
        "parameter": {
            "type": "object",
            "properties": {
                "assay_title": {"type": "string"},
                "target": {"type": "string"},
                "organism": {"type": "string"},
                "status": {"type": "string", "default": "released"},
                "limit": {"type": "integer", "default": 10},
            },
        },
        "settings": {"base_url": "https://www.encodeproject.org", "timeout": 30},
    },
)
class ENCODESearchTool:
    """
    Generic search tool for ENCODE database.

    Searches experiments, files, or biosamples depending on search_type in config.
    Consolidates ENCODESearchTool, ENCODEFilesTool, and ENCODESearchBiosamplesTool.
    """

    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def handle_error(self, exception: Exception) -> ToolError:
        """Classify exceptions into structured ToolError."""
        return _handle_encode_error(exception)

    @species_params(organism=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]):
        # Read from fields.endpoint or settings.base_url
        fields = self.tool_config.get("fields", {})
        settings = self.tool_config.get("settings", {})
        endpoint = fields.get(
            "endpoint",
            settings.get("base_url", "https://www.encodeproject.org/search/"),
        )
        # Extract base URL if endpoint includes /search/
        if endpoint.endswith("/search/"):
            base = endpoint[:-7]  # Remove "/search/"
        else:
            base = endpoint.rstrip("/")
        timeout = int(settings.get("timeout", 30))

        # Get search_type from config fields (default: Experiment)
        # This allows one tool class to handle Experiment, File, and Biosample searches
        search_type = fields.get("search_type", "Experiment")

        query: Dict[str, Any] = {"type": search_type, "format": "json"}

        # ENCODE keeps each record type's own fields: a Biosample carries
        # `organism.scientific_name` and `treatments.treatment_term_name`,
        # while `replicates.library...` exists only on an Experiment. Sending
        # an Experiment field with type=Biosample matches nothing at all --
        # ENCODE_search_biosamples answered "no results" for Homo sapiens,
        # of which there are 21,416. One map per record type.
        _param_map = dict(_PARAM_MAP_ALL)
        _param_map.update(_PARAM_MAP_BY_TYPE.get(search_type, {}))

        # Add all provided arguments to query (remapping as needed)
        for key, value in arguments.items():
            if value is None:
                continue
            mapped_key = _param_map.get(key, key)
            if key == "file_type" and " " not in str(value):
                # ENCODE's file_type is the detailed subtype ("bed narrowPeak",
                # "bed bed3+"); a plain format is file_format. file_type=bed
                # matched nothing, file_format=bed matches 737,668 files.
                mapped_key = "file_format"
            query[mapped_key] = value

        url = f"{base}/search/?{urlencode(query, doseq=True)}"
        try:
            data = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            note = None
            if (
                isinstance(data, dict)
                and data.get("total") == 0
                and "assay_title" in query
            ):
                # assay_title is ENCODE's narrow name ("TF ChIP-seq", "total
                # RNA-seq"); the family name a caller usually writes
                # ("ChIP-seq", "RNA-seq") lives in assay_term_name and matched
                # nothing as assay_title. Ask the other field before reporting
                # an empty answer, and say which field answered.
                retry = dict(query)
                retry["assay_term_name"] = retry.pop("assay_title")
                retried = _http_get(
                    f"{base}/search/?{urlencode(retry, doseq=True)}",
                    headers={"Accept": "application/json"},
                    timeout=timeout,
                )
                if isinstance(retried, dict) and retried.get("total"):
                    note = (
                        f"'{query['assay_title']}' is not one of ENCODE's "
                        "assay_title values, so it was read as the assay family "
                        "(assay_term_name), which is what matched. The "
                        "assay_title of these records is the narrower name, "
                        "e.g. 'TF ChIP-seq' or 'total RNA-seq'."
                    )
                    data, query = retried, retry
            answer = {
                "status": "success",
                "source": "ENCODE",
                "endpoint": "search",
                "query": query,
                "data": _trim_encode_search_response(data),
                "success": True,
            }
            if note:
                answer["note"] = note
            return answer
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "ENCODE",
                "endpoint": "search",
                "success": False,
            }


# Alias for backward compatibility - all search tools now use ENCODESearchTool
ENCODEFilesTool = ENCODESearchTool
ENCODESearchBiosamplesTool = ENCODESearchTool

# Register the aliases
register_tool("ENCODEFilesTool")(ENCODESearchTool)
register_tool("ENCODESearchBiosamplesTool")(ENCODESearchTool)


@register_tool("ENCODERESTTool")
class ENCODERESTTool(BaseRESTTool):
    """Generic REST tool for ENCODE detail endpoints."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        ENCODE uses custom _http_get helper, so we override the full run method.
        """
        url = None
        try:
            url = self._build_url(arguments)
            # Add format=json parameter for ENCODE
            url_with_format = f"{url}?format=json&frame=object"

            data = _http_get(
                url_with_format,
                headers={"Accept": "application/json"},
                timeout=self.timeout,
            )

            return {
                "status": "success",
                "data": data,
                "url": url,
            }

        except Exception as e:
            return {
                "status": "error",
                "error": f"ENCODE API error: {str(e)}",
                "url": url,
            }
