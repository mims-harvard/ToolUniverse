"""PubChem_get_compound_properties_by_CID reported an empty record as success.

PubChem's /property/<names>/JSON endpoint answers HTTP 200 for a CID it does not
hold, with a row carrying the CID and nothing else. Measured live on 2026-12-29::

    GET /compound/cid/999999999/property/MolecularWeight,IUPACName,ConnectivitySMILES/JSON
    -> 200 {"PropertyTable": {"Properties": [{"CID": 999999999}]}}
    GET /compound/cid/999999999/description/JSON
    -> 404 {"Fault": {"Code": "PUGREST.NotFound", "Message": "Record not found"}}

so the tool returned::

    {"status": "success",
     "data": {"PropertyTable": {"Properties": [{"CID": 999999999}]}}}

A caller reading MolecularWeight found nothing and had no way to tell a wrong
identifier from a property PubChem has not computed -- the same empty row is
also a real compound's honest answer (CID 16132418, insulin aspart, has no
XLogP but does have MolecularWeight 5832). The two are now separated with the
small /description/JSON lookup, and a partly answered row names the properties
that carried no value.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pubchem_tool import PubChemRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
TOOL = "PubChem_get_compound_properties_by_CID"


def _config():
    tools = json.loads((DATA / "pubchem_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == TOOL)


def _response(body, status_code=200):
    resp = MagicMock(status_code=status_code, text=json.dumps(body))
    resp.json.return_value = body
    resp.headers = {"content-type": "application/json"}
    resp.url = ""
    return resp


def _run(arguments, body, record_exists=True):
    """Answer the property request with ``body``; /description/JSON says exists."""
    description = _response(
        {"InformationList": {"Information": [{"CID": 1, "Title": "x"}]}}
        if record_exists
        else {"Fault": {"Code": "PUGREST.NotFound", "Message": "Record not found"}},
        status_code=200 if record_exists else 404,
    )

    def fake_get(url, **kwargs):
        return description if "/description/" in url else _response(body)

    tool = PubChemRESTTool(_config())
    with patch("tooluniverse.pubchem_tool.requests.get", side_effect=fake_get):
        return tool.run(arguments)


def test_a_cid_pubchem_does_not_hold_is_an_error_that_names_it():
    result = _run(
        {"cid": 999999999},
        {"PropertyTable": {"Properties": [{"CID": 999999999}]}},
        record_exists=False,
    )
    assert result["status"] == "error"
    assert "999999999" in result["error"]
    assert "no compound" in result["error"]


def test_a_real_compound_with_no_such_property_is_a_different_error():
    result = _run(
        {"cid": 16132418, "properties": ["XLogP"]},
        {"PropertyTable": {"Properties": [{"CID": 16132418}]}},
        record_exists=True,
    )
    assert result["status"] == "error"
    assert "XLogP" in result["error"]
    # The two cases must not read alike: this one says the record exists.
    assert "holds compound" in result["error"]
    assert "no compound" not in result["error"]


def test_neither_empty_answer_is_reported_as_success():
    for exists in (True, False):
        result = _run(
            {"cid": 999999999},
            {"PropertyTable": {"Properties": [{"CID": 999999999}]}},
            record_exists=exists,
        )
        assert result["status"] != "success"
        assert "PropertyTable" not in json.dumps(result.get("data", {}))


def test_a_property_with_no_value_beside_one_with_a_value_is_named():
    result = _run(
        {"cid": 16132418, "properties": ["MolecularWeight", "XLogP"]},
        {
            "PropertyTable": {
                "Properties": [{"CID": 16132418, "MolecularWeight": "5832"}]
            }
        },
    )
    assert result["status"] == "success"
    assert result["metadata"]["properties_without_a_value"] == ["XLogP"]
    assert result["metadata"]["properties_requested"] == ["MolecularWeight", "XLogP"]


def test_a_legacy_smiles_name_answered_under_the_current_one_is_not_missing():
    result = _run(
        {"cid": 2244, "properties": ["CanonicalSMILES", "MolecularFormula"]},
        {
            "PropertyTable": {
                "Properties": [
                    {
                        "CID": 2244,
                        "MolecularFormula": "C9H8O4",
                        "ConnectivitySMILES": "CC(=O)OC1=CC=CC=C1C(=O)O",
                    }
                ]
            }
        },
    )
    assert result["status"] == "success"
    assert "metadata" not in result


def test_a_fully_answered_request_is_unchanged():
    body = {
        "PropertyTable": {
            "Properties": [
                {
                    "CID": 2244,
                    "MolecularWeight": "180.16",
                    "ConnectivitySMILES": "CC(=O)OC1=CC=CC=C1C(=O)O",
                    "IUPACName": "2-acetyloxybenzoic acid",
                }
            ]
        }
    }
    result = _run({"cid": 2244}, body)
    assert result["status"] == "success"
    assert result["data"] == body
    assert "metadata" not in result
