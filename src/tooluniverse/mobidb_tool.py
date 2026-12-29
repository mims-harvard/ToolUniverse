# mobidb_tool.py
"""
MobiDB tool for ToolUniverse.

MobiDB is a comprehensive database of protein disorder and mobility,
integrating curated data from DisProt, predicted disorder from MobiDB-lite,
and structural data from PDB to provide a consensus view of intrinsically
disordered regions, linear interacting peptides (LIPs), and binding modes.

API: https://mobidb.org/api/v1 (description: https://mobidb.org/api/openapi.json)
No authentication required.
"""

import requests
from typing import Dict, Any, Optional
from urllib.parse import quote
from .base_tool import BaseTool
from .tool_registry import register_tool

# MobiDB calls /api/download a compatibility endpoint and asks new integrations
# to use the v1 resources.
MOBIDB_BASE_URL = "https://mobidb.org/api/v1"

# Which annotation sets each tool reads. A protein can have well over a thousand
# sets (one per PDB chain), so only these are asked for.
_ANNOTATION_FILTERS = {
    "get_protein": {
        "feature": "disorder,lip,ptm",
        "source": "mobidb_lite,disprot,merge,uniprot",
    },
    "get_consensus": {
        "feature": (
            "disorder,phase_separation,binding_mode_disorder_to_disorder,"
            "binding_mode_disorder_to_order,binding_mode_context_dependent"
        ),
        "evidence": "curated,prediction",
    },
}


@register_tool("MobiDBTool")
class MobiDBTool(BaseTool):
    """
    Tool for querying MobiDB protein disorder database.

    Supports:
    - Get protein disorder predictions, curated regions, PTMs, binding modes
    - Get consensus disorder summary for a protein

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "get_protein")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the MobiDB API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"MobiDB API timed out after {self.timeout}s.",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to MobiDB API (mobidb.org).",
            }
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            if status == 404:
                return {
                    "status": "error",
                    "error": "Protein not found in MobiDB. Check the UniProt accession.",
                }
            return {"status": "error", "error": f"MobiDB API HTTP {status}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _fetch_protein_json(self, accession: str) -> Optional[Dict[str, Any]]:
        """Read one protein and its annotation sets from MobiDB v1.

        Returns None if MobiDB has no record for this accession. The result is
        keyed the way MobiDB names its annotation sets ("curated-lip-merge"),
        with regions as [start, end] pairs, both 1-based and inclusive.
        """
        url = f"{MOBIDB_BASE_URL}/protein/{quote(str(accession), safe='')}"
        response = requests.get(
            url, params={"include_sequence": "true"}, timeout=self.timeout
        )
        if response.status_code == 404 and "PROTEIN_NOT_FOUND" in response.text:
            return None
        response.raise_for_status()
        record = response.json()

        response = requests.get(
            f"{url}/annotation-sets",
            params=_ANNOTATION_FILTERS[self.endpoint],
            timeout=self.timeout,
        )
        response.raise_for_status()
        annotation_sets = response.json()["annotation_sets"]

        protein = record.get("protein") or {}
        data = {
            "acc": record["accession"],
            "gene": protein.get("gene"),
            "name": protein.get("name"),
            "reviewed": protein.get("reviewed"),
            "localization": protein.get("localization") or [],
            "organism": (record.get("organism") or {}).get("name"),
            "length": record.get("length"),
            "sequence": record.get("sequence"),
        }
        for entry in annotation_sets:
            regions = entry.get("regions") or []
            pairs = [[region["start"], region["end"]] for region in regions]
            if entry["annotation_id"] == "ptms":
                data["ptms"] = {
                    "names": [region.get("label") for region in regions],
                    "positions": pairs,
                }
                continue
            coverage = entry.get("stored_coverage") or {}
            data[entry["annotation_id"]] = {
                "regions": pairs,
                "content_count": coverage.get("content_count"),
                "content_fraction": coverage.get("content_fraction"),
            }
        return data

    @staticmethod
    def _not_found_error(accession: str) -> Dict[str, Any]:
        """Standard error for an accession MobiDB has no data for."""
        return {
            "status": "error",
            "error": (
                f"No MobiDB data found for accession '{accession}'. "
                "MobiDB expects a UniProt accession (e.g. 'P37840'), "
                "not a UniProt entry name (e.g. 'SNCA_HUMAN')."
            ),
        }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "get_protein":
            return self._get_protein(arguments)
        elif self.endpoint == "get_consensus":
            return self._get_consensus(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _get_protein(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get comprehensive disorder data for a protein from MobiDB."""
        accession = arguments.get("accession", "")
        if not accession:
            return {
                "status": "error",
                "error": "accession is required (UniProt ID, e.g., 'P04637' for TP53).",
            }

        data = self._fetch_protein_json(accession)
        if data is None:
            return self._not_found_error(accession)

        # Extract key disorder data
        prediction = data.get("prediction-disorder-mobidb_lite", {})
        curated_disorder = data.get("curated-disorder-disprot", {})
        # Linear interacting peptides: read the merged curated set, not the
        # single DisProt source. MobiDB aggregates curated LIPs from DisProt,
        # DIBS, ELM, IDEAL, LMPID, MFIB and MoMAP into "curated-lip-merge";
        # "curated-lip-disprot" is one source among those and is often a strict
        # subset -- e.g. P04637 has 2 DisProt LIP regions but 4 merged, and
        # Q9Y6K9 has no DisProt LIP entry at all yet 5 merged regions, so the
        # DisProt-only read reported zero curated LIPs for a protein MobiDB
        # curates. The field is described generically as "linear interacting
        # peptides", so the complete merged set is what it promises.
        curated_lip = data.get("curated-lip-merge", {})

        # Extract PTM info
        ptms = data.get("ptms", {})
        ptm_summary = {}
        if isinstance(ptms, dict):
            ptm_names = ptms.get("names", [])
            ptm_positions = ptms.get("positions", [])
            if not isinstance(ptm_names, list):
                ptm_names = []
            if not isinstance(ptm_positions, list):
                ptm_positions = []
            ptm_total = max(len(ptm_names), len(ptm_positions))
            ptm_offset = max(int(arguments.get("ptm_offset") or 0), 0)
            ptm_limit = max(1, min(int(arguments.get("ptm_limit") or 10), 500))
            page_end = min(ptm_offset + ptm_limit, ptm_total)
            ptm_entries = [
                {
                    "type": ptm_names[index] if index < len(ptm_names) else None,
                    "position": (
                        ptm_positions[index] if index < len(ptm_positions) else None
                    ),
                }
                for index in range(ptm_offset, page_end)
            ]
            next_ptm_offset = page_end if page_end < ptm_total else None
            ptm_summary = {
                "count": ptm_total,
                "returned": len(ptm_entries),
                "truncated": next_ptm_offset is not None,
                "next_offset": next_ptm_offset,
                "types": [entry["type"] for entry in ptm_entries],
                "positions": [entry["position"] for entry in ptm_entries],
                "entries": ptm_entries,
            }

        return {
            "status": "success",
            "data": {
                "accession": data.get("acc"),
                "gene": data.get("gene"),
                "name": data.get("name"),
                "organism": data.get("organism"),
                "length": data.get("length"),
                "sequence": data.get("sequence"),
                "prediction_disorder": {
                    "regions": prediction.get("regions", []),
                    "content_fraction": prediction.get("content_fraction"),
                    "content_count": prediction.get("content_count"),
                },
                "curated_disorder": {
                    "regions": curated_disorder.get("regions", []),
                    "content_count": curated_disorder.get("content_count"),
                },
                "curated_lip": {
                    "regions": curated_lip.get("regions", []),
                    "content_count": curated_lip.get("content_count"),
                    "content_fraction": curated_lip.get("content_fraction"),
                },
                "ptm_summary": ptm_summary,
                "localization": data.get("localization", []),
            },
            "metadata": {
                "source": "MobiDB (mobidb.org)",
                "reviewed": data.get("reviewed"),
            },
        }

    def _get_consensus(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get consensus disorder summary for a protein."""
        accession = arguments.get("accession", "")
        if not accession:
            return {
                "status": "error",
                "error": "accession is required (UniProt ID, e.g., 'P04637' for TP53).",
            }

        data = self._fetch_protein_json(accession)
        if data is None:
            return self._not_found_error(accession)

        # Extract consensus disorder data
        consensus_disorder = data.get("prediction-disorder-mobidb_lite", {})
        curated_merge = data.get("curated-disorder-merge", {})
        phase_sep = data.get("curated-phase_separation-priority", {})

        # Collect all binding mode info
        binding_modes = {}
        for key in data:
            if key.startswith("curated-binding_mode"):
                bm_data = data[key]
                if isinstance(bm_data, dict) and bm_data.get("regions"):
                    binding_modes[key] = {
                        "regions": bm_data.get("regions", []),
                        "content_count": bm_data.get("content_count"),
                    }

        return {
            "status": "success",
            "data": {
                "accession": data.get("acc"),
                "gene": data.get("gene"),
                "name": data.get("name"),
                "organism": data.get("organism"),
                "length": data.get("length"),
                "predicted_disorder": {
                    "regions": consensus_disorder.get("regions", []),
                    "content_fraction": consensus_disorder.get("content_fraction"),
                },
                "curated_disorder_merged": {
                    "regions": curated_merge.get("regions", []),
                },
                "phase_separation": {
                    "regions": phase_sep.get("regions", []),
                },
                "binding_modes": binding_modes,
            },
            "metadata": {
                "source": "MobiDB (mobidb.org)",
            },
        }
