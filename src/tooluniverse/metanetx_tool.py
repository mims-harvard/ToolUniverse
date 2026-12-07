"""MetaNetX / MNXref identifier reconciliation tools.

MetaNetX (https://www.metanetx.org) maintains MNXref, a reconciliation of the
metabolite, reaction, and compartment namespaces used by the major metabolic
resources (BiGG, KEGG, MetaCyc, ChEBI, HMDB, Rhea, SEED, SABIO-RK, ...). The
public ``id-mapper`` web service maps any supported identifier to its canonical
MNXref entry and returns every equivalent cross-reference, so an identifier in
one database can be translated to any other.

Live endpoint (no key required):
    https://www.metanetx.org/cgi-bin/mnxweb/id-mapper
    params: query_index={chem|reac|comp}, output_format=JSON, query_list=<id>
"""

from __future__ import annotations

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .http_utils import request_with_retry
from .tool_registry import register_tool

_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("MetaNetXTool")
class MetaNetXTool(BaseTool):
    """Map metabolite / reaction / compartment identifiers through MNXref."""

    ENDPOINT = "https://www.metanetx.org/cgi-bin/mnxweb/id-mapper"

    _INDEX_BY_OPERATION = {
        "map_metabolite": "chem",
        "map_reaction": "reac",
        "map_compartment": "comp",
    }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {
                "status": "error",
                "error": "Missing required argument: operation",
            }
        query_index = self._INDEX_BY_OPERATION.get(operation)
        if query_index is None:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
            }
        return self._map(arguments, query_index)

    def _map(self, arguments: Dict[str, Any], query_index: str) -> Dict[str, Any]:
        query = arguments.get("query")
        if query is None or not str(query).strip():
            return {"status": "error", "error": "Missing required argument: query"}
        query = str(query).strip()

        params = {
            "query_index": query_index,
            "output_format": "JSON",
            "query_list": query,
        }
        try:
            resp = request_with_retry(
                requests,
                "GET",
                self.ENDPOINT,
                params=params,
                headers={"User-Agent": _UA, "Accept": "application/json"},
                timeout=30,
            )
            resp.raise_for_status()
            payload = resp.json()
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            code = getattr(exc.response, "status_code", "unknown")
            return {"status": "error", "error": f"HTTP error {code}"}
        except ValueError:
            return {
                "status": "error",
                "error": "MetaNetX returned a non-JSON response",
            }
        except Exception as exc:  # noqa: BLE001 - never raise from run()
            return {"status": "error", "error": f"Request failed: {exc}"}

        if not isinstance(payload, dict):
            return {
                "status": "error",
                "error": "Unexpected MetaNetX response structure",
            }

        # The service keys the result by the submitted identifier; an unknown
        # identifier yields an empty object for that key.
        entry = payload.get(query)
        if entry is None and payload:
            entry = next(iter(payload.values()))
        if not isinstance(entry, dict) or not entry:
            return {
                "status": "success",
                "query": query,
                "found": False,
                "data": {},
            }

        return {
            "status": "success",
            "query": query,
            "found": True,
            "data": entry,
        }
