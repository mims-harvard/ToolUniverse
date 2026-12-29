"""openalex_literature_search threw away OpenAlex's own match count.

The response carries ``meta.count``; the tool returned a bare list of papers
and nothing else, so a caller who asked for 10 papers could not tell a
complete answer from the top of a very long one, nor that this tool returns a
single page and cannot reach past it (it declares no offset, page or cursor).
Measured live on 2026-12-29: "CRISPR base editing" matches 253,996 works in
OpenAlex and the tool answered with 3 rows and no total. Its sibling
openalex_search_works already reported the same number.

Works OpenAlex sends that cannot be parsed are skipped by design; that cut is
now counted too, so `returned` being short of the page is visible.
"""

import pytest

from tooluniverse import openalex_tool
from tooluniverse.openalex_tool import OpenAlexTool

pytestmark = pytest.mark.unit


class _Response:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


def _work(title):
    return {"title": title, "publication_year": 2020}


def _run(monkeypatch, payload, **kwargs):
    monkeypatch.setattr(
        openalex_tool, "request_with_retry", lambda *a, **k: _Response(payload)
    )
    tool = OpenAlexTool({"name": "openalex_literature_search", "fields": {}})
    return tool.run({"search_keywords": "CRISPR base editing", **kwargs})


def test_every_row_carries_openalex_s_own_total(monkeypatch):
    rows = _run(
        monkeypatch,
        {"meta": {"count": 253996}, "results": [_work("a"), _work("b"), _work("c")]},
        max_results=3,
    )
    assert len(rows) == 3
    page = rows[0]["search_pagination"]
    assert page == rows[2]["search_pagination"]
    assert page["total_results"] == 253996
    assert page["returned"] == 3
    assert page["has_more"] is True
    assert page["result_set_complete"] is False
    assert "openalex_search_works" in page["paging_note"]


def test_a_complete_result_set_says_so(monkeypatch):
    rows = _run(
        monkeypatch,
        {"meta": {"count": 2}, "results": [_work("a"), _work("b")]},
        max_results=10,
    )
    page = rows[0]["search_pagination"]
    assert page["total_results"] == 2
    assert page["has_more"] is False
    assert page["result_set_complete"] is True


def test_an_unparsable_work_is_counted_not_just_dropped(monkeypatch):
    rows = _run(
        monkeypatch,
        {"meta": {"count": 9}, "results": [_work("a"), "not-a-work", _work("c")]},
        max_results=3,
    )
    assert len(rows) == 2
    page = rows[0]["search_pagination"]
    assert page["records_skipped"] == 1
    assert page["returned"] == 2
    assert "missing from this page" in page["records_skipped_note"]
