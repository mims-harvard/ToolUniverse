"""
AIRR Data Commons (ADC) Tool

Query the Adaptive Immune Receptor Repertoire (AIRR) Data Commons, a federated
network of public repositories of annotated BCR/antibody and TCR sequencing
studies that follow the AIRR Community data standard.

The ADC API (v1) is read-only and requires no authentication. This tool talks
to two of the public ADC repositories:
  - iReceptor Public Archive (IPA): https://ipa1.ireceptor.org/airr/v1
  - VDJServer Community Data Portal: https://vdjserver.org/airr/v1

Supported operations (one wrapper each):
  - search_repertoires    POST /repertoire  (study / subject / sample metadata)
  - search_rearrangements POST /rearrangement (annotated receptor sequences)
  - count_repertoires     POST /repertoire with a facet (grouped counts)
  - get_service_info      GET  /info        (repository + API version)

Reference: Christley et al., Front. Big Data 2020 (PMID: 33693414);
AIRR Data Commons API v1 (https://docs.airr-community.org).
"""

from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .species_forms import SCIENTIFIC, species_params
from .tool_registry import register_tool

# Public ADC repositories that require no authentication. The ADC is federated:
# these are two of the public repositories, not the whole Commons.
_REPOSITORIES = {
    "ireceptor": "https://ipa1.ireceptor.org/airr/v1",
    "vdjserver": "https://vdjserver.org/airr/v1",
}
_DEFAULT_REPOSITORY = "ireceptor"

_USER_AGENT = "ToolUniverse/1.0 (AIRR Data Commons client)"


def _build_filters(clauses: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Combine AIRR filter clauses with a logical AND.

    Each clause is already an AIRR filter object, e.g.
    {"op": "=", "content": {"field": "...", "value": "..."}}.
    Returns None when there are no clauses (an unfiltered query).
    """
    clauses = [c for c in clauses if c]
    if not clauses:
        return None
    if len(clauses) == 1:
        return clauses[0]
    return {"op": "and", "content": clauses}


def _eq(field: str, value: Any) -> Optional[Dict[str, Any]]:
    if value is None or value == "":
        return None
    return {"op": "=", "content": {"field": field, "value": value}}


def _contains(field: str, value: Any) -> Optional[Dict[str, Any]]:
    if value is None or value == "":
        return None
    return {"op": "contains", "content": {"field": field, "value": value}}


@register_tool("AIRRDataCommonsTool")
class AIRRDataCommonsTool(BaseTool):
    """Query the AIRR Data Commons public repositories (iReceptor / VDJServer)."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "search_repertoires")
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": _USER_AGENT, "Accept": "application/json"}
        )

    # ------------------------------------------------------------------ utils
    def _resolve_base_url(self, arguments: Dict[str, Any]):
        repo = (arguments.get("repository") or _DEFAULT_REPOSITORY).strip().lower()
        base = _REPOSITORIES.get(repo)
        if base is None:
            return None, {
                "status": "error",
                "error": (
                    f"Unknown repository '{repo}'. Supported: "
                    f"{', '.join(sorted(_REPOSITORIES))}."
                ),
            }
        return base, None

    def _post(self, base: str, endpoint: str, body: Dict[str, Any]):
        """POST a query; return (json, None) or (None, error_dict)."""
        try:
            resp = self.session.post(
                f"{base}/{endpoint}", json=body, timeout=self.timeout
            )
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"Request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as exc:
            return None, {"status": "error", "error": f"Request failed: {exc}"}
        if resp.status_code >= 400:
            detail = resp.text[:300] if resp.text else ""
            return None, {
                "status": "error",
                "error": f"HTTP {resp.status_code} from ADC API. {detail}".strip(),
            }
        try:
            return resp.json(), None
        except ValueError:
            return None, {
                "status": "error",
                "error": "ADC API returned a non-JSON response.",
            }

    @staticmethod
    def _clamp_size(value: Any, default: int = 10, hi: int = 1000) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            return default
        return max(1, min(n, hi))

    @staticmethod
    def _clamp_from(value: Any) -> int:
        try:
            n = int(value)
        except (TypeError, ValueError):
            return 0
        return max(0, n)

    def _repertoire_filters(self, arguments: Dict[str, Any]):
        """Build the filter object for a repertoire query.

        A caller-supplied raw `filters` object takes precedence over the
        convenience parameters; mixing is not attempted so the raw query stays
        exactly as written.
        """
        raw = arguments.get("filters")
        if isinstance(raw, dict) and raw:
            return raw
        clauses = [
            _eq("subject.species.label", arguments.get("species")),
            _eq("study.study_id", arguments.get("study_id")),
            _eq(
                "subject.diagnosis.disease_diagnosis.label",
                arguments.get("disease"),
            ),
            _contains("study.study_title", arguments.get("study_title_contains")),
        ]
        return _build_filters(clauses)

    # ------------------------------------------------------------- operations
    @species_params(species=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(arguments, dict):
            return {"status": "error", "error": "arguments must be an object"}
        if self.operation == "search_repertoires":
            return self._search_repertoires(arguments)
        if self.operation == "search_rearrangements":
            return self._search_rearrangements(arguments)
        if self.operation == "count_repertoires":
            return self._count_repertoires(arguments)
        if self.operation == "get_service_info":
            return self._get_service_info(arguments)
        return {
            "status": "error",
            "error": f"Unknown operation: {self.operation}",
        }

    def _search_repertoires(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        base, err = self._resolve_base_url(arguments)
        if err:
            return err
        body: Dict[str, Any] = {
            "size": self._clamp_size(arguments.get("size"), default=10),
            "from": self._clamp_from(arguments.get("from")),
        }
        filters = self._repertoire_filters(arguments)
        if filters:
            body["filters"] = filters
        data, err = self._post(base, "repertoire", body)
        if err:
            return err
        reps = data.get("Repertoire", []) if isinstance(data, dict) else []
        return {
            "status": "success",
            "data": reps,
            "metadata": {
                "repository": arguments.get("repository") or _DEFAULT_REPOSITORY,
                "returned": len(reps),
                "size": body["size"],
                "from": body["from"],
            },
        }

    def _search_rearrangements(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        base, err = self._resolve_base_url(arguments)
        if err:
            return err
        raw = arguments.get("filters")
        if isinstance(raw, dict) and raw:
            filters = raw
        else:
            clauses = [
                _eq("repertoire_id", arguments.get("repertoire_id")),
                _eq("junction_aa", arguments.get("junction_aa")),
                _contains("v_call", arguments.get("v_call_contains")),
                _contains("j_call", arguments.get("j_call_contains")),
            ]
            filters = _build_filters(clauses)
        if not filters:
            return {
                "status": "error",
                "error": (
                    "A rearrangement query needs at least one filter "
                    "(repertoire_id, junction_aa, v_call_contains, "
                    "j_call_contains, or a raw filters object). An unfiltered "
                    "rearrangement query would scan the whole repository."
                ),
            }
        body: Dict[str, Any] = {
            "filters": filters,
            "size": self._clamp_size(arguments.get("size"), default=10),
            "from": self._clamp_from(arguments.get("from")),
        }
        data, err = self._post(base, "rearrangement", body)
        if err:
            return err
        rows = data.get("Rearrangement", []) if isinstance(data, dict) else []
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "repository": arguments.get("repository") or _DEFAULT_REPOSITORY,
                "returned": len(rows),
                "size": body["size"],
                "from": body["from"],
            },
        }

    def _count_repertoires(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        base, err = self._resolve_base_url(arguments)
        if err:
            return err
        facet = arguments.get("facet")
        if not facet:
            return {
                "status": "error",
                "error": (
                    "Missing: facet (the AIRR field to group counts by, "
                    "e.g. 'study.study_id', 'subject.species.label', "
                    "'subject.diagnosis.disease_diagnosis.label')."
                ),
            }
        body: Dict[str, Any] = {"facets": facet}
        filters = self._repertoire_filters(arguments)
        if filters:
            body["filters"] = filters
        data, err = self._post(base, "repertoire", body)
        if err:
            return err
        facets = data.get("Facet", []) if isinstance(data, dict) else []
        return {
            "status": "success",
            "data": facets,
            "metadata": {
                "repository": arguments.get("repository") or _DEFAULT_REPOSITORY,
                "facet": facet,
                "groups": len(facets),
            },
        }

    def _get_service_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        base, err = self._resolve_base_url(arguments)
        if err:
            return err
        try:
            resp = self.session.get(f"{base}/info", timeout=self.timeout)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}
        if resp.status_code >= 400:
            return {
                "status": "error",
                "error": f"HTTP {resp.status_code} from ADC API.",
            }
        try:
            info = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": "ADC API returned a non-JSON response.",
            }
        return {
            "status": "success",
            "data": info,
            "metadata": {
                "repository": arguments.get("repository") or _DEFAULT_REPOSITORY,
            },
        }
