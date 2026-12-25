"""Finding an EFO term by name, and terms the ontology has retired.

Answers are those of OLS on 2026-12-25, shortened.
"""

import json
from unittest.mock import patch

import pytest
import requests

from tooluniverse.efo_tool import EFOTool, OLSRESTTool

pytestmark = pytest.mark.unit

EFO = "http://www.ebi.ac.uk/efo/"
OBO = "http://purl.obolibrary.org/obo/"


def _reply(body, status=200):
    response = requests.Response()
    response.status_code = status
    response._content = json.dumps(body).encode()
    return response


def _doc(short_form, label, *synonyms):
    return {"short_form": short_form, "label": label, "exact_synonyms": synonyms}


BY_NAME = {
    "ALS": [_doc("MONDO_0004976", "amyotrophic lateral sclerosis", "ALS")],
    "stroke": [
        _doc("HP_0001297", "Stroke"),
        _doc("MONDO_0005098", "stroke disorder", "stroke"),
    ],
    "RA": [
        _doc("HP_0001370", "Rheumatoid arthritis", "RA"),
        _doc("MONDO_0005272", "myelodysplastic syndrome", "RA"),
        _doc("MONDO_0008383", "rheumatoid arthritis", "RA"),
    ],
}
BY_TEXT = {
    "ALS": [_doc("EFO_0006274", "DT40")],
    "Alzheimers": [_doc("EFO_1001870", "late-onset Alzheimer's disease")],
}


def _lookup(disease):
    def send(_session, _method, _url, params=None, **_kwargs):
        table = BY_NAME if params.get("exact") == "true" else BY_TEXT
        return _reply({"response": {"docs": table.get(params["q"], [])}})

    def get(_url, params=None, **_kwargs):
        return send(None, "GET", _url, params)

    with (
        patch("tooluniverse.efo_tool.request_with_retry", side_effect=send),
        patch("tooluniverse.efo_tool.requests.get", side_effect=get),
    ):
        return EFOTool({"name": "OSL"}).run({"disease": disease})


def test_the_term_with_that_name_comes_before_similar_text():
    result = _lookup("ALS")
    assert result["efo_id"] == "MONDO_0004976"
    assert result["matched_on"] == "exact synonym"
    assert "note" not in result


def test_a_disease_comes_before_a_sign_and_the_sign_is_still_listed():
    result = _lookup("stroke")
    assert result["efo_id"] == "MONDO_0005098"
    assert result["other_candidates"][0]["efo_id"] == "HP_0001297"


def test_a_shared_abbreviation_is_said_to_be_shared():
    result = _lookup("RA")
    assert "more than one disease" in result["note"]
    assert "MONDO_0008383" in [c["efo_id"] for c in result["other_candidates"]]


def test_similar_text_is_marked_as_such():
    result = _lookup("Alzheimers")
    assert result["efo_id"] == "EFO_1001870"
    assert result["matched_on"] == "similar text"
    assert "may be another disease" in result["note"]


def test_nothing_found_is_still_null():
    assert _lookup("zzzqqq") is None


def _subtree(kind, obo_id):
    def send(_session, _method, url, params=None, **_kwargs):
        if url.endswith(f"/{kind}"):
            rows = [{"label": "type 1 diabetes"}] if "MONDO_0005015" in url else []
            return _reply(
                {"_embedded": {"terms": rows}, "page": {"totalElements": len(rows)}}
            )
        if "EFO_9999999" in url:
            return _reply({"status": 404}, 404)
        retired = "EFO_0000400" in url
        return _reply(
            {
                "is_obsolete": retired,
                "term_replaced_by": OBO + "MONDO_0005015" if retired else None,
            }
        )

    tool = OLSRESTTool({"name": "o", "fields": {"kind": kind, "ontology_id": "efo"}})
    with patch("tooluniverse.efo_tool.request_with_retry", side_effect=send):
        return tool.run({"obo_id": obo_id})


@pytest.mark.parametrize("kind", ["children", "descendants"])
def test_a_retired_term_gives_the_subtree_of_its_successor(kind):
    data = _subtree(kind, "EFO:0000400")["data"]
    assert [row["label"] for row in data[kind]] == ["type 1 diabetes"]
    assert data["retired_term"] == EFO + "EFO_0000400"
    assert "successor" in data["note"]


@pytest.mark.parametrize("kind", ["children", "descendants"])
def test_an_unknown_term_is_not_a_term_without_children(kind):
    result = _subtree(kind, "EFO:9999999")
    assert result["status"] == "error"
    assert "EFO_9999999" in result["error"]


@pytest.mark.parametrize("kind", ["children", "descendants"])
def test_a_leaf_has_no_children(kind):
    result = _subtree(kind, "MONDO:0000001")
    assert result["status"] == "success"
    assert result["data"]["total_results"] == 0
