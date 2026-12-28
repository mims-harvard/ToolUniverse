"""
Disbiome API Tool

Provides programmatic access to Disbiome (https://disbiome.ugent.be), a curated
database of published microbe-disease associations. Each experiment records a
single microbial organism that was reported elevated or reduced in a disease,
together with the detection method, sample type and host.

Supports:
- Searching experiments (microbe-disease associations) by disease and/or organism
- Listing the curated diseases
- Listing the curated organisms

API base: https://disbiome.ugent.be:8080 (port 8080, no authentication).

Note on filtering: the Disbiome REST API exposes whole collections only; its
query parameters do not filter. This tool therefore fetches the full
`/experiment` collection and filters locally (case-insensitive substring match).
A short-lived in-process cache avoids re-downloading on every call.
"""

import time
import threading
from typing import Dict, Any, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import hoist_row_constants

DISBIOME_BASE_URL = "https://disbiome.ugent.be:8080"

# Fields an experiment row may repeat for the whole answer: the disease the
# caller filtered by and the columns Disbiome leaves unset for whole stretches
# of its collection. A 50-experiment answer for Crohn's disease said
# "Crohn's Disease", disease_id 3, meddra_id 10011401, "Human" and two nulls on
# every row -- 9,350 of its 33,866 characters of rows, all of it already in
# metadata.filters.
#
# They are only candidates. Whether any of them actually moves is decided from
# the rows of the answer at hand, because an unfiltered call -- organism only,
# no disease -- returns experiments from many diseases, and there the disease
# fields are real per-row data. The organism, the outcome and the measured
# values are never candidates: they are the finding, and belong on the row that
# states it even if one answer happens to repeat them.
_EXPERIMENT_ROW_CONSTANTS = (
    "disease_id",
    "disease_name",
    "meddra_id",
    "meddra_level",
    "host_id",
    "host_type",
    "location_level",
    "methodological_detail_id",
    "ratio",
)
USER_AGENT = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"
_CACHE_TTL_SECONDS = 3600

# Module-level cache shared across tool instances: endpoint -> (timestamp, data)
_CACHE: Dict[str, Any] = {}
_CACHE_LOCK = threading.Lock()


@register_tool("DisbiomeTool")
class DisbiomeTool(BaseTool):
    """Query the Disbiome microbe-disease association database.

    Handles three operations: ``search_experiments``, ``list_diseases`` and
    ``list_organisms``. The operation is taken from the ``operation`` argument.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    # ------------------------------------------------------------------ #
    # HTTP helper with simple TTL cache
    # ------------------------------------------------------------------ #
    def _fetch_collection(self, endpoint: str) -> Any:
        """Fetch a Disbiome collection endpoint, caching for _CACHE_TTL_SECONDS.

        Returns the parsed JSON (a list) or raises requests exceptions, which
        the callers convert into error dicts.
        """
        now = time.time()
        with _CACHE_LOCK:
            cached = _CACHE.get(endpoint)
            if cached is not None and (now - cached[0]) < _CACHE_TTL_SECONDS:
                return cached[1]

        response = requests.get(
            f"{DISBIOME_BASE_URL}{endpoint}",
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()

        with _CACHE_LOCK:
            _CACHE[endpoint] = (now, data)
        return data

    def run(self, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        arguments = arguments or {}
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required argument: operation"}

        try:
            if operation == "search_experiments":
                return self._search_experiments(arguments)
            if operation == "list_diseases":
                return self._list_items(arguments, "/disease", "diseases")
            if operation == "list_organisms":
                return self._list_items(arguments, "/organism", "organisms")
            return {"status": "error", "error": f"Unknown operation: {operation}"}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Disbiome request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "unknown"
            return {"status": "error", "error": f"Disbiome HTTP error {code}"}
        except requests.exceptions.RequestException as exc:
            return {
                "status": "error",
                "error": f"Disbiome request failed: {exc}",
            }
        except ValueError as exc:
            return {
                "status": "error",
                "error": f"Could not parse Disbiome response as JSON: {exc}",
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {"status": "error", "error": f"Unexpected error: {exc}"}

    # ------------------------------------------------------------------ #
    # Operations
    # ------------------------------------------------------------------ #
    def _search_experiments(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        disease = arguments.get("disease")
        organism = arguments.get("organism")
        if not disease and not organism:
            return {
                "status": "error",
                "error": "Provide at least one of: disease, organism",
            }

        limit = arguments.get("limit")
        if limit is None:
            limit = 50
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit must be an integer"}
        if limit < 1:
            return {"status": "error", "error": "limit must be >= 1"}

        experiments = self._fetch_collection("/experiment")
        if not isinstance(experiments, list):
            return {
                "status": "error",
                "error": "Unexpected Disbiome response shape for /experiment",
            }

        disease_q = disease.lower().strip() if disease else None
        organism_q = organism.lower().strip() if organism else None

        matches: List[Dict[str, Any]] = []
        for exp in experiments:
            if not isinstance(exp, dict):
                continue
            if disease_q:
                dname = (exp.get("disease_name") or "").lower()
                if disease_q not in dname:
                    continue
            if organism_q:
                oname = (exp.get("organism_name") or "").lower()
                if organism_q not in oname:
                    continue
            matches.append(exp)

        total = len(matches)
        rows, lifted = hoist_row_constants(matches[:limit], _EXPERIMENT_ROW_CONSTANTS)
        metadata: Dict[str, Any] = {
            "total_matches": total,
            "returned": min(total, limit),
            "limit": limit,
            "filters": {"disease": disease, "organism": organism},
        }
        if lifted:
            metadata["same_in_every_experiment"] = lifted
            metadata["fields_reported_once"] = (
                "These fields held the same value in every experiment "
                "returned, so they are reported here once instead of on each "
                f"of the {len(rows)} rows: " + ", ".join(sorted(lifted)) + ". "
                "This is decided from the rows of this answer, not from a "
                "fixed list: a search that is not narrowed to one disease "
                "returns experiments from several, and there the disease "
                "fields stay on the rows. The organism, the outcome and the "
                "measured values are always on the row."
            )
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                **metadata,
                "note": (
                    "Disbiome's REST API returns whole collections only, so this "
                    "tool fetched the full /experiment collection and filtered "
                    "client-side using case-insensitive substring matching on "
                    "disease_name and organism_name. 'qualitative_outcome' gives "
                    "the association direction (e.g. 'Elevated' or 'Reduced')."
                ),
                "source": DISBIOME_BASE_URL + "/experiment",
            },
        }

    def _list_items(
        self, arguments: Dict[str, Any], endpoint: str, label: str
    ) -> Dict[str, Any]:
        items = self._fetch_collection(endpoint)
        if not isinstance(items, list):
            return {
                "status": "error",
                "error": f"Unexpected Disbiome response shape for {endpoint}",
            }

        search = arguments.get("search")
        if search:
            q = search.lower().strip()
            items = [
                it
                for it in items
                if isinstance(it, dict) and q in (it.get("name") or "").lower()
            ]

        return {
            "status": "success",
            "data": items,
            "metadata": {
                "count": len(items),
                "filter": {"search": search} if search else None,
                "source": DISBIOME_BASE_URL + endpoint,
                "label": label,
            },
        }
