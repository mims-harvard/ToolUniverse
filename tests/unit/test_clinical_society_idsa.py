"""IDSA guidelines, and full-text passages chosen by the caller's words."""

import json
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


def _record(title, *types, society=None):
    authors = [{"name": "Smith J", "authtype": "Author"}]
    if society:
        authors.append({"name": society, "authtype": "CollectiveName"})
    return {**SUMMARY, "title": title, "pubtype": list(types), "authors": authors}


IDSA = "Infectious Diseases Society of America"
VANCOMYCIN = (
    "Therapeutic monitoring of vancomycin for serious methicillin-resistant "
    "Staphylococcus aureus infections: A revised consensus guideline and review by "
    "the American Society of Health-System Pharmacists, the Infectious Diseases "
    "Society of America, the Pediatric Infectious Diseases Society, and the Society "
    "of Infectious Diseases Pharmacists."
)
# Real records, as PubMed describes them.
RECORDS = {
    "32191793": _record(VANCOMYCIN, "Journal Article"),
    "36340210": _record(
        "A Canadian perspective on the revised 2020 ASHP-IDSA-PIDS-SIDP guidelines for "
        "vancomycin AUC-based therapeutic drug monitoring for serious MRSA infections.",
        "Journal Article",
    ),
}


@pytest.fixture
def ncbi(monkeypatch):
    """NCBI and PMC, answering from memory; records what was asked."""
    asked = []

    def _json(payload):
        content = json.dumps(payload).encode()
        return MagicMock(content=content, json=lambda: payload)

    def get(url, params=None, **kwargs):
        asked.append((url, params))
        if url.endswith("esearch.fcgi"):
            found = [] if "zebra" in params["term"] else ["36340210", "32191793"]
            return _json({"esearchresult": {"idlist": found}})
        if url.endswith("esummary.fcgi"):
            missing = {"error": "cannot get document summary"}
            ids = params["id"].split(",")
            return _json({"result": {i: RECORDS.get(i, missing) for i in ids}})
        if params["db"] == "pubmed":
            return MagicMock(content=b"<PubmedArticleSet/>")
        body = "".join(f"<p>{p}</p>" for p in PASSAGES)
        article = f"<article><front/><body>{body}</body></article>"
        return MagicMock(content=f"<pmc-articleset>{article}</pmc-articleset>".encode())

    monkeypatch.setattr(society, "wait_for_ncbi", lambda key: None)
    with patch.object(society.requests, "get", side_effect=get):
        yield asked


def _call(cls, operation, **arguments):
    return cls({"name": "t", "fields": {"operation": operation}}).run(arguments)


@pytest.mark.parametrize(
    "record",
    [
        RECORDS["32191793"],
        _record(
            "Clinical Practice Guidelines by Infectious Diseases Society of America 2025 "
            "Guidelines on Management and Treatment of Complicated Urinary Tract "
            "Infections--Introduction and Methods.",
            "Journal Article",
        ),
        _record(
            "Infectious Diseases Society of America 2024 Guidance on the Treatment of "
            "Antimicrobial-Resistant Gram-Negative Infections."
        ),
        _record(
            "Hepatitis C Guidance 2023 Update: AASLD-IDSA Recommendations for Testing, "
            "Managing, and Treating Hepatitis C Virus Infection."
        ),
        _record(
            "2026 Clinical Practice Guideline Update by the Infectious Diseases Society "
            "of America on Pneumonia: Drainage compared to Surgical Debridement."
        ),
        _record(
            "Guidelines on the treatment of non-tuberculous infection.", society=IDSA
        ),
        _record(
            "Practice guidelines for the treatment of candidiasis. Infectious Diseases "
            "Society of America.",
            "Practice Guideline",
        ),
        _record("Treatment of tuberculosis.", "Guideline", society=IDSA),
    ],
    ids=lambda r: r["title"][:40],
)
def test_the_societys_own_guidelines_are_kept(record):
    assert society._is_idsa_guideline(record)


@pytest.mark.parametrize(
    "record",
    [
        RECORDS["36340210"],
        _record(
            "Anidulafungin compared with fluconazole in severely ill patients with "
            "candidemia and other forms of invasive candidiasis: support for the 2009 "
            "IDSA treatment guidelines for candidiasis.",
            "Randomized Controlled Trial",
        ),
        _record(
            "Lack of adherence to SHEA-IDSA treatment guidelines for Clostridium "
            "difficile infection is associated with increased mortality."
        ),
        _record(
            "Validation of IDSA/ATS Guidelines for ICU Admission in Adults Over 80."
        ),
        _record(
            "Correction to: IWGDF/IDSA Guidelines on the Diagnosis and Treatment of "
            "Diabetes-related Foot Infections.",
            "Published Erratum",
        ),
        _record("IDSA guidelines for catheter infection.", "Comment", "Letter"),
        _record("Results of an Emerging Infections Network survey.", society=IDSA),
        _record("Treatment of tuberculosis.", "Practice Guideline", society="WHO"),
    ],
    ids=lambda r: r["title"][:40],
)
def test_papers_of_others_are_not_labelled_idsa(record):
    assert not society._is_idsa_guideline(record)


def test_search_returns_only_the_guideline_and_says_when_nothing_matches(ncbi):
    out = _call(society.IDSAGuidelineTool, "search", query="vancomycin", year_from=2018)
    assert [g["pmid"] for g in out["guidelines"]] == ["32191793"]
    assert '"2018"[Date' in ncbi[0][1]["term"]
    out = _call(society.IDSAGuidelineTool, "search", query="zebra")
    assert out["guidelines"] == [] and "Search again" in out["note"]


def test_get_reads_the_guideline_and_refuses_other_papers(ncbi):
    def get(pmid, **more):
        return _call(society.IDSAGuidelineTool, "get_guideline", pmid=pmid, **more)

    out = get("32191793", query="renal")
    assert out["full_text_snippet"] == PASSAGES[2]
    assert out["full_text_truncated"] is True
    assert "zebra" in get("32191793", query="zebra")["full_text_error"]
    assert "not an IDSA guideline" in get("36340210")["error"]
    assert "not found" in get("99999999999")["error"]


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


def test_page_loses_no_line_however_short():
    body = (
        "<div><h2>Cats</h2><h6>Dose</h6><ol><li>Azithromycin is advised:<ol>"
        "<li>500 mg on day 1</li><li>then 250 mg</li></ol></li></ol>Four days."
        "<table><tr><th>Drug</th><th>Dose</th></tr>"
        "<tr><td rowspan='2'>A</td><td>1 g</td></tr><tr><td>2 g</td></tr></table></div>"
    )
    with patch.object(society.requests, "get", return_value=_page(body)):
        out = _call(society.IDSAGuidelineTool, "get_guideline", url=PAGE_URL)
    assert out["full_text_snippet"].split("\n\n") == [
        "Cats",
        "Dose",
        "Azithromycin is advised:",
        "500 mg on day 1",
        "then 250 mg",
        "Four days.",
        "Drug | Dose\nA | 1 g\nA | 2 g",
    ]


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
