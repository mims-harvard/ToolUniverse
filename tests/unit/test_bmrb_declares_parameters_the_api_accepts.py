"""Two BMRB tools advertised inputs that api.bmrb.io rejects outright.

Measured live on 2026-12-28 against https://api.bmrb.io/v2:

* ``/search/chemical_shifts?comp_id=HIS&atom_id=CA&shift_low=50&shift_high=55``
  -> HTTP 400 ``{"error": {"shift_low": ["Unknown field."], "shift_high":
  ["Unknown field."]}}``. The endpoint's real filter is ``shift`` with an
  optional ``threshold``: ``shift=55&threshold=0.5`` returns 5,064 of the
  27,852 HIS/CA rows, all between 54.5 and 55.5 ppm.
* ``/search/fasta/<seq>?type=macromolecules`` -> HTTP 400 ``{"error":
  {"type": ["Invalid value provided. Please select from [polymer, rna,
  dna]"]}}``, while the tool's schema and description both offered
  ``macromolecules``.

Both were whole-call failures, not thinned results: an agent that followed the
schema got an error instead of an answer.

The fake below replays that contract -- the parameter names and values the live
API accepts for each endpoint, and its own 400 body for anything else.
"""

import json
import os
from unittest.mock import Mock

import pytest

pytestmark = pytest.mark.unit

_DATA = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src",
    "tooluniverse",
    "data",
    "bmrb_tools.json",
)

# Recorded from the live API: what each endpoint accepts.
_ACCEPTED_PARAMS = {
    "chemical_shifts": {"comp_id", "atom_id", "shift", "threshold", "database"},
    "fasta": {"type"},
}
_ACCEPTED_VALUES = {"type": {"polymer", "rna", "dna"}}

_SHIFT_TABLE = {
    "columns": [
        "Atom_chem_shift.Entry_ID",
        "Atom_chem_shift.Comp_ID",
        "Atom_chem_shift.Atom_ID",
        "Atom_chem_shift.Val",
    ],
    "data": [["10004", "HIS", "CA", 55.462]],
}
_FASTA_HITS = [{"entry_id": "7111", "entity_id": "1", "percent_id": 100.0}]

_UBIQUITIN = (
    "MQIFVKTLTGKTITLEVEPSDTIENVKAKIQDKEGIPPDQQRLIFAGKQLEDGRTLSDYNIQKESTLHLVLRLRGG"
)


def _config(tool_name):
    with open(_DATA) as fh:
        for cfg in json.load(fh):
            if cfg.get("name") == tool_name:
                return cfg
    raise AssertionError(f"{tool_name} not found in bmrb_tools.json")


def _tool(tool_name):
    from tooluniverse.base_rest_tool import BaseRESTTool

    return BaseRESTTool(_config(tool_name))


def _fake_bmrb(endpoint_kind, payload):
    """Answer like api.bmrb.io: 400 for any parameter it does not know."""

    def request(session, method, url, **kwargs):
        params = kwargs.get("params") or {}
        unknown = {
            key: ["Unknown field."]
            for key in params
            if key not in _ACCEPTED_PARAMS[endpoint_kind]
        }
        for key, value in params.items():
            allowed = _ACCEPTED_VALUES.get(key)
            if allowed is not None and value not in allowed:
                unknown[key] = [
                    "Invalid value provided. Please select from [polymer, rna, dna]"
                ]
        if unknown:
            body = json.dumps({"error": unknown})
            response = Mock(status_code=400, text=body, headers={})
            response.json.return_value = json.loads(body)
            return response
        response = Mock(status_code=200, text="", headers={})
        response.json.return_value = payload
        return response

    return request


def _optional_parameters(tool_name):
    cfg = _config(tool_name)
    required = set(cfg["parameter"].get("required", []))
    return {
        name: prop
        for name, prop in cfg["parameter"]["properties"].items()
        if name not in required
    }


def test_every_declared_chemical_shift_filter_is_one_the_api_accepts(monkeypatch):
    tool = _tool("BMRB_search_chemical_shifts")
    monkeypatch.setattr(
        "tooluniverse.base_rest_tool.request_with_retry",
        _fake_bmrb("chemical_shifts", _SHIFT_TABLE),
    )

    rejected = []
    for name in _optional_parameters("BMRB_search_chemical_shifts"):
        result = tool.run({"comp_id": "HIS", "atom_id": "CA", name: 55})
        if result["status"] != "success":
            rejected.append((name, result.get("detail")))

    assert rejected == [], f"BMRB rejects declared parameter(s): {rejected}"


def test_shift_and_threshold_reach_the_api(monkeypatch):
    tool = _tool("BMRB_search_chemical_shifts")
    sent = {}

    inner = _fake_bmrb("chemical_shifts", _SHIFT_TABLE)

    def request(session, method, url, **kwargs):
        sent.update(kwargs.get("params") or {})
        return inner(session, method, url, **kwargs)

    monkeypatch.setattr("tooluniverse.base_rest_tool.request_with_retry", request)
    result = tool.run(
        {"comp_id": "HIS", "atom_id": "CA", "shift": 55, "threshold": 0.5}
    )

    assert result["status"] == "success"
    assert sent["shift"] == 55
    assert sent["threshold"] == 0.5


def test_sequence_search_only_offers_database_names_bmrb_knows(monkeypatch):
    tool = _tool("BMRB_search_by_sequence")
    monkeypatch.setattr(
        "tooluniverse.base_rest_tool.request_with_retry",
        _fake_bmrb("fasta", _FASTA_HITS),
    )

    declared = _config("BMRB_search_by_sequence")["parameter"]["properties"]["type"]
    assert declared.get("enum") == ["polymer", "rna", "dna"]

    for value in declared["enum"]:
        result = tool.run({"sequence": _UBIQUITIN, "type": value})
        assert result["status"] == "success", (value, result.get("detail"))

    # The old schema's offered value is the one BMRB answers 400 to.
    assert "macromolecules" not in declared["enum"]
