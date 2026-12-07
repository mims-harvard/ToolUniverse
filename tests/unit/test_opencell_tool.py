"""Mocked unit tests for OpenCellTool.

Cover the three operations, the cell_line -> best_pulldown resolution path for
interactors, the default omission of non-significant hits (with disclosure),
and the not-found translations for OpenCell's HTTP 500 on unknown ids.
No network access: requests.get is monkeypatched.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.opencell_tool import OpenCellTool

pytestmark = pytest.mark.unit


class _FakeResponse:
    def __init__(self, json_data=None, status_code=200):
        self._json = json_data if json_data is not None else {}
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests

            raise requests.exceptions.HTTPError(response=self)

    def json(self):
        return self._json


def _tool():
    return OpenCellTool({"name": "OpenCell_test"})


def _route(mapping, monkeypatch):
    """Map URL path suffix -> _FakeResponse."""

    def fake_get(url, *a, **k):
        for suffix, resp in mapping.items():
            if url.endswith(suffix):
                return resp
        raise AssertionError(f"unexpected URL {url}")

    monkeypatch.setattr("tooluniverse.opencell_tool.requests.get", fake_get)


def test_search_target_success(monkeypatch):
    """Fuzzy search returns the matched target and its cell_line_id."""
    body = {
        "approved_gene_name": "STX7",
        "exact_match_found": True,
        "hits": [{"gene_name": "STX7", "published_cell_line_id": 765}],
        "is_valid_gene_name": True,
    }
    _route({"/fsearch/STX7": _FakeResponse(body)}, monkeypatch)
    result = _tool().run({"operation": "search_target", "gene_name": "STX7"})
    assert result["status"] == "success"
    assert result["data"]["hits"][0]["published_cell_line_id"] == 765


def test_search_target_missing_gene():
    """search_target without gene_name errors, never raises."""
    result = _tool().run({"operation": "search_target"})
    assert result["status"] == "error"
    assert "gene_name" in result["error"]


def test_get_cell_line_success(monkeypatch):
    """get_cell_line returns the full line record."""
    body = {
        "metadata": {"cell_line_id": 765, "target_name": "STX7"},
        "best_pulldown": {"id": 1986},
    }
    _route({"/lines/765": _FakeResponse(body)}, monkeypatch)
    result = _tool().run({"operation": "get_cell_line", "cell_line_id": 765})
    assert result["status"] == "success"
    assert result["data"]["metadata"]["target_name"] == "STX7"


def test_get_cell_line_unknown_id_translated(monkeypatch):
    """An unknown line id (HTTP 500) becomes an actionable not-found error."""
    # OpenCell returns HTTP 500 for an unknown line id; translate to not-found.
    _route({"/lines/99999": _FakeResponse(status_code=500)}, monkeypatch)
    result = _tool().run({"operation": "get_cell_line", "cell_line_id": 99999})
    assert result["status"] == "error"
    assert "99999" in result["error"]


def test_get_interactors_resolves_pulldown_and_omits_nonsignificant(monkeypatch):
    """cell_line_id resolves to best pulldown; non-significant hits are counted, not listed."""
    line = {"best_pulldown": {"id": 1986}}
    hits = {
        "metadata": {"id": 1986},
        "significant_hits": [{"uniprot_gene_names": ["STX10"], "enrichment": 2.8}],
        "nonsignificant_hits": [{"x": 1}, {"x": 2}, {"x": 3}],
    }
    _route(
        {
            "/lines/765": _FakeResponse(line),
            "/pulldowns/1986/hits": _FakeResponse(hits),
        },
        monkeypatch,
    )
    result = _tool().run({"operation": "get_interactors", "cell_line_id": 765})
    assert result["status"] == "success"
    d = result["data"]
    assert d["pulldown_id"] == 1986
    assert d["resolved_from_cell_line_id"] == 765
    assert d["significant_hit_count"] == 1
    assert d["nonsignificant_hit_count"] == 3
    assert "nonsignificant_hits" not in d
    assert "3 non-significant hits omitted" in d["nonsignificant_hits_note"]


def test_get_interactors_include_nonsignificant(monkeypatch):
    """include_nonsignificant=true returns the full non-significant list."""
    hits = {
        "metadata": {"id": 1986},
        "significant_hits": [],
        "nonsignificant_hits": [{"x": 1}, {"x": 2}],
    }
    _route({"/pulldowns/1986/hits": _FakeResponse(hits)}, monkeypatch)
    result = _tool().run(
        {
            "operation": "get_interactors",
            "pulldown_id": 1986,
            "include_nonsignificant": True,
        }
    )
    assert result["status"] == "success"
    assert result["data"]["nonsignificant_hits"] == [{"x": 1}, {"x": 2}]


def test_get_interactors_requires_an_id():
    """get_interactors needs a pulldown_id or cell_line_id."""
    result = _tool().run({"operation": "get_interactors"})
    assert result["status"] == "error"
    assert "pulldown_id" in result["error"] or "cell_line_id" in result["error"]


def test_get_interactors_unknown_pulldown(monkeypatch):
    """An unknown pulldown id (HTTP 404) becomes an error."""
    _route({"/pulldowns/999999/hits": _FakeResponse(status_code=404)}, monkeypatch)
    result = _tool().run({"operation": "get_interactors", "pulldown_id": 999999})
    assert result["status"] == "error"
    assert "999999" in result["error"]


def test_unknown_operation():
    """An unrecognized operation errors."""
    result = _tool().run({"operation": "bogus"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]


def test_missing_operation():
    """A missing operation errors."""
    result = _tool().run({})
    assert result["status"] == "error"
    assert "operation" in result["error"]
