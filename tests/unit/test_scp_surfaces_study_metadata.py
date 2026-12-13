"""Guard: the Single Cell Portal search summary must surface the study's own
facet metadata (species, disease, organ, sex, library preparation protocol)
and its study_source.

The /search endpoint attaches a ``metadata`` block and a ``study_source`` to
every study; before the fix ``_summarize_study`` dropped both, so a search for
single-cell studies came back with no organism, disease or organ -- the
substance of what the tool's own description ("searches ... metadata") promises.
The public catalog endpoint (/site/studies) does not carry them, so for
SCP_list_studies / SCP_get_study they are null, not missing.

Each case is a measured list entry with the reason beside it; restoring the old
projection (no metadata / no study_source keys) turns every one red.
"""

import inspect

import pytest

from tooluniverse import single_cell_portal_tool as scp_module
from tooluniverse.single_cell_portal_tool import _summarize_study

pytestmark = pytest.mark.unit


# One real search record (shape taken live from
# /search?type=study&terms="B cell", SCP1317) -> the fields that must survive.
_SEARCH_RECORD = {
    "accession": "SCP1317",
    "name": "SARS-CoV-2 Antibodies",
    "description": "Monoclonal antibodies ...",
    "cell_count": 6050,
    "gene_count": 10817,
    "study_url": "/single_cell/study/SCP1317/sars-cov-2-antibodies",
    "study_source": "SCP",
    "metadata": {
        "disease": ["COVID-19"],
        "organ": ["blood"],
        "species": ["Homo sapiens"],
        "sex": ["female", "male"],
        "library_preparation_protocol": ["10X 5' v2 sequencing"],
    },
}


def test_search_summary_surfaces_study_source():
    out = _summarize_study(_SEARCH_RECORD, 500)
    assert out["study_source"] == "SCP", "which portal the study comes from"


def test_search_summary_surfaces_the_metadata_facets():
    out = _summarize_study(_SEARCH_RECORD, 500)
    md = out["metadata"]
    # the organism, disease and organ are the substance of a study search
    assert md["species"] == ["Homo sapiens"]
    assert md["disease"] == ["COVID-19"]
    assert md["organ"] == ["blood"]
    assert md["sex"] == ["female", "male"]
    assert md["library_preparation_protocol"] == ["10X 5' v2 sequencing"]


def test_catalog_record_reports_null_not_a_missing_key():
    # /site/studies rows have no metadata/study_source; absence must be visible
    # as an explicit null, never as a missing key (which reads as "field gone").
    catalog_record = {
        "accession": "SCP1",
        "name": " Adult mouse hippocampus ",
        "description": "d",
        "cell_count": 1234,
        "gene_count": 20000,
    }
    out = _summarize_study(catalog_record, 300)
    assert "metadata" in out and out["metadata"] is None
    assert "study_source" in out and out["study_source"] is None


def test_source_reads_the_dropped_keys():
    """The summary must read the two keys it dropped before the fix."""
    src = inspect.getsource(scp_module)
    assert 'study.get("metadata")' in src, "metadata block must be read"
    assert 'study.get("study_source")' in src, "study_source must be read"
