"""IDSA guidelines, and full-text passages chosen by the caller's words."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse import clinical_society_tools as society

pytestmark = pytest.mark.unit

PAGE_URL = "https://www.idsociety.org/practice-guideline/amr-guidance/"
SUMMARY = {
    "title": "Therapeutic monitoring of vancomycin",
    "source": "Am J Health Syst Pharm",
    "pubdate": "2020 May 19",
    "articleids": [{"idtype": "pmc", "value": "PMC1"}],
}
PASSAGES = [
    "Introduction to an infection that is common.",
    "Dosing by AUC is advised for this infection.",
    "Renal impairment calls for a lower dose; AUC 400 to 600.",
]


def _article(inner):
    return f"<pmc-articleset><article>{inner}</article></pmc-articleset>".encode()


def _json(payload):
    return MagicMock(status_code=200, json=MagicMock(return_value=payload))


@pytest.fixture
def ncbi(monkeypatch):
    """NCBI and PMC, answering from memory; records what was asked."""
    asked = []
    known = {"32191793": SUMMARY}

    def get(url, params=None, **kwargs):
        asked.append((url, params))
        if url.endswith("esearch.fcgi"):
            pmid = params["term"].split("[PMID]")[0]
            return _json({"esearchresult": {"idlist": [pmid] if pmid in known else []}})
        if url.endswith("esummary.fcgi"):
            return _json(
                {
                    "result": {
                        i: known.get(
                            i, {"uid": i, "error": "cannot get document summary"}
                        )
                        for i in params["id"].split(",")
                    }
                }
            )
        assert url.endswith("efetch.fcgi")
        if params["db"] == "pubmed":
            return MagicMock(status_code=200, content=b"<PubmedArticleSet/>")
        body = "".join(f"<p>{p}</p>" for p in PASSAGES)
        return MagicMock(status_code=200, content=_article(f"<body>{body}</body>"))

    monkeypatch.setattr(society, "wait_for_ncbi", lambda key: None)
    with patch.object(society.requests, "get", side_effect=get):
        yield asked


def _call(cls, operation, **arguments):
    return cls({"name": "t", "fields": {"operation": operation}}).run(arguments)


def test_query_picks_whole_passages_in_document_order():
    text = society._select_passages(PASSAGES, "renal dose of the AUC", 6000)
    assert text == "\n\n".join(PASSAGES[1:])
    assert society._select_passages(PASSAGES, "renal AUC", 60) == PASSAGES[2]
    assert society._select_passages(PASSAGES, "zebra", 6000) == ""


@pytest.mark.parametrize(
    "cls, operation",
    [
        (society.IDSAGuidelineTool, "get_guideline"),
        (society.AHAACCGuidelineTool, "get_guideline"),
        (society.ADAStandardsTool, "get_section"),
    ],
)
def test_full_text_by_query_keeps_the_disclosure(ncbi, cls, operation):
    out = _call(cls, operation, pmid="32191793", query="renal")
    assert out["full_text_snippet"] == PASSAGES[2]
    assert out["full_text_truncated"] is True
    assert out["full_text_total_chars"] == len("\n\n".join(PASSAGES))
    out = _call(cls, operation, pmid="32191793", query="zebra")
    assert out["full_text_snippet"] is None
    assert "zebra" in out["full_text_error"]
    out = _call(cls, operation, pmid="32191793")
    assert out["full_text_truncated"] is False


@pytest.mark.parametrize(
    "cls, operation",
    [
        (society.IDSAGuidelineTool, "get_guideline"),
        (society.AHAACCGuidelineTool, "get_guideline"),
        (society.ADAStandardsTool, "get_section"),
    ],
)
def test_a_pmid_that_does_not_exist_is_an_error(ncbi, cls, operation):
    assert _call(cls, operation, pmid="99999999999")["status"] == "error"


def test_an_article_of_somebody_else_is_not_labelled_idsa(ncbi):
    out = _call(society.IDSAGuidelineTool, "get_guideline", pmid="37952199")
    assert "not an IDSA guideline" in out["error"]


def test_search_asks_for_guidelines_only_and_says_when_nothing_matches(ncbi):
    out = _call(society.IDSAGuidelineTool, "search", query="zebra", year_from=2018)
    term = ncbi[0][1]["term"]
    assert '"letter"[Publication Type]' in term and '"2018"[Date' in term
    assert out["guidelines"] == [] and "Search again" in out["note"]


def test_full_text_keeps_table_rows_and_superscripts_and_leaves_references_out(
    monkeypatch,
):
    monkeypatch.setattr(society, "wait_for_ncbi", lambda key: None)
    inner = (
        "<body><sec><title>Dose</title><p>Below 0.5 x 10<sup>9</sup>/L stop.</p>"
        "<table-wrap><table><tr><td>30-50</td><td>500 mg</td></tr></table></table-wrap>"
        "</sec><ref-list><p>Somebody 1999</p></ref-list></body>"
    )
    answer = MagicMock(status_code=200, content=_article(inner))
    with patch.object(society.requests, "get", return_value=answer):
        text, _, error = society._pmc_full_text("PMC1", 6000)
    assert text == "Dose\n\nBelow 0.5 x 10^9/L stop.\n\n30-50 | 500 mg"
    assert error is None
    answer.content = _article("<!--The publisher does not allow downloading-->")
    with patch.object(society.requests, "get", return_value=answer):
        assert "publisher" in society._pmc_full_text("PMC1", 6000)[2]


def _page(body, url=PAGE_URL):
    html = f"<html><title>IDSA Guidance</title><article>{body}</article></html>"
    return MagicMock(status_code=200, url=url, text=html)


def test_page_states_date_missing_tables_and_keeps_superscripts():
    body = (
        "<header>Published July 30, 2026</header><p>Doses for every resistant organism are in Table 1 of the guidance.</p>"
        "<p>Cefiderocol is an option when neutrophils are below 0.5 x 10<sup>9</sup>/L.</p>"
    )
    with patch.object(society.requests, "get", return_value=_page(body)):
        out = _call(
            society.IDSAGuidelineTool,
            "get_guideline",
            url=PAGE_URL,
            query="cefiderocol",
        )
    assert out["publication_date"] == "July 30, 2026"
    assert "10^9" in out["full_text_snippet"]
    assert out["full_text_total_chars"] > out["full_text_chars"]
    assert "tables" in out["note"]


def test_foreign_redirected_and_unreachable_pages_are_errors():
    def get(url):
        return _call(society.IDSAGuidelineTool, "get_guideline", url=url)

    assert get("https://evil.example.com/practice-guideline/x/")["status"] == "error"
    away = _page("<p>Welcome</p>", url="https://www.idsociety.org/home/")
    with patch.object(society.requests, "get", return_value=away):
        assert get(PAGE_URL)["status"] == "error"
    with patch.object(
        society.requests, "get", side_effect=requests.ConnectionError("down")
    ):
        assert get(PAGE_URL)["status"] == "error"
