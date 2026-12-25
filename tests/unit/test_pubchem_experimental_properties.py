"""PubChem_get_experimental_properties: every measured value keeps its property, unit and source."""

import base64
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.pubchem_tox_tool import PubChemToxTool

RECORD = {
    "Record": {
        "RecordTitle": "Terfenadine",
        "Reference": [
            {
                "ReferenceNumber": 1,
                "SourceName": "HSDB",
                "URL": "https://example.org/hsdb",
            },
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
                                    {
                                        "ReferenceNumber": 2,
                                        "Value": {"Number": [147], "Unit": "°C"},
                                    },
                                    {
                                        "ReferenceNumber": 1,
                                        "Value": {
                                            "StringWithMarkup": [
                                                {"String": "146.5-148.5 °C"}
                                            ]
                                        },
                                    },
                                ],
                            },
                            {
                                "TOCHeading": "LogP",
                                "Information": [
                                    {"ReferenceNumber": 1, "Value": {"Number": [7.1]}}
                                ],
                            },
                        ],
                    }
                ],
            }
        ],
    }
}


def _run(arguments, status=200, body=None):
    response = MagicMock(status_code=status)
    response.json.return_value = RECORD if body is None else body
    if status != 200:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            response=response
        )
    tool = PubChemToxTool(
        {"name": "x", "fields": {"endpoint": "experimental_properties"}}
    )
    with patch("tooluniverse.pubchem_tox_tool.requests.get", return_value=response):
        return tool.run(arguments)


@pytest.mark.unit
def test_every_statement_has_its_property_unit_and_source():
    data = _run({"cid": 5405})["data"]
    assert [
        (r["property"], r["value"], r["unit"], r["source_name"])
        for r in data["experimental_properties"]
    ] == [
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
    assert "matches 'boiling point'" in answer["metadata"]["note"]


@pytest.mark.unit
def test_paging():
    answer = _run({"cid": 5405, "limit": 2})
    assert len(answer["data"]["experimental_properties"]) == 2
    assert answer["metadata"]["next_offset"] == 2


NO_RECORD = {"Fault": {"Code": "PUGVIEW.NotFound", "Message": "No record found"}}
NO_DATA = {"Fault": {"Code": "PUGVIEW.NotFound", "Message": "No data found"}}


@pytest.mark.unit
def test_a_compound_without_any_is_not_called_a_toxicity_failure():
    error = _run({"cid": 1}, status=404, body=NO_DATA)["error"]
    assert "lists no experimental properties" in error
    assert "toxicity" not in error


@pytest.mark.unit
def test_an_identifier_pubchem_has_no_record_of_is_not_an_empty_section():
    """PUG View says which of the two a 404 is; both were reported as the second."""
    error = _run({"cid": 999999999}, status=404, body=NO_RECORD)["error"]
    assert "has no compound" in error
    assert "999999999" in error
    assert "lists no experimental properties" not in error


@pytest.mark.unit
def test_a_record_that_carries_nothing_under_the_heading_says_so():
    error = _run({"cid": 160000000}, status=404, body=NO_DATA)["error"]
    assert "The compound itself is in PubChem" in error


@pytest.mark.unit
def test_an_unexplained_404_does_not_claim_that_the_compound_exists():
    error = _run({"cid": 5}, status=404, body={})["error"]
    assert "itself is in PubChem" not in error


PKA_AND_TABLE = {
    "Record": {
        "Section": [
            {
                "TOCHeading": "Experimental Properties",
                "Section": [
                    {
                        "TOCHeading": "Dissociation Constants",
                        "Information": [
                            {
                                "Name": "Acidic pKa",
                                "Value": {"StringWithMarkup": [{"String": "3.47"}]},
                            },
                            {"Value": {"ExternalTableName": "iupacpka"}},
                        ],
                    },
                    {
                        "TOCHeading": "Flash Point",
                        "Information": [
                            {
                                "Value": {
                                    "Binary": [
                                        base64.b64encode(
                                            '"96","17 °C"\n'.encode("latin-1")
                                        ).decode()
                                    ],
                                    "MimeType": "text/csv",
                                }
                            }
                        ],
                    },
                ],
            }
        ]
    }
}


@pytest.mark.unit
@pytest.mark.parametrize("asked", ["pKa", "acidic pka", "dissociation constants"])
def test_pka_is_found_under_pubchems_own_heading(asked):
    """PubChem calls it Dissociation Constants; "pka" got "no measured 'pka'"."""
    rows = _run({"cid": 2244, "property": asked}, body=PKA_AND_TABLE)["data"][
        "experimental_properties"
    ]
    assert (rows[0]["name"], rows[0]["value"]) == ("Acidic pKa", "3.47")


@pytest.mark.unit
def test_a_table_inside_the_record_is_not_dropped():
    data = _run({"cid": 702, "property": "flash"}, body=PKA_AND_TABLE)["data"]
    assert data["experimental_properties"][0]["value"] == '"96","17 °C"'
    assert data["statements_per_property"]["Flash Point"] == 1
