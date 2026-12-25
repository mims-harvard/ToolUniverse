"""A bare potency number must say what it is measured in.

PROTAC-DB records carry no units: dc50 = 40 for MZ1 is 40 nM (the published
value), but nothing in the answer said so. ProtParam's positive-charge count
includes histidine while ExPASy's, which the tool says it resembles, does not.
"""

import json

import pytest

from tooluniverse import protacdb_tool, protparam_tool

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)
        self.cookies = {}

    def json(self):
        return self._payload


class _Session:
    def __init__(self, payload):
        self._payload = payload
        self.cookies = {"_xsrf": "x"}

    def get(self, url, timeout=None):
        return _Response({})

    def post(self, url, files=None, timeout=None):
        return _Response(self._payload)


def _tool(monkeypatch, payload):
    tool = protacdb_tool.ProtacDBTool({"name": "t", "type": "ProtacDBTool"})
    monkeypatch.setattr(tool, "_get_session_with_xsrf", lambda: _Session(payload))
    return tool


def test_a_protac_search_labels_dc50_and_dmax(monkeypatch):
    """A PROTAC search labels dc50 and dmax."""
    payload = [{"id_in_database": "1", "dc50": 40.0, "dmax": 98.0}, {"total": 1}]
    result = _tool(monkeypatch, payload).run(
        {"operation": "search_protacs", "target": "BRD4"}
    )
    assert result["status"] == "success"
    assert result["units"]["dc50"].startswith("nM")
    assert "percent" in result["units"]["dmax"]


def test_one_protac_record_labels_its_affinities(monkeypatch):
    """One PROTAC record labels its affinities."""
    result = _tool(monkeypatch, {"id_in_database": "1", "dc50": "0.022"}).run(
        {"operation": "get_protac", "protac_id": "1"}
    )
    assert result["status"] == "success"
    assert result["units"]["ic50_pt"].startswith("nM")


def test_an_unknown_protac_id_is_an_error(monkeypatch):
    """PROTAC-DB answers an id it does not have with 200 {"content": "no"}."""
    result = _tool(monkeypatch, {"content": "no"}).run(
        {"operation": "get_protac", "protac_id": "99999999"}
    )
    assert result["status"] == "error"
    assert "99999999" in result["error"]


def test_protparam_says_which_residues_each_charge_count_covers():
    """ProtParam says which residues each charge count covers."""
    tool = protparam_tool.ProtParamTool({})
    data = tool.run({"sequence": "RKHDE"})["data"]
    assert data["positively_charged_residues"] == 3
    assert data["positively_charged_residues_arg_lys"] == 2
    assert (
        data["charged_residue_definitions"]["positively_charged_residues"]
        == "Arg + Lys + His"
    )
    assert (
        "ExPASy"
        in (data["charged_residue_definitions"]["positively_charged_residues_arg_lys"])
    )
