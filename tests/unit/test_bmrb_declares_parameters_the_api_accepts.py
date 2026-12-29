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
import requests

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


def _shift_tool():
    """The chemical-shift tool as its config really runs it.

    It is no longer a plain BaseRESTTool: it summarises, pages, and applies
    shift_low/shift_high itself precisely because BMRB rejects those two.
    """
    from tooluniverse.bmrb_tool import BMRBChemicalShiftTool

    assert _config("BMRB_search_chemical_shifts")["type"] == "BMRBChemicalShiftTool"
    return BMRBChemicalShiftTool(_config("BMRB_search_chemical_shifts"))


def _fake_shift_get(sent):
    """A requests.get that answers like api.bmrb.io and records the query."""

    def get(url, params=None, **kwargs):
        params = params or {}
        sent.append(dict(params))
        unknown = {
            key: ["Unknown field."]
            for key in params
            if key not in _ACCEPTED_PARAMS["chemical_shifts"]
        }
        if unknown:
            body = json.dumps({"error": unknown})
            response = Mock(status_code=400, text=body, headers={})
            response.json.return_value = json.loads(body)
            response.raise_for_status.side_effect = requests.exceptions.HTTPError(
                "400", response=response
            )
            return response
        body = json.dumps(_SHIFT_TABLE)
        response = Mock(status_code=200, text=body, headers={})
        response.json.return_value = _SHIFT_TABLE
        response.raise_for_status.return_value = None
        return response

    return get


def test_every_declared_chemical_shift_filter_is_one_the_api_accepts(monkeypatch):
    """Each one either reaches BMRB under a name it knows, or never leaves."""
    tool = _shift_tool()
    sent = []
    monkeypatch.setattr("tooluniverse.bmrb_tool.requests.get", _fake_shift_get(sent))

    rejected, sent_anyway = [], []
    for name in _optional_parameters("BMRB_search_chemical_shifts"):
        sent.clear()
        result = tool.run({"comp_id": "HIS", "atom_id": "CA", name: 1})
        if result["status"] != "success":
            rejected.append((name, result.get("error")))
        for query in sent:
            unknown = set(query) - _ACCEPTED_PARAMS["chemical_shifts"]
            if unknown:
                sent_anyway.append((name, sorted(unknown)))

    assert rejected == [], f"BMRB rejects declared parameter(s): {rejected}"
    assert sent_anyway == [], f"sent to BMRB under a name it rejects: {sent_anyway}"


def test_shift_and_threshold_reach_the_api(monkeypatch):
    tool = _shift_tool()
    sent = []
    monkeypatch.setattr("tooluniverse.bmrb_tool.requests.get", _fake_shift_get(sent))

    result = tool.run({"comp_id": "HIS", "atom_id": "CA", "shift": 55, "threshold": 0.5})

    assert result["status"] == "success"
    assert sent[-1]["shift"] == 55
    assert sent[-1]["threshold"] == 0.5


def test_the_bounds_bmrb_rejects_are_applied_here_instead(monkeypatch):
    """shift_low/shift_high never reach BMRB, and the answer says who applied them."""
    tool = _shift_tool()
    sent = []
    monkeypatch.setattr("tooluniverse.bmrb_tool.requests.get", _fake_shift_get(sent))

    result = tool.run(
        {"comp_id": "HIS", "atom_id": "CA", "shift_low": 60, "shift_high": 70}
    )

    assert result["status"] == "success"
    assert set(sent[-1]) == {"comp_id", "atom_id"}
    applied = result["data"]["shift_bounds_applied_here"]
    assert (applied["rows_before"], applied["rows_after"]) == (1, 0)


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
