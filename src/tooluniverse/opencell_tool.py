# opencell_tool.py
"""
OpenCell tools for ToolUniverse.

OpenCell (CZ Biohub) is a proteome-scale map of human protein localization and
interactions built by CRISPR split-mGFP endogenous tagging of HEK293T cells.
Each of ~1,300 tagged targets carries live-cell confocal localization grades,
quantitative protein/RNA abundance, and an IP-MS (immunoprecipitation mass
spectrometry) interactome. These data are not reproduced by UniProt, STRING,
BioGRID or HPA: the localization is from endogenously tagged live cells and the
interactors are OpenCell's own pulldowns with enrichment and stoichiometry.

API: https://opencell.czbiohub.org/api  (public, no authentication, JSON)
"""

from typing import Any, Dict, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

OPENCELL_BASE_URL = "https://opencell.czbiohub.org/api"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120 Safari/537.36"
)


@register_tool("OpenCellTool")
class OpenCellTool(BaseTool):
    """Query the OpenCell proteome localization / interaction database.

    Operations:
      - search_target: fuzzy gene-name lookup -> candidate OpenCell targets
      - get_cell_line: full record for one tagged cell line (localization,
        abundance, FACS, sequencing, UniProt)
      - get_interactors: IP-MS interaction partners for a target
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}
        try:
            if operation == "search_target":
                return self._search_target(arguments)
            if operation == "get_cell_line":
                return self._get_cell_line(arguments)
            if operation == "get_interactors":
                return self._get_interactors(arguments)
            return {"status": "error", "error": f"Unknown operation: {operation}"}
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"OpenCell API timed out after {self.timeout}s.",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to OpenCell API (opencell.czbiohub.org).",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"OpenCell API request failed: {e}"}
        except ValueError as e:
            return {"status": "error", "error": f"Invalid OpenCell API response: {e}"}
        except Exception as e:  # noqa: BLE001 - never raise out of run()
            return {"status": "error", "error": f"Unexpected error: {e}"}

    def _get(self, path: str) -> requests.Response:
        return requests.get(
            f"{OPENCELL_BASE_URL}{path}",
            headers={"User-Agent": _UA, "Accept": "application/json"},
            timeout=self.timeout,
        )

    def _search_target(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene_name = arguments.get("gene_name")
        if not gene_name:
            return {
                "status": "error",
                "error": "Missing required parameter: gene_name (e.g. 'STX7').",
            }
        resp = self._get(f"/fsearch/{gene_name.strip()}")
        resp.raise_for_status()
        data = resp.json()
        # Always HTTP 200; is_valid_gene_name / exact_match_found flag the outcome.
        return {"status": "success", "data": data}

    @staticmethod
    def _line_path_id(cell_line_id: Any) -> Any:
        """The id as OpenCell's /lines/ path wants it: a plain integer.

        ``search_target`` hands back ``published_cell_line_id`` as a float
        whenever the hit list contains nulls -- 447.0 for RABGAP1 -- because
        the service serialises that column with pandas. Interpolating it gave
        ``/lines/447.0``, which answers 404, so the follow-up call the tool's
        own description tells the caller to make ("use the cell_line_id in
        get_cell_line / get_interactors") was answered "No OpenCell cell line
        found" and "no interaction data" for a line that exists and has
        pulldown 3094.
        """
        if isinstance(cell_line_id, bool):
            return cell_line_id
        if isinstance(cell_line_id, float) and cell_line_id.is_integer():
            return int(cell_line_id)
        if isinstance(cell_line_id, str):
            text = cell_line_id.strip()
            try:
                as_float = float(text)
            except ValueError:
                return cell_line_id
            if as_float.is_integer():
                return int(as_float)
        return cell_line_id

    def _get_cell_line(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        cell_line_id = arguments.get("cell_line_id")
        if cell_line_id is None:
            return {
                "status": "error",
                "error": "Missing required parameter: cell_line_id (integer, e.g. 765).",
            }
        cell_line_id = self._line_path_id(cell_line_id)
        resp = self._get(f"/lines/{cell_line_id}")
        if resp.status_code in (404, 500):
            return {
                "status": "error",
                "error": (
                    f"No OpenCell cell line found for id '{cell_line_id}'. "
                    "Resolve a gene to its cell_line_id with the 'search_target' "
                    "operation first."
                ),
            }
        resp.raise_for_status()
        return {"status": "success", "data": resp.json()}

    def _resolve_pulldown_id(self, cell_line_id: Any) -> Optional[int]:
        resp = self._get(f"/lines/{self._line_path_id(cell_line_id)}")
        if resp.status_code in (404, 500):
            return None
        resp.raise_for_status()
        best = (resp.json() or {}).get("best_pulldown") or {}
        return best.get("id")

    def _get_interactors(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        pulldown_id = arguments.get("pulldown_id")
        cell_line_id = arguments.get("cell_line_id")
        include_nonsignificant = bool(arguments.get("include_nonsignificant") or False)

        if pulldown_id is None and cell_line_id is None:
            return {
                "status": "error",
                "error": (
                    "Provide either pulldown_id or cell_line_id. Use 'search_target' "
                    "to resolve a gene name to its cell_line_id."
                ),
            }

        resolved_from_cell_line = None
        if pulldown_id is None:
            pulldown_id = self._resolve_pulldown_id(cell_line_id)
            resolved_from_cell_line = cell_line_id
            if pulldown_id is None:
                return {
                    "status": "error",
                    "error": (
                        f"No IP-MS pulldown is available for cell_line_id "
                        f"'{cell_line_id}' (unknown line or no interaction data)."
                    ),
                }

        resp = self._get(f"/pulldowns/{pulldown_id}/hits")
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"OpenCell pulldown '{pulldown_id}' does not exist.",
            }
        resp.raise_for_status()
        payload = resp.json() or {}

        significant = payload.get("significant_hits") or []
        nonsignificant = payload.get("nonsignificant_hits") or []
        data = {
            "pulldown_id": pulldown_id,
            "resolved_from_cell_line_id": resolved_from_cell_line,
            "metadata": payload.get("metadata", {}),
            "significant_hit_count": len(significant),
            "nonsignificant_hit_count": len(nonsignificant),
            "significant_hits": significant,
        }
        if include_nonsignificant:
            data["nonsignificant_hits"] = nonsignificant
        else:
            data["nonsignificant_hits_note"] = (
                f"{len(nonsignificant)} non-significant hits omitted; "
                "set include_nonsignificant=true to return them."
            )
        return {"status": "success", "data": data}
