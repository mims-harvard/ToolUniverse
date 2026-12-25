"""One page of PDB entries must not cost the whole unpaged list.

PDBe's compound/in_pdb endpoint has no paging: asking which structures contain
NAG downloaded every entry (measured 90 s live, 599 KB for HEM) to return ten.
The paged search index answers the same question in about a second.
"""

import json

import pytest

from tooluniverse import pdbe_compound_tool

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


SUMMARY = {"CFF": [{"name": "caffeine", "formula": "C8 H10 N4 O2", "weight": 194.19}]}
SEARCH = {
    "grouped": {
        "pdb_id": {
            "matches": 192,
            "ngroups": 96,
            "groups": [{"groupValue": f"1ab{i}"} for i in range(3)],
        }
    }
}
IN_PDB = {"CFF": [{"pdb_id": "8drp", "ligand_type": "b"}] * 96}


def _patch(monkeypatch):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append((url, params))
        if "search/pdb" in url:
            return _Response(SEARCH)
        if "in_pdb" in url:
            return _Response(IN_PDB)
        return _Response(SUMMARY)

    monkeypatch.setattr(pdbe_compound_tool.requests, "get", fake_get)
    return calls


def _tool():
    return pdbe_compound_tool.PDBECompoundTool(
        {
            "name": "t",
            "type": "PDBECompoundTool",
            "fields": {"endpoint": "get_structures"},
        }
    )


def test_a_page_of_entries_does_not_fetch_the_unpaged_list(monkeypatch):
    """A page of entries does not fetch the unpaged list."""
    calls = _patch(monkeypatch)
    result = _tool().run({"comp_id": "CFF", "limit": 3})
    assert result["status"] == "success"
    assert result["data"]["pdb_entries"] == ["1ab0", "1ab1", "1ab2"]
    assert result["data"]["total_structures"] == 96
    assert not any("in_pdb" in url for url, _ in calls)
    search = next(params for url, params in calls if "search/pdb" in url)
    assert search["rows"] == 3 and search["start"] == 0
    assert search["group.field"] == "pdb_id" and search["group.ngroups"] == "true"


def test_the_answer_says_the_occurrence_qualifiers_were_not_fetched(monkeypatch):
    """The answer says the occurrence qualifiers were not fetched."""
    _patch(monkeypatch)
    data = _tool().run({"comp_id": "CFF"})["data"]
    assert data["occurrences"] == []
    assert "include_occurrences=true" in data["occurrences_note"]


def test_the_qualifiers_are_still_available_on_request(monkeypatch):
    """The qualifiers are still available on request."""
    calls = _patch(monkeypatch)
    data = _tool().run({"comp_id": "CFF", "limit": 2, "include_occurrences": True})[
        "data"
    ]
    assert any("in_pdb" in url for url, _ in calls)
    assert len(data["occurrences"]) == 2
    assert data["occurrences"][0]["ligand_type"] == "b"
    assert data["total_structures"] == 96


def test_a_compound_in_no_entry_is_an_error(monkeypatch):
    """A compound in no entry is an error."""

    def fake_get(url, params=None, timeout=None):
        if "search/pdb" in url:
            return _Response({"grouped": {"pdb_id": {"matches": 0, "ngroups": 0}}})
        return _Response(SUMMARY)

    monkeypatch.setattr(pdbe_compound_tool.requests, "get", fake_get)
    result = _tool().run({"comp_id": "CFF"})
    assert result["status"] == "error"


def test_both_forms_of_a_page_name_the_same_entries(monkeypatch):
    """in_pdb is unordered, so re-running for the qualifiers gave other entries."""
    ids = ["8drp", "1c8l", "6sf9", "2a3b"]

    def fake_get(url, params=None, timeout=None):
        if "search/pdb" in url:
            page = sorted(ids)[params["start"] : params["start"] + params["rows"]]
            groups = [{"groupValue": i} for i in page]
            return _Response(
                {"grouped": {"pdb_id": {"ngroups": len(ids), "groups": groups}}}
            )
        if "in_pdb" in url:
            return _Response({"CFF": [{"pdb_id": i} for i in ids]})
        return _Response(SUMMARY)

    monkeypatch.setattr(pdbe_compound_tool.requests, "get", fake_get)
    page = {"comp_id": "CFF", "limit": 2, "offset": 1}
    plain = _tool().run(page)["data"]
    full = _tool().run({**page, "include_occurrences": True})["data"]
    assert plain["pdb_entries"] == full["pdb_entries"] == ["2a3b", "6sf9"]
    assert [row["pdb_id"] for row in full["occurrences"]] == full["pdb_entries"]
