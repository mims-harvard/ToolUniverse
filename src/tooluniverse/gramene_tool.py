"""
Gramene REST API tool for ToolUniverse.

Gramene (https://www.gramene.org) is a curated, open-source resource for
comparative functional genomics in plants and crop species, and a designated
ELIXIR / Global Core Biodata Resource. It integrates ~130 reference plant
genomes (rice, maize, wheat, sorghum, Arabidopsis, soybean, grape, etc.)
built on the Ensembl Plants infrastructure, together with Plant Reactome
pathways, gene trees, and species taxonomy.

This tool covers the Gramene search API (https://data.gramene.org/<release>/),
which is NOT served by the existing vertebrate-focused Ensembl, NCBI Datasets,
or Alliance tools in ToolUniverse. Use it to find plant genes across crop
genomes, resolve plant species metadata, and look up Plant Reactome pathways.

API: https://data.gramene.org/
No authentication required. Free for academic/research use.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .tool_registry import register_tool

# Pin a concrete release path so results are reproducible; the data API keeps
# released versions online (v62 = Gramene release 62).
GRAMENE_BASE = "https://data.gramene.org/v62"
_UA = "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"


@register_tool("GrameneTool")
class GrameneTool(BaseTool):
    """
    Tool for querying the Gramene plant comparative-genomics search API.

    Supported operations (fixed per wrapper via fields.operation):
    - search_genes:    search plant genes across reference crop genomes
    - search_species:  resolve plant species / taxonomy metadata
    - search_pathways: search Plant Reactome pathways and reactions
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "search_genes")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _UA, "Accept": "application/json"})

    # ---- HTTP helper -------------------------------------------------
    def _get(self, collection: str, params: Dict[str, Any]) -> Any:
        """Call a Gramene collection endpoint and return the decoded JSON list.

        Returns either the parsed list of records or an error dict.
        """
        url = f"{GRAMENE_BASE}/{collection}"
        try:
            resp = self.session.get(url, params=params, timeout=self.timeout)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Timeout after {self.timeout}s calling {url}",
            }
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Gramene returned HTTP {resp.status_code} for {resp.url}",
            }
        ctype = resp.headers.get("content-type", "")
        if "json" not in ctype:
            return {
                "status": "error",
                "error": (
                    f"Gramene returned a {ctype or 'non-JSON'} body (not JSON) for "
                    f"{resp.url}; the search API may be unavailable."
                ),
            }
        try:
            data = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": f"Could not decode JSON from {resp.url}",
            }
        return data

    @staticmethod
    def _rows(arguments: Dict[str, Any]) -> int:
        rows = arguments.get("rows")
        if rows is None:
            return 10
        try:
            return max(1, min(int(rows), 200))
        except (TypeError, ValueError):
            return 10

    @staticmethod
    def _start(arguments: Dict[str, Any]) -> int:
        start = arguments.get("start")
        if start is None:
            return 0
        try:
            return max(0, int(start))
        except (TypeError, ValueError):
            return 0

    # ---- operations --------------------------------------------------
    def _search_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}
        params = {
            "q": query,
            "rows": self._rows(arguments),
            "start": self._start(arguments),
        }
        taxon_id = arguments.get("taxon_id")
        if taxon_id is not None:
            params["taxon_id"] = taxon_id
        data = self._get("genes", params)
        if isinstance(data, dict) and data.get("status") == "error":
            return data
        if not isinstance(data, list):
            return {
                "status": "error",
                "error": "Unexpected response shape from Gramene genes endpoint",
            }
        return {"status": "success", "count": len(data), "data": data}

    def _search_species(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "rows": self._rows(arguments),
            "start": self._start(arguments),
        }
        query = arguments.get("query")
        params["q"] = query if query else "*"
        data = self._get("taxonomy", params)
        if isinstance(data, dict) and data.get("status") == "error":
            return data
        if not isinstance(data, list):
            return {
                "status": "error",
                "error": "Unexpected response shape from Gramene taxonomy endpoint",
            }
        return {"status": "success", "count": len(data), "data": data}

    def _search_pathways(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}
        params = {
            "q": query,
            "rows": self._rows(arguments),
            "start": self._start(arguments),
        }
        data = self._get("pathways", params)
        if isinstance(data, dict) and data.get("status") == "error":
            return data
        if not isinstance(data, list):
            return {
                "status": "error",
                "error": "Unexpected response shape from Gramene pathways endpoint",
            }
        return {"status": "success", "count": len(data), "data": data}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        handlers = {
            "search_genes": self._search_genes,
            "search_species": self._search_species,
            "search_pathways": self._search_pathways,
        }
        handler = handlers.get(self.operation)
        if handler is None:
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        try:
            return handler(arguments)
        except Exception as exc:  # never raise out of run()
            return {"status": "error", "error": f"Unexpected error: {exc}"}
