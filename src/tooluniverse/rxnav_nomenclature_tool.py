"""
RxNav Nomenclature Tool

Fuzzy drug-name resolution against the U.S. National Library of Medicine (NLM)
RxNav / RxNorm API. These endpoints handle noisy, misspelled, or partial drug
names that an exact RXCUI lookup (``RxNorm_find_rxcui``) cannot resolve:

  - approximate_match    : RxNav approximateTerm search, returning ranked
                           candidate concepts (RXCUI, RXAUI, score, source) for
                           a free-text term, including misspellings and partial
                           names.
  - spelling_suggestions : RxNav drug-name spelling suggestions for a possibly
                           misspelled term.

API base: https://rxnav.nlm.nih.gov/REST
No authentication required.
"""

from typing import Dict, Any
import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

RXNAV_BASE = "https://rxnav.nlm.nih.gov/REST"

# Browser-style User-Agent; the NLM endpoint serves JSON to default agents but a
# UA keeps behaviour consistent with other ToolUniverse HTTP tools.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


@register_tool("RxNavNomenclatureTool")
class RxNavNomenclatureTool(BaseTool):
    """
    Fuzzy drug-name resolution via the NLM RxNav API.

    Operations (selected by ``fields.operation`` in the tool config, which the
    framework injects into ``arguments`` so callers need not pass it):
      - approximate_match:    rank candidate RxNorm concepts for a free-text term
      - spelling_suggestions: suggest corrected spellings for a drug name
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required field: operation"}
        if operation == "approximate_match":
            return self._approximate_match(arguments)
        if operation == "spelling_suggestions":
            return self._spelling_suggestions(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """GET a RxNav JSON endpoint. Returns (data, error_dict)."""
        try:
            resp = requests.get(
                f"{RXNAV_BASE}/{path}",
                params=params,
                headers=_HEADERS,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return resp.json(), None
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": "RxNav request timed out after 30s",
            }
        except requests.exceptions.HTTPError as e:
            code = getattr(e.response, "status_code", "unknown")
            return None, {"status": "error", "error": f"RxNav HTTP error {code}"}
        except ValueError:
            return None, {
                "status": "error",
                "error": "RxNav returned a non-JSON response",
            }
        except requests.exceptions.RequestException as e:
            return None, {"status": "error", "error": f"RxNav request failed: {e}"}

    # ------------------------------------------------------------------
    # operations
    # ------------------------------------------------------------------

    def _approximate_match(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        term = arguments.get("term")
        if not term or not str(term).strip():
            return {"status": "error", "error": "term is required"}

        params: Dict[str, Any] = {"term": str(term).strip()}
        max_entries = arguments.get("max_entries")
        if max_entries is not None:
            try:
                me = int(max_entries)
                if me > 0:
                    params["maxEntries"] = me
            except (TypeError, ValueError):
                return {"status": "error", "error": "max_entries must be an integer"}

        data, err = self._get("approximateTerm.json", params)
        if err is not None:
            return err

        candidates = data.get("approximateGroup", {}).get("candidate", []) or []
        return {
            "status": "success",
            "data": {
                "term": str(term).strip(),
                "candidates": candidates,
                "candidate_count": len(candidates),
            },
        }

    def _spelling_suggestions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        name = arguments.get("name") or arguments.get("drug_name")
        if not name or not str(name).strip():
            return {"status": "error", "error": "name is required"}

        data, err = self._get("spellingsuggestions.json", {"name": str(name).strip()})
        if err is not None:
            return err

        suggestion_list = (
            data.get("suggestionGroup", {}).get("suggestionList", {}) or {}
        )
        suggestions = suggestion_list.get("suggestion", []) or []
        return {
            "status": "success",
            "data": {
                "name": str(name).strip(),
                "suggestions": suggestions,
                "suggestion_count": len(suggestions),
            },
        }
