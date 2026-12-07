"""
ESM Metagenomic Atlas Tool

Access to the ESM Metagenomic Atlas (https://esmatlas.com), a database of
over 600 million protein structures predicted with ESMFold directly from
sequence for the MGnify metagenomic protein catalogue. The Atlas is the
structural counterpart to AlphaFold DB for the "dark" metagenomic proteome:
proteins with no experimental structure and often no close homolog in UniProt.

This tool looks up *pre-computed* Atlas records by their MGnify protein
identifier (``MGYP...``):
  - ``get_structure``  : the predicted 3D coordinates (PDB or mmCIF text)
  - ``get_confidence`` : per-residue pLDDT, global pTM (optionally the PAE matrix)
  - ``get_sequence``   : the amino-acid sequence of the MGnify protein

It is distinct from ``ESMFold_predict_structure`` (which folds an arbitrary
sequence you supply on the fly) and from the ``Foldseek_*`` tools (which
*search* the Atlas by structure); use this tool when you already have an
MGnify protein ID and want its deposited Atlas model, confidence or sequence.

Backend: the open ESM Atlas API at https://api.esmatlas.com (no key required).

Reference: Lin et al., "Evolutionary-scale prediction of atomic-level protein
structure with a language model", Science 2023 (PMID: 36927031).
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

ESM_ATLAS_BASE = "https://api.esmatlas.com"
_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


@register_tool("ESMAtlasTool")
class ESMAtlasTool(BaseTool):
    """Look up ESM Metagenomic Atlas records by MGnify protein ID.

    One class serves three operations, each registered as its own wrapper and
    selected through ``fields.operation`` in the tool config:
      - ``get_structure``  : predicted coordinates (PDB / mmCIF text)
      - ``get_confidence`` : pLDDT, pTM, and optionally the PAE matrix
      - ``get_sequence``   : the MGnify protein amino-acid sequence
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "get_structure")

    @staticmethod
    def _clean_id(mgnify_id: Any) -> str:
        return str(mgnify_id or "").strip()

    def _request(self, path: str) -> Dict[str, Any]:
        """GET a raw ESM Atlas endpoint; return the Response under ``_ok`` or
        an error envelope (never raising). The 404 body carries a ``reason``."""
        try:
            resp = requests.get(
                f"{ESM_ATLAS_BASE}{path}",
                headers={"User-Agent": _UA},
                timeout=self.timeout,
            )
            if resp.status_code == 404:
                reason = "Not found in ESM Atlas"
                try:
                    reason = resp.json().get("reason", reason)
                except ValueError:
                    pass
                return {"status": "error", "error": reason}
            resp.raise_for_status()
            return {"_ok": resp}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as err:
            code = err.response.status_code if err.response is not None else "unknown"
            return {"status": "error", "error": f"HTTP {code} from ESM Atlas"}
        except requests.exceptions.RequestException as err:
            return {"status": "error", "error": f"Request failed: {err}"}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.operation
        if operation == "get_structure":
            return self._get_structure(arguments)
        if operation == "get_confidence":
            return self._get_confidence(arguments)
        if operation == "get_sequence":
            return self._get_sequence(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _get_structure(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        mgnify_id = self._clean_id(arguments.get("mgnify_id"))
        if not mgnify_id:
            return {
                "status": "error",
                "error": "Missing required parameter: mgnify_id",
            }
        fmt = (arguments.get("format") or "pdb").strip().lower()
        if fmt not in ("pdb", "mmcif", "cif"):
            return {
                "status": "error",
                "error": "format must be 'pdb' or 'mmcif'",
            }
        suffix = ".cif" if fmt in ("mmcif", "cif") else ""
        result = self._request(f"/fetchPredictedStructure/{mgnify_id}{suffix}")
        if "status" in result:
            return result
        text = result["_ok"].text
        return {
            "status": "success",
            "mgnify_id": mgnify_id,
            "format": "mmcif" if suffix else "pdb",
            "structure": text,
        }

    def _get_confidence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        mgnify_id = self._clean_id(arguments.get("mgnify_id"))
        if not mgnify_id:
            return {
                "status": "error",
                "error": "Missing required parameter: mgnify_id",
            }
        include_pae = bool(arguments.get("include_pae"))
        result = self._request(f"/fetchConfidencePrediction/{mgnify_id}")
        if "status" in result:
            return result
        try:
            payload = result["_ok"].json()
        except ValueError:
            return {"status": "error", "error": "ESM Atlas returned non-JSON"}

        plddt = payload.get("plddt") or []
        mean_plddt = round(sum(plddt) / len(plddt), 2) if plddt else None
        data = {
            "mgnify_id": mgnify_id,
            "ptm": payload.get("ptm"),
            "mean_plddt": mean_plddt,
            "num_residues": len(plddt),
            "plddt": plddt,
        }
        if include_pae:
            data["pae"] = payload.get("pae")
        return {"status": "success", "data": data}

    def _get_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        mgnify_id = self._clean_id(arguments.get("mgnify_id"))
        if not mgnify_id:
            return {
                "status": "error",
                "error": "Missing required parameter: mgnify_id",
            }
        result = self._request(f"/fetchSequence/{mgnify_id}")
        if "status" in result:
            return result
        try:
            payload = result["_ok"].json()
        except ValueError:
            return {"status": "error", "error": "ESM Atlas returned non-JSON"}
        sequence = payload.get("sequence")
        return {
            "status": "success",
            "mgnify_id": mgnify_id,
            "sequence": sequence,
            "length": len(sequence) if sequence else 0,
        }
