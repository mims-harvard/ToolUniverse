"""Guard: PharmacoDB wrappers request the statistics and links they report on.

Two silent field-axis drops were measured live against https://pharmacodb.ca/graphql
and fixed by widening the GraphQL selection sets. Because these handlers return
the GraphQL response verbatim (no post-filtering), the dropped information is
missing purely because the *query* never asked for it -- so each guard anchors
on the query source of the specific handler. Every anchor below is absent from
that handler on origin/main (count 0), which is what makes the guard red there.

Finding 1 -- PharmacoDB_get_biomarker_assoc (GeneCompoundTissueDataset, 20 fields).
  The tool's own description promises "effect estimate, p-values, FDR". The query
  selected estimate/pvalue_analytic/fdr_analytic and dropped the confidence
  interval around the estimate (lower_analytic/upper_analytic) and the entire
  permutation branch (pvalue_permutation, fdr_permutation, significant_permutation,
  permutation_done) plus df. significant_permutation is the association's
  significance verdict; an estimate with no CI and no permutation check is the
  substance of a "biomarker association", not a trimming.
  Measured: compound_id=49658 (Paclitaxel), tissue=Breast -> every row carried
  all nine values upstream (e.g. estimate=-0.111, CI [-0.459, 0.266], df=27).

Finding 2 -- PharmacoDB_get_drug_targets (drug-target relationships).
  The compound->targets direction returned each target's id and name but dropped
  `genes` -- the Ensembl gene each target maps to (EGFR -> ENSG00000146648) --
  and `compound_uid`. The gene->targets direction dropped `compounds` -- the
  drugs acting on each target -- and `gene_annotation`. For a tool named
  "drug-target relationships" the gene<->drug link is the substance: EGFR's
  gene->targets result dropped 174 compounds (Cetuximab, Erlotinib, ...).
"""

import inspect

import pytest

pytestmark = pytest.mark.unit


def _biomarker_src():
    from tooluniverse.pharmacodb_tool import PharmacoDBTool

    return inspect.getsource(PharmacoDBTool._get_biomarker_associations)


def _drug_targets_src():
    from tooluniverse.pharmacodb_tool import PharmacoDBTool

    return inspect.getsource(PharmacoDBTool._get_drug_targets)


# field -> why it is the substance of the answer, not a lean list row
BIOMARKER_REQUIRED = {
    "lower_analytic": "lower bound of the CI around the reported estimate",
    "upper_analytic": "upper bound of the CI around the reported estimate",
    "lower_permutation": "lower bound of the permutation CI",
    "upper_permutation": "upper bound of the permutation CI",
    "pvalue_permutation": "permutation p-value (robustness of pvalue_analytic)",
    "fdr_permutation": "permutation FDR",
    "significant_permutation": "the association's significance verdict",
    "permutation_done": "whether a permutation test was run at all",
    "df": "degrees of freedom of the model",
}

DRUG_TARGET_REQUIRED = {
    "gene_annotation": "HGNC symbol + genomic location for the queried gene",
    "compound_uid": "the compound's stable PharmacoDB UID (PDBCxxxxx)",
    "compounds {": "the drugs acting on each target (gene->targets direction)",
    "genes {": "the Ensembl gene each target maps to (compound->targets direction)",
}


@pytest.mark.parametrize("field, reason", sorted(BIOMARKER_REQUIRED.items()))
def test_biomarker_query_requests_statistic(field, reason):
    src = _biomarker_src()
    assert field in src, f"biomarker query must request {field!r}: {reason}"


@pytest.mark.parametrize("field, reason", sorted(DRUG_TARGET_REQUIRED.items()))
def test_drug_targets_query_requests_link(field, reason):
    src = _drug_targets_src()
    assert field in src, f"drug-target query must request {field!r}: {reason}"
