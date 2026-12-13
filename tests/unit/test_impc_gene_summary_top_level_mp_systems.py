"""IMPC_get_gene_summary must surface the phenotype systems the gene core holds.

The 'gene' core carries the top-level MP phenotype-system summary under
``significant_top_level_mp_terms`` / ``not_significant_top_level_mp_terms``. It
does NOT send ``top_level_mp_term`` (nor ``mp_term`` / ``mp_id`` / ``hp_term`` /
``disease_id``) at all. The wrapper used to read ``top_level_mp_term``, so
``top_level_mp_terms`` came back ``[]`` on every gene while the core plainly
held the systems -- measured live, Nxn (MGI:109331) has significant vision/eye,
muscle and nervous-system phenotypes.

This guard feeds a gene-core document shaped exactly like the live one (no
``top_level_mp_term`` key, real ``significant_top_level_mp_terms``) and requires
the systems to reach the caller. It fails on the pre-fix read, which returns an
empty list.
"""

from unittest.mock import patch

import pytest

from tooluniverse.impc_tool import IMPCTool

pytestmark = pytest.mark.unit

# A gene-core document in the shape the live Solr 'gene' core returns: the
# system summary is under significant/not_significant_top_level_mp_terms and the
# old top_level_mp_term / mp_term keys are absent entirely.
_GENE_DOC = {
    "mgi_accession_id": "MGI:109331",
    "marker_symbol": "Nxn",
    "marker_name": "nucleoredoxin",
    "marker_type": "protein coding gene",
    "phenotype_status": "Phenotyping finished",
    "significant_top_level_mp_terms": [
        "vision/eye phenotype",
        "muscle phenotype",
        "nervous system phenotype",
    ],
    "not_significant_top_level_mp_terms": [
        "integument phenotype",
        "pigmentation phenotype",
    ],
}


def _fake_solr(core, query, rows=50, start=0, fields=None, filter_query=None):
    if core == "gene":
        return {"status": "success", "response": {"docs": [_GENE_DOC], "numFound": 1}}
    # genotype-phenotype existence check
    return {"status": "success", "response": {"docs": [], "numFound": 9}}


def _summary():
    tool = IMPCTool(
        {
            "name": "IMPC_get_gene_summary",
            "type": "IMPCTool",
            "fields": {"operation": "get_gene_summary"},
        }
    )
    with patch.object(IMPCTool, "_solr_query", side_effect=_fake_solr):
        return tool.run({"gene_symbol": "Nxn"})["data"]


def test_significant_phenotype_systems_reach_the_caller():
    data = _summary()
    assert data["significant_top_level_mp_terms"] == _GENE_DOC[
        "significant_top_level_mp_terms"
    ]
    assert data["not_significant_top_level_mp_terms"] == _GENE_DOC[
        "not_significant_top_level_mp_terms"
    ]


def test_top_level_mp_terms_is_not_silently_empty():
    # The pre-fix handler read gene_data.get("top_level_mp_term", []) and this
    # document has no such key, so it returned []. The field must now carry the
    # systems the core actually holds.
    data = _summary()
    assert data["top_level_mp_terms"] == _GENE_DOC["significant_top_level_mp_terms"]
    assert data["top_level_mp_terms"], "phenotype systems dropped from the summary"


def test_query_requests_the_real_summary_field():
    import inspect

    src = inspect.getsource(IMPCTool._get_gene_summary)
    assert "significant_top_level_mp_terms" in src, (
        "the fl field list must request significant_top_level_mp_terms, the key "
        "the gene core actually populates"
    )
