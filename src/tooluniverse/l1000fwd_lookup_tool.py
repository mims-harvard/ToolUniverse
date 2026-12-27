"""
L1000FWD lookup tools for ToolUniverse.

Two capabilities that the existing ``L1000FWD_sig_search`` (gene-set
connectivity ranking) does not provide, both against the keyless L1000FWD
Fireworks REST API (maayanlab.cloud/L1000FWD):

- ``get_signature``: retrieve the content of ONE named L1000 signature -- its
  top up/down-regulated gene symbols and its perturbation metadata (cell line,
  perturbagen, dose, time). ``sig_search`` returns ranked sig_ids with scores
  but never the genes behind them; the SigCom search returns annotations and a
  file URL but not the gene lists either. This closes that gap.
- ``resolve_drug``: map a drug/compound name (substring, case-insensitive) to
  its LINCS L1000 perturbagen (BRD) identifier(s), the id needed to join a drug
  to the signatures it produced.

No authentication required.
"""

import urllib.parse
from typing import Dict, Any

import requests

from .base_tool import BaseTool
from .generic_drug_name import retry_with_generic_name
from .tool_registry import register_tool

L1000FWD_BASE_URL = "https://maayanlab.cloud/L1000FWD"
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("L1000FWDLookupTool")
class L1000FWDLookupTool(BaseTool):
    """Retrieve a single L1000 signature's genes, or resolve a drug name to
    LINCS perturbagen ids, via the L1000FWD API. No authentication required."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation",
            }
        handlers = {
            "get_signature": self._get_signature,
            "resolve_drug": self._resolve_drug,
        }
        handler = handlers.get(operation)
        if handler is None:
            return {
                "status": "error",
                "error": (
                    f"Unknown operation: {operation}. Available: {sorted(handlers)}"
                ),
            }
        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"L1000FWD API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to L1000FWD API.",
            }
        except Exception as e:  # noqa: BLE001 - tools return errors, never raise
            return {"status": "error", "error": f"Operation failed: {str(e)}"}

    def _get(self, path: str) -> requests.Response:
        return requests.get(
            f"{L1000FWD_BASE_URL}/{path}",
            headers={"User-Agent": _UA},
            timeout=self.timeout,
        )

    def _get_signature(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        sig_id = arguments.get("sig_id")
        if not sig_id or not isinstance(sig_id, str):
            return {
                "status": "error",
                "error": "sig_id parameter is required (a string).",
            }
        resp = self._get(f"sig/{urllib.parse.quote(sig_id, safe='')}")
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": (
                    f"No L1000 signature found for sig_id '{sig_id}' "
                    f"(HTTP {resp.status_code})."
                ),
            }
        try:
            sig = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": (
                    f"No L1000 signature found for sig_id '{sig_id}' "
                    "(non-JSON response)."
                ),
            }
        if not isinstance(sig, dict) or not sig.get("sig_id"):
            return {
                "status": "error",
                "error": f"No L1000 signature found for sig_id '{sig_id}'.",
            }
        data = {
            "sig_id": sig.get("sig_id"),
            "cell_line": sig.get("cell_id"),
            "perturbagen": sig.get("pert_desc"),
            "pert_id": sig.get("pert_id"),
            "dose": sig.get("pert_dose"),
            "time": sig.get("pert_time"),
            "up_genes": sig.get("up_genes"),
            "down_genes": sig.get("down_genes"),
            "combined_genes": sig.get("combined_genes"),
            "distil_id": sig.get("distil_id"),
            "batch": sig.get("batch"),
            "pvalue": sig.get("pvalue"),
            "mean_cosine_dist_centered_by_batch": sig.get(
                "mean_cosine_dist_centered_by_batch"
            ),
        }
        return {"status": "success", "data": data}

    def _resolve_drug(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        drug_name = arguments.get("drug_name")
        if not drug_name or not isinstance(drug_name, str):
            return {
                "status": "error",
                "error": "drug_name parameter is required (a string).",
            }
        resp = self._get(f"synonyms/{urllib.parse.quote(drug_name, safe='')}")
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": (
                    f"L1000FWD synonyms lookup failed (HTTP {resp.status_code})."
                ),
            }
        try:
            matches = resp.json()
        except ValueError:
            return {
                "status": "error",
                "error": "L1000FWD returned a non-JSON response.",
            }
        if not isinstance(matches, list):
            matches = []
        data = [
            {"name": m.get("Name"), "pert_id": m.get("pert_id")}
            for m in matches
            if isinstance(m, dict)
        ]
        return {
            "status": "success",
            "data": data,
            "metadata": {
                "query": drug_name,
                "match_count": len(data),
                "match_type": "case-insensitive substring",
                "source": "L1000FWD",
            },
        }
