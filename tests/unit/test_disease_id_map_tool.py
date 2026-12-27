"""Disease ids Open Targets does not know are translated through Mondo."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.disease_id_map_tool import DiseaseIdMapTool, _curies

pytestmark = pytest.mark.unit

RA = {
    "id": "MONDO_0008383",
    "name": "rheumatoid arthritis",
    "dbXRefs": ["OMIM:180300", "EFO:0000685"],
    "obsoleteTerms": [],
}
MONDO_MAPPINGS = {
    "OMIM:180300": "MONDO:0008383",
    "EFO:0000685": "MONDO:0008383",
    "UMLS:C0003873": "MONDO:0008383",
    "ICD10CM:M06": "MONDO:0008383",
}


def _response(body):
    r = MagicMock()
    r.json.return_value = body
    return r


def _post(url, json, timeout):
    variables = json["variables"]
    if "ids" in variables:
        known = [RA] if "MONDO_0008383" in variables["ids"] else []
        return _response({"data": {"diseases": known}})
    hits = [{"object": RA}] if variables["term"] == RA["name"] else []
    return _response({"data": {"mapIds": {"mappings": [{"hits": hits}]}}})


def _get(url, params, timeout):
    mondo = MONDO_MAPPINGS.get(params["object_id"])
    return _response({"items": [{"subject_id": mondo}] if mondo else []})


def _run(term):
    tool = DiseaseIdMapTool({"name": "t", "parameter": {"properties": {}}})
    base = "tooluniverse.disease_id_map_tool.requests"
    with patch(f"{base}.post", _post), patch(f"{base}.get", _get):
        return tool.run({"inputId": term})


@pytest.mark.parametrize(
    "term",
    [
        "MONDO:0008383",
        "MONDO_0008383",
        "OMIM:180300",
        "MIM_180300",
        "EFO_0000685",
        "UMLS:C0003873",
        "c0003873",
        "rheumatoid arthritis",
    ],
)
def test_every_vocabulary_reaches_the_disease(term):
    result = _run(term)
    assert result["status"] == "success", result
    mapping = result["data"]["mapIds"]["mappings"][0]
    assert mapping["term"] == term
    assert mapping["hits"][0]["id"] == "MONDO_0008383"
    assert "OMIM:180300" in mapping["hits"][0]["object"]["dbXRefs"]


def test_icd10_subcode_falls_back_to_parent_and_says_so():
    result = _run("ICD10:M06.9")
    assert result["status"] == "success"
    assert "parent code M06" in result["metadata"]["note"]


def test_unknown_identifier_is_an_error_not_an_empty_success():
    result = _run("MedDRA:10039073")
    assert result["status"] == "error"
    assert "OpenTargets_get_disease_ids_by_name" in result["error"]


def test_names_with_underscores_are_not_taken_for_ids():
    assert _curies("type_2_diabetes") == []
    assert _curies("ICD10:E84") == ["ICD10CM:E84", "ICD10WHO:E84"]
    assert _curies("ORPHA:586") == ["Orphanet:586"]
