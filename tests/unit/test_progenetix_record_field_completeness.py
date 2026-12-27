"""The Progenetix record projections must carry the fields their own
descriptions promise.

Measured live (2026-12) against the Beacon v2 endpoint. Each case names the
field, the live value it had, and why it is the substance of the answer:

- A biosample's ``icdoMorphology`` / ``icdoTopography`` are its coded ICD-O
  diagnosis (histology + anatomical site); ``sampleOriginDetail`` is the actual
  tissue (UBERON ``brain``) where the kept ``sampleOriginType`` is only the
  generic specimen class; ``individualId`` is the key joining the sample to
  ``search_individuals``; ``cohorts`` is its study membership. Both biosample
  projections (``search_biosamples`` and ``cnv_search``) share one endpoint and
  had each kept a different subset, so the fields are asserted on both.
- An individual's diagnosis lives under ``diseases`` (a list), never under the
  ``indexDisease`` key the wrapper used to read -- so ``index_disease``,
  ``index_disease_id`` and ``onset_age`` were null on every patient although the
  API states them -- and ``vitalStatus`` (the clinical outcome) was dropped.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.progenetix_tool import ProgenetixTool

pytestmark = pytest.mark.unit


def _tool(endpoint):
    return ProgenetixTool(
        {
            "name": f"Progenetix_{endpoint}",
            "fields": {"endpoint": endpoint},
            "parameter": {"properties": {}},
        }
    )


# A biosample as the live Beacon endpoint answers it.
_BIOSAMPLE = {
    "id": "pgxbs-kftvgi7y",
    "individualId": "pgxind-kftx285v",
    "biosampleStatus": {"id": "EFO:0009656", "label": "neoplastic sample"},
    "histologicalDiagnosis": {"id": "NCIT:C3796", "label": "Gliosarcoma"},
    "icdoMorphology": {"id": "pgx:icdom-94423", "label": "Gliosarcoma"},
    "icdoTopography": {"id": "pgx:icdot-C71.9", "label": "Brain, NOS"},
    "sampleOriginType": {"id": "OBI:0001479", "label": "specimen from organism"},
    "sampleOriginDetail": {"id": "UBERON:0000955", "label": "brain"},
    "pathologicalStage": {"id": "NCIT:C92207", "label": "Stage Unknown"},
    "cohorts": [{"id": "pgx:cohort-TCGA", "label": "TCGA samples"}],
    "externalReferences": [],
}

# An individual as the live Beacon endpoint answers it: diagnosis under
# `diseases`, NOT `indexDisease`; `vitalStatus` present.
_INDIVIDUAL = {
    "id": "pgxind-kftx70zd",
    "sex": {"id": "NCIT:C20197", "label": "male"},
    "diseases": [
        {
            "diseaseCode": {"id": "NCIT:C60781", "label": "Astrocytoma"},
            "onset": {"age": "P30Y", "ageDays": 10957},
            "stage": {"id": "NCIT:C92207", "label": "Stage Unknown"},
        }
    ],
    "vitalStatus": {"status": "DEAD"},
    "externalReferences": [],
}


def _mock_get(monkeypatch, record):
    response = Mock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "response": {"resultSets": [{"resultsCount": 1, "results": [record]}]}
    }
    monkeypatch.setattr(
        "tooluniverse.progenetix_tool.requests.get",
        lambda url, params=None, timeout=None: response,
    )


def test_biosample_carries_icdo_tissue_individual_and_cohorts(monkeypatch):
    _mock_get(monkeypatch, _BIOSAMPLE)
    sample = _tool("biosamples").run({"filters": "NCIT:C3058"})["data"]["biosamples"][0]

    assert sample["icdo_morphology"] == "Gliosarcoma"
    assert sample["icdo_morphology_id"] == "pgx:icdom-94423"
    assert sample["icdo_topography"] == "Brain, NOS"
    assert sample["icdo_topography_id"] == "pgx:icdot-C71.9"
    # The generic kept class vs the actual tissue.
    assert sample["sample_origin_type"] == "specimen from organism"
    assert sample["sample_origin_detail"] == "brain"
    assert sample["sample_origin_detail_id"] == "UBERON:0000955"
    # The join key to search_individuals.
    assert sample["individual_id"] == "pgxind-kftx285v"
    assert sample["cohorts"] == [{"id": "pgx:cohort-TCGA", "label": "TCGA samples"}]


def test_cnv_search_biosample_carries_the_same_classification(monkeypatch):
    # cnv_search hits the same /biosamples endpoint; its sibling must not drop
    # what search_biosamples carries.
    _mock_get(monkeypatch, _BIOSAMPLE)
    sample = _tool("cnv_search").run(
        {"reference_name": "refseq:NC_000007.14", "start": 1, "end": 2}
    )["data"]["biosamples"][0]

    assert sample["icdo_morphology"] == "Gliosarcoma"
    assert sample["icdo_topography"] == "Brain, NOS"
    assert sample["sample_origin_detail"] == "brain"
    assert sample["individual_id"] == "pgxind-kftx285v"
    assert sample["cohorts"] == [{"id": "pgx:cohort-TCGA", "label": "TCGA samples"}]


def test_individual_diagnosis_read_from_diseases_not_absent_indexDisease(monkeypatch):
    _mock_get(monkeypatch, _INDIVIDUAL)
    ind = _tool("individuals").run({"filters": "NCIT:C3058"})["data"]["individuals"][0]

    # These were null on every patient while the wrapper read `indexDisease`.
    assert ind["index_disease"] == "Astrocytoma"
    assert ind["index_disease_id"] == "NCIT:C60781"
    assert ind["onset_age"] == "P30Y"
    assert ind["disease_stage"] == "Stage Unknown"
    assert ind["disease_stage_id"] == "NCIT:C92207"
    # Dropped outright before.
    assert ind["vital_status"] == "DEAD"


def test_individual_handler_does_not_read_the_absent_indexDisease_key():
    # The field the wrapper used to read does not exist in the live response,
    # so any read of it is guaranteed-null and must be gone.
    import inspect

    source = inspect.getsource(ProgenetixTool._get_individuals)
    # The old read, `ind.get("indexDisease", {})`, was present three times and
    # is now gone; the field name may still be named in a comment.
    assert 'get("indexDisease"' not in source
