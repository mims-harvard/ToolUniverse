"""PubMed_get_related and PubMed_get_cited_by: the declared default, and the
size of the list the caller did not get.

NCBI's elink ignores ``retmax`` -- measured live on 2026-12-29, a
``pubmed_pubmed_citedin`` request for PMID 25741868 with ``retmax=20`` came
back with all 20,108 links. Both tools declare ``limit`` as "default: 20, max:
100", but no default was applied: with ``limit`` absent, every link was kept
and an esummary fetched for each, which for that PMID is 202 batches of 100 at
NCBI's 3 requests/second (derived from the batch size and the rate limit, not
timed end to end). And whatever the limit, the answer reported only how many
rows it contained, never that 20,108 existed.
"""

import pytest

from tooluniverse.pubmed_tool import PubMedRESTTool

pytestmark = pytest.mark.unit

_CONFIG = {
    "name": "PubMed_get_cited_by",
    "fields": {
        "endpoint": "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
        "dbfrom": "pubmed",
        "db": "pubmed",
        "linkname": "pubmed_pubmed_citedin",
    },
}


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200
        self.url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi"
        self.text = ""

    def json(self):
        return self._payload


def _run(monkeypatch, link_count, arguments):
    """Answer elink with `link_count` links and record the PMIDs summarised."""
    summarised = []
    payload = {
        "linksets": [
            {
                "linksetdbs": [
                    {"links": [{"id": str(100000 + i)} for i in range(link_count)]}
                ]
            }
        ]
    }
    monkeypatch.setattr(
        "tooluniverse.pubmed_tool.request_with_retry",
        lambda *a, **k: _Response(payload),
    )
    tool = PubMedRESTTool(_CONFIG)

    def fake_summaries(pmids):
        summarised.extend(pmids)
        return {"status": "success", "data": [{"pmid": p} for p in pmids]}

    monkeypatch.setattr(tool, "_fetch_summaries", fake_summaries)
    return tool.run(arguments), summarised


def test_no_limit_falls_back_to_the_declared_default_of_twenty(monkeypatch):
    out, summarised = _run(monkeypatch, 20108, {"pmid": "25741868"})
    assert len(out["data"]) == 20
    # The expensive part is the per-link summary fetch.
    assert len(summarised) == 20
    assert out["total_available"] == 20108
    assert out["has_more"] is True
    assert "20108" in out["truncation_note"]


def test_an_explicit_limit_is_honoured_and_the_total_still_reported(monkeypatch):
    out, summarised = _run(monkeypatch, 20108, {"pmid": "25741868", "limit": 5})
    assert len(out["data"]) == 5
    assert len(summarised) == 5
    assert out["total_available"] == 20108
    assert out["returned"] == 5


def test_a_short_list_is_returned_whole_with_no_truncation_note(monkeypatch):
    out, _ = _run(monkeypatch, 14, {"pmid": "20210808"})
    assert len(out["data"]) == 14
    assert out["total_available"] == 14
    assert out["has_more"] is False
    assert "truncation_note" not in out
