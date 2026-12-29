"""
gnomAD Gene Constraint Tool

Fetches gene-level constraint metrics from the gnomAD (Genome Aggregation
Database) GraphQL API and returns a flat, curated summary including pLI,
LOEUF (= oe_lof_upper), missense Z, synonymous Z, and observed/expected
loss-of-function counts.

No API key is required. Endpoint: https://gnomad.broadinstitute.org/api
"""

import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .gnomad_tool import describe_dataset, resolve_dataset_assembly
from .tool_registry import register_tool


# gnomAD's `gnomad_constraint` field does NOT accept a dataset argument; the
# constraint table is selected by `reference_genome`. We expose a `dataset`
# parameter (matching gnomAD's variant-dataset naming) for a familiar interface
# and translate it to the appropriate reference genome:
#   gnomad_r4 / gnomad_r3  -> GRCh38 (gnomAD v4 constraint)
#   gnomad_r2_1 / exac     -> GRCh37 (gnomAD v2.1.1 / ExAC-era constraint)
# The dataset-to-assembly table lives in gnomad_tool so the whole gnomAD family
# resolves assemblies the same way; it matches by prefix, so subsets such as
# gnomad_r3_non_cancer resolve by rule instead of falling through to a default.

_QUERY = """
query GeneConstraint($geneSymbol: String, $geneId: String, $referenceGenome: ReferenceGenomeId!) {
  gene(gene_symbol: $geneSymbol, gene_id: $geneId, reference_genome: $referenceGenome) {
    symbol
    gene_id
    canonical_transcript_id
    mane_select_transcript {
      ensembl_id
      ensembl_version
      refseq_id
      refseq_version
    }
    gnomad_constraint {
      flags
      pli
      oe_lof
      oe_lof_lower
      oe_lof_upper
      oe_lof_percentile
      oe_mis
      oe_mis_lower
      oe_mis_upper
      oe_syn
      oe_syn_lower
      oe_syn_upper
      lof_z
      mis_z
      syn_z
      exp_lof
      obs_lof
      exp_mis
      obs_mis
      exp_syn
      obs_syn
    }
  }
}
"""

# gnomAD attaches `flags` to a constraint record to say that it should NOT be
# read at face value -- its own browser shows them as a caveat beside the table.
# The query did not ask for them, so an outlier gene's metrics came back looking
# like any other gene's. Confirmed live:
#   MUC16  GRCh38  flags ['outlier_mis', 'outlier_syn']  mis_z -8.21  syn_z -4.88
#   MUC16  GRCh37  flags ['mis_too_many', 'syn_outlier'] mis_z -8.06  syn_z -8.41
#   TTN    GRCh38  flags ['outlier_syn']                 syn_z  5.17
#   BRCA1 / CYP2D6 / HBB / GBA1                          flags []
# MUC16's syn_z of -4.88 came back under a return_schema whose own text says the
# synonymous Z "should be near 0", with nothing saying gnomAD classes the gene as
# a synonymous outlier. The two constraint tables spell the flags differently
# (v4 "outlier_mis" vs v2.1.1 "mis_too_many"), so they are reported as gnomAD
# sends them rather than translated, and the ones whose meaning is "distrust a
# specific metric" are named in the warning.
_FLAG_MEANINGS = {
    "outlier_lof": "loss-of-function counts are an outlier",
    "lof_too_many": "more loss-of-function variants than expected (outlier)",
    "outlier_mis": "missense counts are an outlier",
    "mis_too_many": "more missense variants than expected (outlier)",
    "outlier_syn": "synonymous counts are an outlier",
    "syn_outlier": "synonymous counts are an outlier",
    "no_exp_lof": "no expected loss-of-function count could be computed",
    "no_exp_mis": "no expected missense count could be computed",
    "no_exp_syn": "no expected synonymous count could be computed",
    "no_variants": "no variants were observed in this transcript",
}


def _constraint_flag_warning(flags) -> Optional[str]:
    """A sentence that cannot be missed when gnomAD has flagged this gene.

    A list the caller may not read is not a disclosure: the flags decide whether
    the numbers beside them mean anything, so when there are any, say so in prose
    as well.
    """
    if not flags:
        return None
    described = ", ".join(
        f"{flag} ({_FLAG_MEANINGS[flag]})" if flag in _FLAG_MEANINGS else str(flag)
        for flag in flags
    )
    return (
        f"gnomAD FLAGS this gene's constraint: {described}. gnomAD publishes "
        "these as a caveat on the constraint table itself -- the metrics below "
        "are the values gnomAD computed, but it does not consider them reliable "
        "for this gene, so do not read them as evidence of constraint or of its "
        "absence."
    )


@register_tool("GnomADConstraintTool")
class GnomADConstraintTool(BaseTool):
    """
    Get gene-level constraint metrics (pLI, LOEUF, missense/synonymous Z,
    observed/expected LoF) from gnomAD for a gene symbol or Ensembl gene ID.
    """

    ENDPOINT_URL = "https://gnomad.broadinstitute.org/api"

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.timeout = 30

    @staticmethod
    def _resolve_reference(dataset: Optional[str]) -> str:
        """Map a gnomAD dataset id to the constraint reference genome."""
        return resolve_dataset_assembly(dataset)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch curated gene constraint metrics from gnomAD."""
        arguments = arguments or {}
        gene_symbol = arguments.get("gene_symbol")
        gene_id = arguments.get("gene_id")

        if not gene_symbol and not gene_id:
            return {
                "status": "error",
                "error": "Provide either 'gene_symbol' (e.g. BRCA1) or 'gene_id' (Ensembl, e.g. ENSG00000012048).",
            }

        dataset = arguments.get("dataset") or "gnomad_r4"
        reference_genome = self._resolve_reference(dataset)

        variables = {
            "geneSymbol": gene_symbol,
            "geneId": gene_id,
            "referenceGenome": reference_genome,
        }

        try:
            response = requests.post(
                self.ENDPOINT_URL,
                json={"query": _QUERY, "variables": variables},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "User-Agent": "ToolUniverse/1.0",
                },
                timeout=self.timeout,
            )
        except requests.exceptions.RequestException as exc:
            return {
                "status": "error",
                "error": f"gnomAD GraphQL request failed: {exc}",
            }

        try:
            payload = response.json()
        except ValueError:
            return {
                "status": "error",
                "error": (
                    f"gnomAD API returned a non-JSON response "
                    f"(HTTP {response.status_code})."
                ),
            }

        # GraphQL surfaces errors with HTTP 200; check the errors array first.
        errors = payload.get("errors")
        if errors:
            first = errors[0] if isinstance(errors, list) and errors else None
            message = (
                first.get("message")
                if isinstance(first, dict)
                else "gnomAD GraphQL query returned errors"
            )
            return {"status": "error", "error": message or "gnomAD GraphQL error"}

        gene = (payload.get("data") or {}).get("gene")
        if not gene:
            target = gene_symbol or gene_id
            return {
                "status": "error",
                "error": (
                    f"No gene found for '{target}' in gnomAD "
                    f"(reference {reference_genome}). "
                    f"Check the symbol/Ensembl ID (gnomAD uses current HGNC symbols, "
                    f"e.g. GBA1 not GBA)."
                ),
            }

        constraint = gene.get("gnomad_constraint")
        if not constraint:
            return {
                "status": "error",
                "error": (
                    f"Gene '{gene.get('symbol') or gene_id}' found, but no gnomAD "
                    f"constraint metrics are available (reference {reference_genome})."
                ),
            }

        oe_lof_upper = constraint.get("oe_lof_upper")
        flags = constraint.get("flags") or []
        mane = gene.get("mane_select_transcript") or {}
        data = {
            "gene_symbol": gene.get("symbol"),
            "gene_id": gene.get("gene_id"),
            # Same provenance block as the rest of the gnomAD family, so a key
            # added there can never skip this tool. Constraint has no
            # exome/genome split, so no `dataset_note` ever applies.
            **describe_dataset(dataset, assembly=reference_genome),
            # WHICH TRANSCRIPT these metrics are for. gnomAD computes constraint
            # per transcript, not per gene, and the answer named none: a LOEUF
            # for the canonical transcript is not the LOEUF of whichever
            # transcript the caller is reasoning about. Both ids sit on the same
            # `gene` node, so this costs no extra request. `mane_select_*` is
            # null under GRCh37 (confirmed live for TTN and MUC16): MANE Select
            # is defined on GRCh38 only.
            "canonical_transcript_id": gene.get("canonical_transcript_id"),
            "mane_select_transcript_id": mane.get("ensembl_id"),
            "mane_select_refseq_id": (
                f"{mane['refseq_id']}.{mane['refseq_version']}"
                if mane.get("refseq_id") and mane.get("refseq_version")
                else mane.get("refseq_id")
            ),
            # gnomAD's own reliability caveat for these numbers, and the prose
            # form of it. Empty list = gnomAD flags nothing.
            "flags": flags,
            **(
                {"constraint_warning": _constraint_flag_warning(flags)} if flags else {}
            ),
            "pLI": constraint.get("pli"),
            "oe_lof": constraint.get("oe_lof"),
            "oe_lof_lower": constraint.get("oe_lof_lower"),
            "oe_lof_upper": oe_lof_upper,
            # LOEUF is the upper bound of the observed/expected LoF confidence interval.
            "loeuf": oe_lof_upper,
            # Where that LOEUF sits among all genes gnomAD scored -- the form in
            # which LOEUF is normally used (the most-constrained decile), and
            # not derivable from the value alone. Null in the v2.1.1 table
            # (confirmed live: TTN and MUC16 under GRCh37).
            "oe_lof_percentile": constraint.get("oe_lof_percentile"),
            "oe_mis": constraint.get("oe_mis"),
            "oe_mis_lower": constraint.get("oe_mis_lower"),
            "oe_mis_upper": constraint.get("oe_mis_upper"),
            "oe_syn": constraint.get("oe_syn"),
            "oe_syn_lower": constraint.get("oe_syn_lower"),
            "oe_syn_upper": constraint.get("oe_syn_upper"),
            # The LoF Z-score, beside the missense and synonymous ones that were
            # already reported. Omitting only this one left the LoF axis as the
            # single axis with no Z.
            "lof_z": constraint.get("lof_z"),
            "mis_z": constraint.get("mis_z"),
            "syn_z": constraint.get("syn_z"),
            "exp_lof": constraint.get("exp_lof"),
            "obs_lof": constraint.get("obs_lof"),
            # The observed/expected counts the missense and synonymous o/e
            # ratios above are computed from, so each ratio can be checked
            # against its own denominator the way oe_lof already could.
            "exp_mis": constraint.get("exp_mis"),
            "obs_mis": constraint.get("obs_mis"),
            "exp_syn": constraint.get("exp_syn"),
            "obs_syn": constraint.get("obs_syn"),
        }

        return {"status": "success", "data": data}
