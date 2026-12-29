"""MobiDB is read from its v1 resources, and an unknown protein stays an error.

/api/download is the endpoint MobiDB keeps for compatibility; it answered an
unknown identifier with HTTP 200 and an empty body. v1 answers 404 with the code
PROTEIN_NOT_FOUND. Answers recorded from mobidb.org on 2026-12-28, shortened.
"""

import json

import pytest
import requests

from tooluniverse.mobidb_tool import MobiDBTool

pytestmark = pytest.mark.unit

RECORD = {
    "accession": "P37840",
    "length": 140,
    "protein": {
        "name": "Alpha-synuclein",
        "gene": "SNCA",
        "reviewed": True,
        "localization": ["Cytoplasm", "Membrane"],
    },
    "organism": {"name": "Homo sapiens (Human)", "taxon_id": 9606},
    "sequence": "MDVFMKGLSK",
}


def _set(annotation_id, regions, count, fraction):
    return {
        "annotation_id": annotation_id,
        "regions": [{"start": a, "end": b} for a, b in regions],
        "coverage": {"residue_count": count, "fraction": fraction + 0.0001},
        "stored_coverage": {"content_count": count, "content_fraction": fraction},
    }


SETS = {
    "accession": "P37840",
    "coordinate_system": "1-based-inclusive",
    "annotation_sets": [
        _set("curated-disorder-disprot", [[1, 140]], 140, 1.0),
        _set("curated-lip-merge", [[1, 95]], 95, 0.679),
        _set("curated-binding_mode_disorder_to_order-idea", [[1, 95]], 95, 0.679),
        {
            "annotation_id": "ptms",
            "regions": [
                {"start": 1, "end": 1, "label": "N-acetylmethionine"},
                {"start": 87, "end": 87, "label": "Phosphoserine"},
            ],
        },
    ],
    "issues": [],
}

NOT_FOUND = {
    "error": {
        "code": "PROTEIN_NOT_FOUND",
        "message": "Protein not found: SNCA_HUMAN",
        "parameter": "acc",
    }
}


def _response(status, body):
    response = requests.Response()
    response.status_code = status
    response._content = body if isinstance(body, bytes) else json.dumps(body).encode()
    return response


@pytest.fixture
def service(monkeypatch):
    """Answer /protein/{acc} and /annotation-sets, and keep the calls."""
    calls = []
    answers = {"record": (200, RECORD), "sets": (200, SETS)}

    def get(url, params=None, **kwargs):
        calls.append((url, params))
        return _response(
            *answers["sets" if url.endswith("/annotation-sets") else "record"]
        )

    monkeypatch.setattr("tooluniverse.mobidb_tool.requests.get", get)
    return calls, answers


def _run(endpoint, accession="P37840"):
    tool = MobiDBTool({"name": "MobiDB_test", "fields": {"endpoint": endpoint}})
    return tool.run({"accession": accession})


def test_protein_is_read_from_v1_with_the_fields_it_always_had(service):
    result = _run("get_protein")

    assert [url for url, _ in service[0]] == [
        "https://mobidb.org/api/v1/protein/P37840",
        "https://mobidb.org/api/v1/protein/P37840/annotation-sets",
    ]
    assert result["status"] == "success"
    data = result["data"]
    assert (data["accession"], data["gene"], data["length"]) == ("P37840", "SNCA", 140)
    assert data["organism"] == "Homo sapiens (Human)"
    assert data["sequence"] == "MDVFMKGLSK"
    assert data["localization"] == ["Cytoplasm", "Membrane"]
    assert data["curated_disorder"] == {"regions": [[1, 140]], "content_count": 140}
    assert data["curated_lip"] == {
        "regions": [[1, 95]],
        "content_count": 95,
        "content_fraction": 0.679,
    }
    assert data["ptm_summary"]["entries"] == [
        {"type": "N-acetylmethionine", "position": [1, 1]},
        {"type": "Phosphoserine", "position": [87, 87]},
    ]
    assert result["metadata"]["reviewed"] is True


def test_consensus_reads_every_curated_binding_mode(service):
    result = _run("get_consensus")

    assert result["data"]["binding_modes"] == {
        "curated-binding_mode_disorder_to_order-idea": {
            "regions": [[1, 95]],
            "content_count": 95,
        }
    }
    assert service[0][1][1]["evidence"] == "curated,prediction"


@pytest.mark.parametrize("endpoint", ["get_protein", "get_consensus"])
def test_unknown_protein_gives_actionable_error(service, endpoint):
    service[1]["record"] = (404, NOT_FOUND)

    result = _run(endpoint, "SNCA_HUMAN")

    assert result["status"] == "error"
    assert "SNCA_HUMAN" in result["error"]
    assert "UniProt accession" in result["error"]


@pytest.mark.parametrize(
    "answer", [(503, b"unavailable"), (200, b"<!doctype html><html></html>")]
)
@pytest.mark.parametrize("part", ["record", "sets"])
def test_an_outage_or_a_web_page_is_an_error_and_not_an_empty_protein(
    service, part, answer
):
    service[1][part] = answer

    result = _run("get_protein")

    assert result["status"] == "error"
    assert "No MobiDB data found" not in result["error"]
