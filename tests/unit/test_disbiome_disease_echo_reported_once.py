"""A Disbiome experiment row stops echoing the caller's disease filter.

Measured on origin/main with ``{"operation": "search_experiments", "disease":
"Crohn's disease", "limit": 50}``: 50 rows of 24 fields, eight of which held
the same value in all 50 -- ``disease_id`` 3, ``disease_name`` "Crohn's
Disease", ``meddra_id`` 10011401, ``meddra_level`` "preferred_term",
``host_type`` "Human", ``location_level`` "3", and ``methodological_detail_id``
and ``ratio`` null throughout. They were 9,350 of the 33,866 characters of
rows, 28%, and the first six only restate the filter the caller supplied, which
``metadata.filters`` already reports.

They now move into ``metadata.same_in_every_experiment`` once. The decision is
taken on the answer at hand rather than from a fixed list, because the disease
fields are constant only *because* the caller narrowed to one disease: an
organism-only search spans several diseases, and there they are real per-row
data. ``test_an_organism_search_keeps_the_disease_on_every_row`` is that case.

The HTTP layer is mocked the way ``test_microbiome_disease_tools.py`` mocks it:
``tooluniverse.disbiome_tool.requests.get``. No network.
"""

from unittest.mock import MagicMock, patch

import pytest

import tooluniverse.disbiome_tool as disbiome_tool
from tooluniverse.disbiome_tool import DisbiomeTool

pytestmark = pytest.mark.unit


def _experiment(experiment_id, organism, ncbi_id, outcome, disease="Crohn's Disease"):
    """Shape mirrors https://disbiome.ugent.be:8080/experiment exactly."""
    return {
        "experiment_id": experiment_id,
        "methodological_detail_id": None,
        "qualitative_outcome": outcome,
        "disease_id": 3 if disease == "Crohn's Disease" else 11,
        "meddra_level": "preferred_term",
        "meddra_id": 10011401 if disease == "Crohn's Disease" else 10012735,
        "location_id": 10,
        "location_name": "Lumen",
        "location_level": "3",
        "disease_name": disease,
        "organism_id": ncbi_id,
        "organism_name": organism,
        "organism_ncbi_id": ncbi_id,
        "subject_value": "0.0000",
        "control_value": "6.4100",
        "ratio": None,
        "method_name": "Denaturating gradient gel electrophoresis (DGGE)",
        "sample_name": "Faeces",
        "host_type": "Human",
        "host_id": 3,
        "publication_id": 3,
        "control_name": "Healthy control",
        "response_name": "Median intensity",
        "response_unit": "Median intensity",
    }


CROHN_COLLECTION = [
    _experiment(20, "Faecalibacterium prausnitzii", 853, "Reduced"),
    _experiment(21, "Escherichia coli", 562, "Elevated"),
    _experiment(22, "Bacteroides fragilis", 817, "Reduced"),
    _experiment(99, "Faecalibacterium prausnitzii", 853, "Reduced", disease="Diabetes"),
]


@pytest.fixture(autouse=True)
def _clear_cache():
    disbiome_tool._CACHE.clear()
    yield
    disbiome_tool._CACHE.clear()


def _search(collection, arguments):
    response = MagicMock(status_code=200)
    response.json.return_value = collection
    response.raise_for_status.return_value = None
    tool = DisbiomeTool({"name": "Disbiome_search_experiments", "type": "DisbiomeTool"})
    with patch("tooluniverse.disbiome_tool.requests.get", return_value=response):
        return tool.run({"operation": "search_experiments", **arguments})


def test_the_disease_filter_is_not_echoed_on_every_experiment():
    result = _search(CROHN_COLLECTION, {"disease": "Crohn's disease"})

    assert len(result["data"]) == 3
    for row in result["data"]:
        for field in (
            "disease_id",
            "disease_name",
            "meddra_id",
            "meddra_level",
            "host_id",
            "host_type",
            "location_level",
            "methodological_detail_id",
            "ratio",
        ):
            assert field not in row, f"{field} is still repeated on every row"


def test_the_disease_is_still_reachable_in_the_envelope():
    result = _search(CROHN_COLLECTION, {"disease": "Crohn's disease"})

    # A caller reading one experiment must still be able to say which disease
    # and which MedDRA term it is about.
    assert result["metadata"]["same_in_every_experiment"] == {
        "disease_id": 3,
        "disease_name": "Crohn's Disease",
        "meddra_id": 10011401,
        "meddra_level": "preferred_term",
        "host_id": 3,
        "host_type": "Human",
        "location_level": "3",
        "methodological_detail_id": None,
        "ratio": None,
    }


def test_the_finding_always_stays_on_the_row():
    result = _search(CROHN_COLLECTION, {"disease": "Crohn's disease"})

    assert [row["organism_name"] for row in result["data"]] == [
        "Faecalibacterium prausnitzii",
        "Escherichia coli",
        "Bacteroides fragilis",
    ]
    assert [row["qualitative_outcome"] for row in result["data"]] == [
        "Reduced",
        "Elevated",
        "Reduced",
    ]
    assert [row["organism_ncbi_id"] for row in result["data"]] == [853, 562, 817]
    assert [row["subject_value"] for row in result["data"]] == ["0.0000"] * 3


def test_the_answer_says_which_fields_it_reported_once():
    note = _search(CROHN_COLLECTION, {"disease": "Crohn's disease"})["metadata"][
        "fields_reported_once"
    ]

    for field in ("disease_name", "meddra_id", "host_type", "ratio"):
        assert field in note
    # The caveat matters as much as the list: the next call may differ.
    assert "not narrowed to one disease" in note


def test_an_organism_search_keeps_the_disease_on_every_row():
    # No disease filter: the two matching experiments are from two diseases, so
    # the disease fields are real per-row data and must not be lifted.
    result = _search(CROHN_COLLECTION, {"organism": "Faecalibacterium"})

    assert [row["disease_name"] for row in result["data"]] == [
        "Crohn's Disease",
        "Diabetes",
    ]
    assert [row["meddra_id"] for row in result["data"]] == [10011401, 10012735]
    lifted = result["metadata"].get("same_in_every_experiment", {})
    assert "disease_name" not in lifted and "meddra_id" not in lifted
    # What really is the same in both rows still moves.
    assert lifted["host_type"] == "Human"


def test_the_existing_metadata_is_untouched():
    metadata = _search(CROHN_COLLECTION, {"disease": "Crohn's disease"})["metadata"]

    assert metadata["total_matches"] == 3
    assert metadata["returned"] == 3
    assert metadata["filters"] == {"disease": "Crohn's disease", "organism": None}
    assert "client-side" in metadata["note"]
    assert metadata["source"].endswith("/experiment")
