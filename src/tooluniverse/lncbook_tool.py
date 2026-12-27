"""
LncBook 2.0 Database API Tool

LncBook (https://ngdc.cncb.ac.cn/lncbook) is a curated knowledgebase of human
long non-coding RNAs (lncRNAs) hosted by the National Genomics Data Center
(NGDC / CNCB). It integrates expression, methylation, variation, interaction and
conservation evidence for ~270,000 human lncRNA genes and their transcripts.

This tool wraps the live JSON endpoints that power the LncBook web interface:
  - GET  /lncbook/select/global          (typeahead across all entity types)
  - POST /lncbook/omics/search/genes      (filterable lncRNA gene annotation)
  - POST /lncbook/omics/search/transcript (transcript ID -> gene resolution)

These are genuinely net-new to ToolUniverse: the existing "LNCipedia_*" tools
query RNAcentral, and no tool exposes LncBook's own lncRNA gene catalogue.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import error_payload

LNCBOOK_BASE_URL = "https://ngdc.cncb.ac.cn/lncbook"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
_TIMEOUT = 30


@register_tool("LncBookTool")
class LncBookTool(BaseTool):
    """Multi-operation client for the LncBook 2.0 human lncRNA knowledgebase."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    # ------------------------------------------------------------------ #
    def _resolve_operation(self, arguments: Dict[str, Any]) -> str:
        """Return the operation, falling back to the single configured value.

        Each tool name maps to exactly one LncBook operation, pinned in the JSON
        config as the sole enum value / default, so callers need not repeat it.
        """
        operation = arguments.get("operation")
        if operation:
            return operation
        op_schema = self.parameter.get("properties", {}).get("operation", {})
        enum_values = op_schema.get("enum") or []
        if enum_values:
            return enum_values[0]
        return op_schema.get("default", "")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self._resolve_operation(arguments)
        if operation == "search_entities":
            return self._search_entities(arguments)
        if operation == "get_lncrna_genes":
            return self._get_lncrna_genes(arguments)
        if operation == "resolve_transcript_id":
            return self._resolve_transcript_id(arguments)
        return error_payload(f"Unknown operation: {operation!r}", operation=operation)

    # ------------------------------------------------------------------ #
    def _get(self, path: str, params: Dict[str, Any]):
        return requests.get(
            f"{LNCBOOK_BASE_URL}{path}",
            params=params,
            headers={"User-Agent": _UA},
            timeout=_TIMEOUT,
        )

    def _post(self, path: str, params: Dict[str, Any]):
        return requests.post(
            f"{LNCBOOK_BASE_URL}{path}",
            params=params,
            headers={"User-Agent": _UA},
            timeout=_TIMEOUT,
        )

    @staticmethod
    def _handle_exc(exc: Exception, **ctx) -> Dict[str, Any]:
        if isinstance(exc, requests.exceptions.Timeout):
            return error_payload("Request timed out after 30s", **ctx)
        if isinstance(exc, requests.exceptions.HTTPError):
            code = getattr(exc.response, "status_code", "unknown")
            return error_payload(f"HTTP error {code}", **ctx)
        if isinstance(exc, requests.exceptions.ConnectionError):
            return error_payload("Connection error contacting LncBook", **ctx)
        if isinstance(exc, ValueError):
            return error_payload("LncBook returned a non-JSON response", **ctx)
        return error_payload(str(exc), **ctx)

    # ------------------------------------------------------------------ #
    def _search_entities(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query")
        if not query:
            return error_payload("Missing required parameter: query")
        try:
            resp = self._get("/select/global", {"type": query})
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001 - normalized to error dict
            return self._handle_exc(exc, operation="search_entities", query=query)

        results = []
        for item in payload.get("results", []):
            text = item.get("text", item.get("id", ""))
            value, _, category = text.partition("|")
            results.append({"value": value, "category": category or None, "raw": text})
        return {
            "status": "success",
            "query": query,
            "count": len(results),
            "data": results,
        }

    def _get_lncrna_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        symbol = arguments.get("symbol") or ""
        geneid = arguments.get("geneid") or ""
        chromosome = arguments.get("chromosome") or ""
        classification = arguments.get("classification") or ""
        if not any([symbol, geneid, chromosome, classification]):
            return error_payload(
                "Provide at least one filter: symbol, geneid, chromosome, "
                "or classification"
            )
        params = {
            "symbol": symbol,
            "geneid": geneid,
            "chromosome": chromosome,
            "classification": classification,
        }
        try:
            resp = self._post("/omics/search/genes", params)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001 - normalized to error dict
            return self._handle_exc(exc, operation="get_lncrna_genes", filters=params)
        data = payload.get("data", []) if isinstance(payload, dict) else payload
        return {
            "status": "success",
            "filters": params,
            "count": len(data),
            "data": data,
        }

    def _resolve_transcript_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        transcript_id = arguments.get("transcript_id")
        if not transcript_id:
            return error_payload("Missing required parameter: transcript_id")
        try:
            resp = self._post(
                "/omics/search/transcript", {"transcriptid": transcript_id}
            )
            resp.raise_for_status()
            payload = resp.json()
        except Exception as exc:  # noqa: BLE001 - normalized to error dict
            return self._handle_exc(
                exc,
                operation="resolve_transcript_id",
                transcript_id=transcript_id,
            )
        data = payload if isinstance(payload, list) else payload.get("data", [])
        return {
            "status": "success",
            "transcript_id": transcript_id,
            "count": len(data),
            "data": data,
        }
