# pdbe_validation_tool.py
"""
PDBe Validation tool for ToolUniverse.

Provides structure quality validation data from PDBe, including
global percentile scores and residue-level outlier information.

API: https://www.ebi.ac.uk/pdbe/api/validation/
No authentication required.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

PDBE_BASE_URL = "https://www.ebi.ac.uk/pdbe/api"


@register_tool("PDBeValidationTool")
class PDBeValidationTool(BaseTool):
    """
    Tool for querying PDBe structure validation data.

    Supports:
    - Global quality percentile scores (Ramachandran, rotamer, clashscore)
    - Residue-level validation outliers

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "quality_scores")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the PDBe Validation API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"PDBe API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to PDBe API"}
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            return {
                "status": "error",
                "error": f"PDBe API HTTP {status}: structure may not exist or have validation data",
            }
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "quality_scores":
            return self._get_quality_scores(arguments)
        elif self.endpoint == "outlier_residues":
            return self._get_outlier_residues(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _get_quality_scores(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get global quality validation percentile scores."""
        pdb_id = arguments.get("pdb_id", "").lower()
        if not pdb_id:
            return {"status": "error", "error": "pdb_id is required (e.g., '4hhb')."}

        url = f"{PDBE_BASE_URL}/validation/global-percentiles/entry/{pdb_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        entry = data.get(pdb_id, {})
        if not entry:
            return {
                "status": "error",
                "error": f"No validation data found for PDB {pdb_id}",
            }

        # The endpoint returns a variable set of percentile metrics depending
        # on the structure's experimental method. The wrapper used to read
        # only three (Ramachandran, rotamer, clashscore) and silently drop the
        # rest -- notably `percent-RSRZ-outliers` (real-space electron-density
        # fit, the headline X-ray reliability metric), `DCC_Rfree` (model-vs-
        # data agreement) and `RNAsuiteness` (the only backbone-geometry metric
        # for RNA). An RNA entry such as 1ehz has neither Ramachandran nor
        # rotamer scores, so the old wrapper returned clashscore alone and hid
        # both RNA-relevant metrics. Every metric shares the same
        # rawvalue/absolute/relative shape, so each is read by name and any
        # not in the friendly-name map is passed through under its own key.
        metric_names = {
            "percent-rama-outliers": "ramachandran_outliers",
            "percent-rota-outliers": "rotamer_outliers",
            "clashscore": "clashscore",
            "percent-RSRZ-outliers": "rsrz_outliers",
            "DCC_Rfree": "dcc_rfree",
            "RNAsuiteness": "rna_suiteness",
        }
        quality_metrics = {}
        for api_key, value in entry.items():
            if not isinstance(value, dict):
                continue
            friendly = metric_names.get(api_key, api_key)
            quality_metrics[friendly] = {
                "raw_value": value.get("rawvalue"),
                "absolute_percentile": value.get("absolute"),
                "relative_percentile": value.get("relative"),
            }

        return {
            "status": "success",
            "data": {
                "pdb_id": pdb_id,
                "quality_metrics": quality_metrics,
            },
            "metadata": {
                "source": "PDBe Validation API (ebi.ac.uk/pdbe)",
                "description": "Percentile scores: higher = better quality. Absolute = vs all structures. Relative = vs similar resolution.",
            },
        }

    def _get_outlier_residues(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get residue-level validation outliers."""
        pdb_id = arguments.get("pdb_id", "").lower()
        if not pdb_id:
            return {"status": "error", "error": "pdb_id is required (e.g., '4hhb')."}

        url = f"{PDBE_BASE_URL}/validation/residuewise_outlier_summary/entry/{pdb_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        entry = data.get(pdb_id, {})
        if not entry:
            return {
                "status": "error",
                "error": f"No validation outlier data found for PDB {pdb_id}",
            }

        molecules = []
        total_outliers = 0

        def _residue(res, model_id):
            # author_insertion_code and alt_code uniquely locate a residue
            # when a chain has insertion codes or alternate conformations;
            # dropping them collapsed e.g. 52 and 52A into one row. model_id
            # says which model the outlier is in -- without it a multi-model
            # (NMR) entry's residues were flattened into one list with no way
            # to tell model 1's outliers from model 5's.
            return {
                "model_id": model_id,
                "residue_number": res.get("residue_number"),
                "author_residue_number": res.get(
                    "author_residue_number",
                    res.get("residue_number"),
                ),
                "author_insertion_code": res.get("author_insertion_code"),
                "alt_code": res.get("alt_code"),
                "outlier_types": list(res.get("outlier_types", [])),
            }

        mol_data = entry.get("molecules", [])
        for mol in mol_data:
            entity_id = mol.get("entity_id")
            chains_data = mol.get("chains", [])
            chains = []
            for chain in chains_data:
                chain_id = chain.get("chain_id")
                models = chain.get("models", [])
                outlier_residues = []

                # Models is a list of {model_id, residues} objects
                if isinstance(models, list):
                    for model in models:
                        model_id = model.get("model_id")
                        for res in model.get("residues", []):
                            if res.get("outlier_types"):
                                outlier_residues.append(_residue(res, model_id))
                                total_outliers += 1
                elif isinstance(models, dict):
                    # Fallback for dict format
                    for model_id, residues in models.items():
                        for res in residues:
                            if res.get("outlier_types"):
                                outlier_residues.append(_residue(res, model_id))
                                total_outliers += 1

                chains.append(
                    {
                        "chain_id": chain_id,
                        "struct_asym_id": chain.get("struct_asym_id"),
                        "outlier_residues": outlier_residues,
                    }
                )

            molecules.append(
                {
                    "entity_id": entity_id,
                    "chains": chains,
                }
            )

        return {
            "status": "success",
            "data": {
                "pdb_id": pdb_id,
                "molecules": molecules,
            },
            "metadata": {
                "source": "PDBe Validation API (ebi.ac.uk/pdbe)",
                "total_outlier_residues": total_outliers,
            },
        }
