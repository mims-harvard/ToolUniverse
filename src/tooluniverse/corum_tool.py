"""
CORUM Tool

Access to CORUM, the Comprehensive Resource of Mammalian protein complexes.

CORUM is a manually curated database of experimentally characterised mammalian
protein complexes derived from individual experiments (co-immunoprecipitation,
co-purification, etc.) in human, mouse and rat. Each complex records its exact
subunit composition (UniProt accessions, gene names, stoichiometry), the
purification method used, the originating publication (PMID), GO functional
annotations, disease comments and OMIM links.

CORUM is distinct from the EBI Complex Portal (``ComplexPortal_*`` tools):
Complex Portal is an encyclopaedic, inferred/curated reference set of idealised
complexes across many model organisms, whereas CORUM catalogues the individual
experimentally observed mammalian complexes with their source method and paper.
Use CORUM when you need the primary experimental record of a mammalian complex.

Backend: CORUM 5.x FastAPI at https://mips.helmholtz-muenchen.de/fastapi-corum
(the ``/public/*`` endpoints are open and need no authentication).
Website: https://mips.helmholtz-muenchen.de/corum/

Reference: Tsitsiridis et al., Nucleic Acids Research, 2023 (PMID: 36382402)
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

CORUM_BASE = "https://mips.helmholtz-muenchen.de/fastapi-corum"
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


@register_tool("CORUMTool")
class CORUMTool(BaseTool):
    """Query CORUM mammalian protein complexes through its public FastAPI.

    One class serves three operations, each registered as its own wrapper and
    selected through ``fields.operation`` in the tool config:
      - ``search_complexes``       : search complexes by gene/protein/name
      - ``get_complex``            : full record (subunits, methods, GO, disease)
      - ``get_similar_complexes``  : complexes sharing subunits with a given one
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_complexes"
        )

    def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        """Perform a GET against a CORUM public endpoint, returning either the
        parsed JSON (on success) or an error envelope (never raising)."""
        try:
            resp = requests.get(
                f"{CORUM_BASE}{path}",
                params=params,
                headers={"User-Agent": _BROWSER_UA, "Accept": "application/json"},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            return {"_ok": resp.json()}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as err:
            code = err.response.status_code if err.response is not None else "unknown"
            return {"status": "error", "error": f"HTTP {code} from CORUM"}
        except ValueError:
            return {"status": "error", "error": "CORUM returned a non-JSON response"}
        except requests.exceptions.RequestException as err:
            return {"status": "error", "error": f"Request failed: {err}"}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.operation
        if operation == "search_complexes":
            return self._search_complexes(arguments)
        if operation == "get_complex":
            return self._get_complex(arguments)
        if operation == "get_similar_complexes":
            return self._get_similar_complexes(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _search_complexes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query")
        if not query or not str(query).strip():
            return {"status": "error", "error": "Missing required parameter: query"}
        size = arguments.get("size") or 20
        page = arguments.get("page") or 1
        try:
            size = max(1, min(int(size), 100))
            page = max(1, int(page))
        except (TypeError, ValueError):
            return {"status": "error", "error": "size and page must be integers"}

        result = self._get(
            "/public/search",
            {"value": str(query).strip(), "page": page, "size": size},
        )
        if "status" in result:
            return result
        payload = result["_ok"]
        return {
            "status": "success",
            "query": str(query).strip(),
            "total": payload.get("total"),
            "page": payload.get("page"),
            "size": payload.get("size"),
            "pages": payload.get("pages"),
            "data": payload.get("items", []),
        }

    def _get_complex(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        complex_id = arguments.get("complex_id")
        if complex_id is None:
            return {
                "status": "error",
                "error": "Missing required parameter: complex_id",
            }
        try:
            complex_id = int(complex_id)
        except (TypeError, ValueError):
            return {"status": "error", "error": "complex_id must be an integer"}

        result = self._get("/public/complex", {"complex_id": complex_id})
        if "status" in result:
            return result
        payload = result["_ok"]
        if not payload:
            return {
                "status": "error",
                "error": f"No CORUM complex found for complex_id {complex_id}",
            }
        return {"status": "success", "data": payload}

    def _get_similar_complexes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        complex_id = arguments.get("complex_id")
        if complex_id is None:
            return {
                "status": "error",
                "error": "Missing required parameter: complex_id",
            }
        try:
            complex_id = int(complex_id)
        except (TypeError, ValueError):
            return {"status": "error", "error": "complex_id must be an integer"}

        result = self._get("/public/similar-complexes", {"complex_id": complex_id})
        if "status" in result:
            return result
        payload = result["_ok"]
        return {"status": "success", "data": payload}
