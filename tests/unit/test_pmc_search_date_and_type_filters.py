"""PMC search: the date range it builds, the type filter it cannot honour, and
the substitution NCBI reports.

Measured live against NCBI eutils (db=pmc) on 2026-12-29:

* ``malaria vaccine AND (:2008/12/31[PDAT])`` -- the term this tool used to
  build when only ``date_to`` was given -- is not parsed at all: esearch echoed
  the term back as its own ``querytranslation`` and answered ``count 0``.
  ``malaria vaccine AND (1000/01/01[PDAT]:2008/12/31[PDAT])`` answered 12,910.
  Through the tool, ``date_to`` alone returned ``[]``: an empty success.
* ``einfo`` lists 45 searchable fields for db=pmc and ``PT`` is not one of
  them. esearch rewrote ``review[PT]`` to ``"review"[All Fields]``
  (55,455 of the 74,156 "malaria vaccine" records) and ``research-article[PT]``
  -- the value this parameter's own description suggested -- to a literal
  string match (10,713), with ``errorlist.fieldsnotfound`` empty, so nothing in
  the answer said the restriction had been dropped.
* query ``zzqqxx nonexistent topic 7781`` returned 8 articles about intimate
  partner violence, with ``errorlist.phrasesnotfound: ["zzqqxx"]``, reported as
  matches for the submitted query.
"""

import pytest

from tooluniverse.pmc_tool import PMCTool


class _Response:
    def __init__(self, *, payload=None, text=""):
        self._payload = payload
        self.text = text
        self.status_code = 200

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


_SUMMARY = """<eSummaryResult>
  <DocSum><Id>12</Id><Item Name="Title" Type="String">Paper 12</Item></DocSum>
</eSummaryResult>"""


def _run(monkeypatch, esearch_result=None, **search_kwargs):
    """Run PMCTool._search against a fake transport; return (rows, esearch params)."""
    seen = {}

    def fake_request(session, method, url, **kwargs):
        if url.endswith("/esearch.fcgi"):
            seen.update(kwargs.get("params", {}))
            return _Response(
                payload={
                    "esearchresult": esearch_result or {"count": "5", "idlist": ["12"]}
                }
            )
        return _Response(text=_SUMMARY)

    monkeypatch.setattr("tooluniverse.pmc_tool.request_with_retry", fake_request)
    monkeypatch.setattr("tooluniverse.pmc_tool.wait_for_ncbi", lambda *a, **k: None)
    rows = PMCTool({"name": "PMC_search_papers"})._search(**search_kwargs)
    return rows, seen


def test_date_to_alone_still_sends_a_bounded_range(monkeypatch):
    rows, params = _run(
        monkeypatch, query="malaria vaccine", limit=3, date_to="2008/12/31"
    )
    # The one-sided form "(:2008/12/31[PDAT])" is what NCBI cannot parse.
    assert "(:2008/12/31[PDAT])" not in params["term"]
    assert "(1000/01/01[PDAT]:2008/12/31[PDAT])" in params["term"]
    assert [row["pmc_id"] for row in rows] == ["PMC12"]


def test_date_from_alone_keeps_its_open_upper_bound(monkeypatch):
    _, params = _run(monkeypatch, query="malaria vaccine", date_from="2020/01/01")
    assert "(2020/01/01[PDAT]:3000/12/31[PDAT])" in params["term"]


@pytest.mark.parametrize("article_type", ["review", "research-article", "case-report"])
def test_article_type_is_refused_rather_than_matched_as_free_text(
    monkeypatch, article_type
):
    rows, params = _run(
        monkeypatch, query="malaria vaccine", limit=3, article_type=article_type
    )
    # Nothing was sent: PMC has no publication-type field to send it to.
    assert params == {}
    assert len(rows) == 1
    assert rows[0]["title"] == "Error"
    assert rows[0]["parameter"] == "article_type"
    assert "PubMed_search_articles" in rows[0]["error"]
    assert "[PT]" not in params.get("term", "")


def test_dropped_search_terms_are_disclosed_in_the_page_envelope(monkeypatch):
    rows, _ = _run(
        monkeypatch,
        esearch_result={
            "count": "8",
            "idlist": ["12"],
            "querytranslation": '"nonexistent"[All Fields] AND "7781"[All Fields]',
            "errorlist": {"phrasesnotfound": ["zzqqxx"], "fieldsnotfound": []},
        },
        query="zzqqxx nonexistent topic 7781",
        limit=3,
    )
    disclosure = rows[0]["search_pagination"]["query_disclosure"]
    assert disclosure["terms_not_found"] == ["zzqqxx"]
    assert disclosure["query_not_executed_as_submitted"] is True
    assert "zzqqxx" in disclosure["warning"]
    assert disclosure["executed_query"].startswith('"nonexistent"')


def test_a_query_run_as_submitted_carries_no_disclosure(monkeypatch):
    rows, _ = _run(monkeypatch, query="malaria vaccine", limit=3)
    assert "query_disclosure" not in rows[0]["search_pagination"]
