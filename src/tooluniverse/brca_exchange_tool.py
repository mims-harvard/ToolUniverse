"""BRCA Exchange tool.

BRCA Exchange (https://brcaexchange.org) aggregates and curates germline
variants in the BRCA1 and BRCA2 genes. Its distinctive value is the
ENIGMA expert-panel clinical classification (``Pathogenicity_expert``),
which harmonises evidence from ClinVar, LOVD, BIC, ExAC/gnomAD, 1000
Genomes, ESP and published functional assays (e.g. Findlay saturation
genome editing scores) into a single curated pathogenicity call per
variant. This is distinct from a raw ClinVar lookup.

Public JSON backend at https://brcaexchange.org/backend/data/. No API key.
"""

from typing import Any, Dict

import requests

from tooluniverse.base_tool import BaseTool
from tooluniverse.tool_registry import register_tool

_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("BRCAExchangeTool")
class BRCAExchangeTool(BaseTool):
    """Query curated BRCA1/BRCA2 variants from BRCA Exchange."""

    BASE_URL = "https://brcaexchange.org/backend/data"
    TIMEOUT = 30

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})

    # ---- HTTP helper -----------------------------------------------------
    def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        try:
            resp = requests.get(
                f"{self.BASE_URL}{path}",
                params=params,
                headers={"User-Agent": _UA, "Accept": "application/json"},
                timeout=self.TIMEOUT,
            )
            resp.raise_for_status()
            return {"ok": True, "json": resp.json()}
        except requests.exceptions.Timeout:
            return {"ok": False, "error": "Request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            status = exc.response.status_code if exc.response is not None else "?"
            return {"ok": False, "error": f"HTTP error {status}"}
        except ValueError:
            return {"ok": False, "error": "Response was not valid JSON"}
        except requests.exceptions.RequestException as exc:
            return {"ok": False, "error": f"Request failed: {exc}"}

    # ---- operations ------------------------------------------------------
    def _search_variants(self, params: Dict[str, Any]) -> Dict[str, Any]:
        search_term = params.get("search_term")
        if not search_term or not str(search_term).strip():
            return {
                "status": "error",
                "error": "Missing required parameter: search_term",
            }

        page_size = params.get("page_size")
        page_size = 10 if page_size is None else int(page_size)
        page_size = max(1, min(page_size, 100))
        page_num = params.get("page_num")
        page_num = 0 if page_num is None else max(0, int(page_num))

        query = {
            "format": "json",
            "search_term": str(search_term).strip(),
            "page_size": page_size,
            "page_num": page_num,
            # `include` is a row filter, not a column selector: the backend
            # keeps only variants whose named source flag is true, and returns
            # nothing at all when the parameter is absent. Asking for
            # Variant_in_ENIGMA therefore hid every variant without an ENIGMA
            # record -- search_term=c.5096 gave 28 of the 139 matches, and the
            # other 111 looked as though they did not exist. `all` is the
            # backend's own value for "do not filter by source".
            "include": "all",
        }
        order_by = params.get("order_by")
        if order_by:
            query["order_by"] = str(order_by)
            query["direction"] = str(params.get("direction") or "ascending")

        res = self._get("/", query)
        if not res["ok"]:
            return {"status": "error", "error": res["error"]}
        data = res["json"]
        rows = data.get("data", []) or []
        return {
            "status": "success",
            "count": data.get("count", 0),
            "synonym_matches": data.get("synonyms", 0),
            "page_num": page_num,
            "page_size": page_size,
            "returned": len(rows),
            "variants": rows,
        }

    def _get_variant(self, params: Dict[str, Any]) -> Dict[str, Any]:
        variant_id = params.get("variant_id")
        if variant_id is None:
            return {
                "status": "error",
                "error": "Missing required parameter: variant_id",
            }
        try:
            variant_id = int(variant_id)
        except (TypeError, ValueError):
            return {"status": "error", "error": "variant_id must be an integer"}

        res = self._get("/variant/", {"variant_id": variant_id})
        if not res["ok"]:
            return {"status": "error", "error": res["error"]}
        rows = res["json"].get("data", []) or []
        if not rows:
            return {
                "status": "error",
                "error": f"No variant found with id {variant_id}",
            }
        return {"status": "success", "variant": rows[0]}

    def _get_variant_counts(self, params: Dict[str, Any]) -> Dict[str, Any]:
        res = self._get("/variantcounts", {})
        if not res["ok"]:
            return {"status": "error", "error": res["error"]}
        return {"status": "success", "counts": res["json"]}

    # ---- dispatch --------------------------------------------------------
    def run(self, params: Dict[str, Any]) -> Dict[str, Any]:
        params = params or {}
        operation = self.tool_config.get("fields", {}).get("operation", "")
        dispatch = {
            "search_variants": self._search_variants,
            "get_variant": self._get_variant,
            "get_variant_counts": self._get_variant_counts,
        }
        handler = dispatch.get(operation)
        if handler is None:
            return {"status": "error", "error": f"Unknown operation: {operation}"}
        return handler(params)
