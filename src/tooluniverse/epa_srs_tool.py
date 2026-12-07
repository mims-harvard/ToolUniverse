"""
EPA Substance Registry Services (SRS) tool for ToolUniverse.

SRS is the US EPA's central authoritative registry of substances tracked
across EPA environmental programs and regulations. A record carries chemical
identity (EPA name, systematic/IUPAC name, CASRN, DTXSID, PubChem CID,
molecular formula/weight, InChI, SMILES) together with EPA-specific context:
synonyms annotated with the EPA regulatory list each came from (e.g. TRI,
Clean Water Act, Clean Air Act, CERCLA), classifications, and substance
relationships.

This complements FDA GSRS (drug-substance focused) by exposing EPA's
environmental-regulatory view of a chemical.

API: https://cdxapps.epa.gov/oms-substance-registry-services/rest-api
     (public, no authentication; US Gov public domain)
"""

from typing import Any, Dict
from urllib.parse import quote

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

BASE_URL = "https://cdxapps.epa.gov/oms-substance-registry-services/rest-api"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("EPASRSTool")
class EPASRSTool(BaseTool):
    """Query EPA Substance Registry Services for chemical substance records.

    Operation selected by the JSON config ``fields.operation``:

    - ``by_cas``: look up substances by CAS Registry Number.
    - ``by_name``: look up substances by chemical name or synonym.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.fields = tool_config.get("fields", {}) or {}
        self.operation = self.fields.get("operation")
        self.timeout = self.fields.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self.operation == "by_cas":
            return self._lookup("cas", (arguments.get("cas") or "").strip(), "cas")
        if self.operation == "by_name":
            return self._lookup("name", (arguments.get("name") or "").strip(), "name")
        return {
            "status": "error",
            "error": f"Unknown operation: {self.operation}",
        }

    def _lookup(self, path_seg: str, value: str, arg_name: str) -> Dict[str, Any]:
        if not value:
            return {"status": "error", "error": f"'{arg_name}' is required"}
        url = f"{BASE_URL}/substance/{path_seg}/{quote(value, safe='')}"
        try:
            resp = requests.get(
                url,
                headers={"Accept": "application/json", "User-Agent": _UA},
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {e}"}

        if resp.status_code == 404:
            return {
                "status": "success",
                "query": value,
                "count": 0,
                "data": [],
                "note": "No EPA SRS substance found for this query.",
            }
        if resp.status_code != 200:
            return {"status": "error", "error": f"HTTP {resp.status_code}"}

        try:
            data = resp.json()
        except ValueError:
            # Empty or non-JSON body means no match.
            return {
                "status": "success",
                "query": value,
                "count": 0,
                "data": [],
                "note": "No EPA SRS substance found for this query.",
            }

        if not isinstance(data, list):
            data = [data]
        return {
            "status": "success",
            "query": value,
            "count": len(data),
            "data": data,
        }
