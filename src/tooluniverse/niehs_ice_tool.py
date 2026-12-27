"""
NIEHS ICE (Integrated Chemical Environment) tool for ToolUniverse.

ICE is a public toxicology resource from the US National Toxicology Program
(NTP) Interagency Center for the Evaluation of Alternative Toxicological
Methods (NICEATM) at NIEHS. Its search API returns curated per-assay
toxicology and bioactivity records for a chemical, spanning in vitro
high-throughput screening (ToxCast/Tox21, invitroDB), endocrine endpoints
(AR/ER/thyroid), acute oral toxicity, DART, skin/eye irritation, ADME, and
physicochemical/QSAR-predicted properties.

API: https://ice.ntp.niehs.nih.gov/api/v1/search?chemid={id}
     (public, no authentication; US Gov public domain)
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

BASE_URL = "https://ice.ntp.niehs.nih.gov/api/v1"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("NIEHSICETool")
class NIEHSICETool(BaseTool):
    """Query NIEHS ICE for curated toxicology/bioactivity endpoints.

    One operation, selected by the JSON config ``fields.operation``:

    - ``search_chemical``: resolve a chemical by CASRN, DTXSID, InChIKey, or
      SMILES and return its curated assay endpoint records.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.fields = tool_config.get("fields", {}) or {}
        self.operation = self.fields.get("operation", "search_chemical")
        self.timeout = self.fields.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self.operation == "search_chemical":
            return self._search_chemical(arguments)
        return {
            "status": "error",
            "error": f"Unknown operation: {self.operation}",
        }

    def _search_chemical(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        chemid = (arguments.get("chemid") or "").strip()
        if not chemid:
            return {
                "status": "error",
                "error": "'chemid' is required (CASRN, DTXSID, InChIKey, or SMILES)",
            }
        assay = arguments.get("assay")
        assay = assay.strip() if isinstance(assay, str) else None

        limit = arguments.get("limit")
        if limit is not None:
            try:
                limit = int(limit)
                if limit < 1:
                    limit = None
            except (TypeError, ValueError):
                return {"status": "error", "error": "'limit' must be an integer"}

        try:
            resp = requests.get(
                f"{BASE_URL}/search",
                params={"chemid": chemid},
                headers={"Accept": "application/json", "User-Agent": _UA},
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {e}"}

        if resp.status_code == 429:
            return {
                "status": "error",
                "error": "ICE rate limit (HTTP 429); retry after a short pause",
            }
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"HTTP {resp.status_code}",
            }

        # A chemical with no ICE data returns a plain-text usage message,
        # not JSON. Treat that as an empty, non-error result.
        ctype = resp.headers.get("content-type", "")
        if "json" not in ctype.lower():
            return {
                "status": "success",
                "chemid": chemid,
                "assay_filter": assay,
                "total_endpoints": 0,
                "returned": 0,
                "truncated": False,
                "data": [],
                "note": "No ICE records found for this chemical identifier.",
            }

        try:
            payload = resp.json()
        except ValueError:
            return {"status": "error", "error": "Non-JSON response from ICE"}

        endpoints = payload.get("endPoints", []) if isinstance(payload, dict) else []
        total = len(endpoints)

        # The upstream GET 'assay' filter is unreliable, so filter client-side
        # on the record's own assay/endpoint text (case-insensitive substring).
        if assay:
            needle = assay.lower()
            endpoints = [
                e
                for e in endpoints
                if needle
                in (str(e.get("assay", "")) + " " + str(e.get("endpoint", ""))).lower()
            ]
        matched = len(endpoints)

        truncated = False
        if limit is not None and matched > limit:
            endpoints = endpoints[:limit]
            truncated = True

        return {
            "status": "success",
            "chemid": chemid,
            "assay_filter": assay,
            "total_endpoints": total,
            "matched_endpoints": matched,
            "returned": len(endpoints),
            "truncated": truncated,
            "data": endpoints,
        }
