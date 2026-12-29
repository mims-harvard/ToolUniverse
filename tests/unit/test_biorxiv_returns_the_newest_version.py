"""bioRxiv/medRxiv preprint lookup: which version it answers with, and the
placeholder it used to hand back as a published DOI.

Measured live against api.biorxiv.org on 2026-12-29:

* ``/details/biorxiv/10.1101/622803/na/json`` returns four collection entries,
  one per posted version, oldest first: v1 2019-04-29 ... v4 2020-12-15. The
  tool read ``collection[0]`` and so reported version 1 dated 2019-04-29, while
  the ``url`` it built (which carries no version) resolves to v4.
* ``published`` is the literal string ``"NA"`` for a preprint with no journal
  article -- 10 of the 30 records in the 2024-06-01..03 batch -- and was passed
  straight through into a field documented as the published DOI.
* A DOI the server does not hold answers HTTP 200 with
  ``{"messages":[{"status":"no posts found"}],"collection":[]}``, and so does a
  real preprint asked of the other server (verified with
  10.1101/2020.03.30.015008 against medrxiv).
"""

from tooluniverse.biorxiv_tool import BioRxivTool

_CONFIG = {
    "name": "BioRxiv_get_preprint",
    "parameter": {"properties": {"server": {"default": "biorxiv"}}},
}


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.reason = "OK"

    def json(self):
        return self._payload


def _entry(version, date, published="NA"):
    return {
        "doi": "10.1101/622803",
        "title": "A preprint",
        "authors": "Doe, J.; Roe, R.",
        "date": date,
        "version": version,
        "published": published,
        "category": "genomics",
        "type": "new results",
        "license": "cc_by",
        "jatsxml": "https://example.org/x.xml",
    }


def _run(monkeypatch, payload, arguments=None):
    monkeypatch.setattr(
        "tooluniverse.biorxiv_tool.request_with_retry",
        lambda *a, **k: _Response(payload),
    )
    return BioRxivTool(_CONFIG).run(arguments or {"doi": "10.1101/622803"})


def test_the_newest_posted_version_is_the_one_answered(monkeypatch):
    out = _run(
        monkeypatch,
        {
            "collection": [
                _entry("1", "2019-04-29", "10.1073/pnas.2016239118"),
                _entry("2", "2019-05-29", "10.1073/pnas.2016239118"),
                _entry("3", "2020-08-31", "10.1073/pnas.2016239118"),
                _entry("4", "2020-12-15", "10.1073/pnas.2016239118"),
            ]
        },
    )
    data = out["data"]
    assert out["status"] == "success"
    assert data["version"] == "4"
    assert data["date"] == "2020-12-15"
    assert data["version_count"] == 4
    assert data["first_posted"] == "2019-04-29"
    assert [v["version"] for v in data["all_versions"]] == ["1", "2", "3", "4"]


def test_the_api_placeholder_is_not_handed_back_as_a_published_doi(monkeypatch):
    out = _run(monkeypatch, {"collection": [_entry("1", "2023-12-01", "NA")]})
    assert out["data"]["published"] is None


def test_a_real_published_doi_is_kept(monkeypatch):
    out = _run(
        monkeypatch,
        {"collection": [_entry("1", "2023-12-01", "10.1038/s41586-020-2012-7")]},
    )
    assert out["data"]["published"] == "10.1038/s41586-020-2012-7"


def test_an_unknown_doi_names_both_causes_rather_than_an_outage(monkeypatch):
    out = _run(
        monkeypatch, {"messages": [{"status": "no posts found"}], "collection": []}
    )
    assert out["status"] == "error"
    assert "10.1101/622803" in out["error"]
    assert "medrxiv" in out["error"]
    assert "No data returned" not in out["error"]
