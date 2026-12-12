# ensembl_vep_tool.py
"""
Ensembl VEP (Variant Effect Predictor) and Variant Recoder API tools for ToolUniverse.

Ensembl VEP predicts functional consequences of genetic variants including
impact on genes, transcripts, and proteins, with SIFT/PolyPhen scores.
The Variant Recoder converts between variant identifier formats.

API: https://rest.ensembl.org/
No authentication required. Rate limited to 15 requests/second.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool
from .http_utils import upstream_reason_suffix

ENSEMBL_BASE_URL = "https://rest.ensembl.org"
ENSEMBL_HEADERS = {"User-Agent": "ToolUniverse/1.0", "Accept": "application/json"}


@register_tool("EnsemblVEPTool")
class EnsemblVEPTool(BaseTool):
    """
    Tool for Ensembl VEP variant annotation and Variant Recoder ID conversion.

    Supports three modes:
    - vep_hgvs: Annotate variants using HGVS notation (e.g., BRAF:p.Val600Glu)
    - vep_id: Annotate variants using dbSNP rsID (e.g., rs7903146)
    - variant_recoder: Convert variant IDs between formats (rsID -> HGVS, SPDI)

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.mode = fields.get("mode", "vep_hgvs")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Ensembl VEP or Variant Recoder API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Ensembl API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Ensembl REST API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"Ensembl API HTTP error: {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Ensembl: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate Ensembl endpoint based on mode."""
        if self.mode == "vep_hgvs":
            return self._vep_hgvs(arguments)
        elif self.mode == "vep_id":
            return self._vep_id(arguments)
        elif self.mode == "variant_recoder":
            return self._variant_recoder(arguments)
        else:
            return {"status": "error", "error": f"Unknown mode: {self.mode}"}

    def _vep_hgvs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Annotate a variant using HGVS notation."""
        hgvs = arguments.get("hgvs_notation", "")
        if not hgvs:
            return {"status": "error", "error": "hgvs_notation parameter is required"}

        species = arguments.get("species", "human")
        url = f"{ENSEMBL_BASE_URL}/vep/{species}/hgvs/{hgvs}"
        params = {"content-type": "application/json"}

        response = requests.get(
            url, params=params, headers=ENSEMBL_HEADERS, timeout=self.timeout
        )
        response.raise_for_status()

        data = response.json()
        if isinstance(data, list) and data:
            result = data[0]
            return {
                "status": "success",
                "data": self._format_vep_result(result),
                "metadata": {
                    "source": "Ensembl VEP",
                    "species": species,
                    "input": hgvs,
                    "api_version": "REST",
                },
            }
        return {
            "status": "success",
            "data": {},
            "metadata": {
                "source": "Ensembl VEP",
                "species": species,
                "input": hgvs,
                "num_results": 0,
            },
        }

    def _vep_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Annotate a variant using dbSNP rsID."""
        variant_id = (
            arguments.get("variant_id")
            or arguments.get("rsid")
            or arguments.get("rs_id")
        )
        if not variant_id:
            return {"status": "error", "error": "variant_id parameter is required"}

        species = arguments.get("species", "human")
        url = f"{ENSEMBL_BASE_URL}/vep/{species}/id/{variant_id}"
        params = {"content-type": "application/json"}

        response = requests.get(
            url, params=params, headers=ENSEMBL_HEADERS, timeout=self.timeout
        )
        response.raise_for_status()

        data = response.json()
        if isinstance(data, list) and data:
            result = data[0]
            return {
                "status": "success",
                "data": self._format_vep_result(result),
                "metadata": {
                    "source": "Ensembl VEP",
                    "species": species,
                    "input": variant_id,
                    "api_version": "REST",
                },
            }
        return {
            "status": "success",
            "data": {},
            "metadata": {
                "source": "Ensembl VEP",
                "species": species,
                "input": variant_id,
                "num_results": 0,
            },
        }

    def _variant_recoder(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Convert variant identifiers between formats."""
        variant_id = arguments.get("variant_id", "")
        if not variant_id:
            return {"status": "error", "error": "variant_id parameter is required"}

        species = arguments.get("species", "human")
        url = f"{ENSEMBL_BASE_URL}/variant_recoder/{species}/{variant_id}"
        params = {"content-type": "application/json"}

        response = requests.get(
            url, params=params, headers=ENSEMBL_HEADERS, timeout=self.timeout
        )
        response.raise_for_status()

        data = response.json()

        # Variant recoder returns list of dicts, each with allele keys
        alleles = []
        if isinstance(data, list):
            for entry in data:
                for allele_key, allele_info in entry.items():
                    if allele_key == "warnings":
                        continue
                    if isinstance(allele_info, dict):
                        alleles.append(
                            {
                                "allele": allele_key,
                                "input": allele_info.get("input", variant_id),
                                "id": allele_info.get("id", []),
                                "hgvsg": allele_info.get("hgvsg", []),
                                "hgvsc": allele_info.get("hgvsc", []),
                                "hgvsp": allele_info.get("hgvsp", []),
                                "spdi": allele_info.get("spdi", []),
                            }
                        )

        return {
            "status": "success",
            "data": alleles,
            "metadata": {
                "source": "Ensembl Variant Recoder",
                "species": species,
                "input": variant_id,
                "num_alleles": len(alleles),
            },
        }

    # Colocated known variants are capped so one dense locus cannot balloon the
    # response. The cap is disclosed (see colocated_variants_total /
    # _truncated below); it was formerly a silent slice of 10.
    COLOCATED_CAP = 25

    def _format_vep_result(self, result: Dict) -> Dict[str, Any]:
        """Format a VEP result, preserving every field the API returns.

        Both sub-lists were formerly narrowed to a fixed allowlist, which
        silently dropped fields VEP actually returns:

        - transcript_consequences lost the cDNA/CDS offsets (cdna_start,
          cdna_end, cds_start, cds_end), hgnc_id and gene_symbol_source, and
          any flags -- all present on a routine coding variant (verified on
          rs121913529 / KRAS).
        - colocated_variants lost clinical significance (clin_sig,
          clin_sig_allele, clin_sig_ref_allele), phenotype_or_disease, pubmed
          citations, var_synonyms and the per-variant coordinates -- keeping
          only id, allele_string and frequencies. clin_sig in particular feeds
          "is this a known pathogenic/risk variant?" filters, which saw the key
          absent and returned empty for every call (verified on rs7903146,
          whose colocated clin_sig is ['risk_factor', 'likely_risk_allele']).

        Each field is now passed through verbatim (null values dropped for
        compactness), so the wrapper no longer decides which parts of the
        annotation the caller is allowed to see, and is robust to VEP adding
        or renaming fields.
        """
        # Transcript consequences: pass through every field, dropping only
        # null values. variant_allele is retained for multi-allelic
        # disambiguation -- e.g. rs1815739 (ACTN3, allele_string C/A/T) is
        # synonymous for A but stop_gained for T on ENST00000502692.
        transcript_consequences = [
            {k: v for k, v in tc.items() if v is not None}
            for tc in result.get("transcript_consequences", [])
        ]

        # Colocated known variants: pass through every field (clin_sig,
        # phenotype_or_disease, pubmed, var_synonyms, coordinates, ...).
        colocated_all = result.get("colocated_variants", []) or []
        colocated = [
            {k: v for k, v in cv.items() if v is not None}
            for cv in colocated_all[: self.COLOCATED_CAP]
        ]

        return {
            "input": result.get("input") or result.get("id"),
            "assembly_name": result.get("assembly_name"),
            "seq_region_name": result.get("seq_region_name"),
            "start": result.get("start"),
            "end": result.get("end"),
            "strand": result.get("strand"),
            "allele_string": result.get("allele_string"),
            "most_severe_consequence": result.get("most_severe_consequence"),
            "transcript_consequences": transcript_consequences,
            "colocated_variants": colocated,
            # Disclose the cap so a truncated list is never read as complete.
            "colocated_variants_total": len(colocated_all),
            "colocated_variants_truncated": len(colocated_all) > self.COLOCATED_CAP,
        }
