"""PubChem_get_experimental_properties: every measured value keeps its property, unit and source."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.pubchem_tox_tool import PubChemToxTool

RECORD = {
    "Record": {
        "RecordTitle": "Terfenadine",
        "Reference": [
            {"ReferenceNumber": 1, "SourceName": "HSDB", "URL": "https://example.org/hsdb"},
            {"ReferenceNumber": 2, "SourceName": "DrugBank"},
        ],
        "Section": [
            {
                "TOCHeading": "Chemical and Physical Properties",
                "Section": [
                    {
                        "TOCHeading": "Experimental Properties",
                        "Section": [
                            {
                                "TOCHeading": "Melting Point",
                                "Information": [
                                    {"ReferenceNumber": 2, "Value": {"Number": [147], "Unit": "°C"}},
                                    {"ReferenceNumber": 1, "Value": {"StringWithMarkup": [{"String": "146.5-148.5 °C"}]}},
                                ],
                            },
                            {"TOCHeading": "LogP", "Information": [{"ReferenceNumber": 1, "Value": {"Number": [7.1]}}]},
                        ],
                    }
                ],
            }
        ],
    }
}


def _run(arguments, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = RECORD
    if status != 200:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(response=response)
    tool = PubChemToxTool({"name": "x", "fields": {"endpoint": "experimental_properties"}})
    with patch("tooluniverse.pubchem_tox_tool.requests.get", return_value=response):
        return tool.run(arguments)


@pytest.mark.unit
def test_every_statement_has_its_property_unit_and_source():
    data = _run({"cid": 5405})["data"]
    assert [(r["property"], r["value"], r["unit"], r["source_name"]) for r in data["experimental_properties"]] == [
        ("Melting Point", "147", "°C", "DrugBank"),
        ("Melting Point", "146.5-148.5 °C", None, "HSDB"),
        ("LogP", "7.1", None, "HSDB"),
    ]
    assert data["statements_per_property"] == {"Melting Point": 2, "LogP": 1}


@pytest.mark.unit
def test_one_property_can_be_asked_for():
    answer = _run({"cid": 5405, "property": "logp"})
    assert [r["value"] for r in answer["data"]["experimental_properties"]] == ["7.1"]
    assert answer["data"]["statements_per_property"]["Melting Point"] == 2


@pytest.mark.unit
def test_a_property_that_is_missing_is_said_to_be_missing():
    answer = _run({"cid": 5405, "property": "boiling point"})
    assert answer["data"]["experimental_properties"] == []
    assert "no measured 'boiling point'" in answer["metadata"]["note"]


@pytest.mark.unit
def test_paging():
    answer = _run({"cid": 5405, "limit": 2})
    assert len(answer["data"]["experimental_properties"]) == 2
    assert answer["metadata"]["next_offset"] == 2


@pytest.mark.unit
def test_a_compound_without_any_is_not_called_a_toxicity_failure():
    assert _run({"cid": 1}, status=404)["error"] == "PubChem lists no experimental properties for: 1."
