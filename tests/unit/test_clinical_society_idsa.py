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


def _record(title, *types, society=None, people=8, source="Clin Infect Dis"):
    authors = [{"name": f"Smith {i}", "authtype": "Author"} for i in range(people)]
    if society:
        authors.append({"name": society, "authtype": "CollectiveName"})
    return {
        **SUMMARY,
        "title": title,
        "pubtype": list(types),
        "authors": authors,
        "source": source,
    }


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
        _record(
            "Society of Critical Care Medicine and the Infectious Diseases Society of "
            "America Guidelines for Evaluating New Fever in Adult Patients in the ICU.",
            source="Crit Care Med",
        ),
        _record(
            "Hepatitis C Guidance 2019 Update: AASLD-IDSA Recommendations for Testing.",
            "Practice Guideline",
            society="AASLD-IDSA Hepatitis C Guidance Panel",
            people=2,
            source="Hepatology",
        ),
        _record("Guide to development of practice guidelines.", society=IDSA, people=1),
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


COMMENTARIES = {  # real records: people, journal, title, types
    "33202438": (
        2,
        "Pneumologie",
        "[Nontuberculous Mycobacterial Pulmonary Disease - The New ATS/ERS/ESCMID/IDSA "
        "Guideline].",
    ),
    "38441985": (
        2,
        "Clin Infect Dis",
        "Society of Critical Care Medicine/Infectious Diseases Society of America "
        "(SCCM/IDSA) New Fever Guideline.",
    ),
    "19166441": (
        3,
        "Int J Clin Pract",
        "Guidelines on the diagnosis and treatment of pulmonary non-tuberculous "
        "mycobacteria infection.",
    ),
    "29990306": (
        3,
        "Diagnosis (Berl)",
        "Diagnostic stewardship and the 2017 update of the IDSA-SHEA Clinical Practice "
        "Guidelines for Clostridium difficile Infection.",
        "Practice Guideline",
    ),
    "9838741": (
        1,
        "Int J Hematol",
        "Microbial resistance and the Infectious Diseases Society of America (IDSA) "
        "guidelines.",
        "Practice Guideline",
    ),
    "10084453": (
        1,
        "Chest",
        "Treatment of community-acquired pneumonia--IDSA guidelines. Infectious Diseases "
        "Society of America.",
        "Practice Guideline",
    ),
    "30179525": (
        3,
        "J Oncol Pract",
        "Antimicrobial Prophylaxis for Adult Patients With Cancer-Related "
        "Immunosuppression: ASCO and IDSA Clinical Practice Guideline Update Summary.",
    ),
    "made-up": (
        9,
        "Clin Infect Dis",
        "Reply to the IDSA guideline on candidiasis.",
        "Practice Guideline",
    ),
    "made-up-type": (9, "Chest", "IDSA guideline.", "Practice Guideline", "Comment"),
}


@pytest.mark.parametrize("pmid", COMMENTARIES)
def test_commentaries_and_summaries_are_not_the_guideline(pmid):
    people, source, title, *types = COMMENTARIES[pmid]
    society_named = IDSA if pmid == "19166441" else None
    record = _record(title, *types, society=society_named, people=people, source=source)
    assert not society._is_idsa_guideline(record)


def test_search_reads_titles_and_abstracts_before_disclosures(monkeypatch):
    """PubMed finds "COVID-19" in the disclosures of a urinary tract guideline."""
    found = {"about": ["2", "9"], "anywhere": ["1", "2"]}
    title = "Infectious Diseases Society of America Guidelines on "
    records = {
        "1": _record(title + "Urinary Tract Infections."),
        "2": _record(title + "COVID-19."),
        "9": _record("COVID-19 and adherence to IDSA guidelines."),
    }
    asked = []

    def search(term, **kwargs):
        asked.append(term)
        return found["about" if "[Title/Abstract]" in term else "anywhere"]

    monkeypatch.setattr(society, "_pubmed_search", search)
    monkeypatch.setattr(
        society, "_pubmed_summaries", lambda ids: {i: records[i] for i in ids}
    )
    monkeypatch.setattr(society, "_pubmed_abstracts", lambda ids: {})

    def pmids(**more):
        out = _call(society.IDSAGuidelineTool, "search", **more)
        return [g["pmid"] for g in out["guidelines"]]

    assert pmids(query="treatment of COVID-19") == ["2", "1"]
    assert "treatment[Title/Abstract] AND COVID-19[Title/Abstract]" in asked[0]
    asked.clear()
    assert pmids(query="COVID-19", limit=1) == ["2"] and len(asked) == 1
    asked.clear()
    assert pmids(query="COVID-19 OR influenza") == ["1", "2"] and len(asked) == 1


@pytest.mark.parametrize("status, tries", [(429, 3), (503, 3), (404, 1)])
def test_a_refused_request_is_repeated(monkeypatch, status, tries):
    waits, answers = [], []

    def get(url, **kwargs):
        response = requests.Response()
        response.status_code = status if len(answers) < tries - 1 or tries == 1 else 200
        response._content = b'{"esearchresult": {"idlist": ["7"]}}'
        answers.append(response)
        return response

    monkeypatch.setattr(society, "wait_for_ncbi", lambda key: None)
    monkeypatch.setattr(society.time, "sleep", waits.append)
    monkeypatch.setattr(society.requests, "get", get)
    if tries == 1:
        with pytest.raises(requests.HTTPError):
            society._pubmed_search("x")
    else:
        assert society._pubmed_search("x") == ["7"]
    assert len(answers) == tries and len(waits) == tries - 1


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


COVID_URL = (
    "https://www.idsociety.org/practice-guideline/"
    "covid-19-guideline-treatment-and-management/"
)


@pytest.mark.parametrize(
    "url, title, date, topic",
    [
        (COVID_URL, "Patients with COVID-19", "September 23, 2026", "covid 19"),
        (PAGE_URL, None, None, "'amr guidance'"),
    ],
)
def test_the_societys_pages_are_linked_and_never_read(url, title, date, topic):
    """Its site forbids copying and text mining."""
    with patch.object(society.requests, "get") as get:
        out = _call(society.IDSAGuidelineTool, "get_guideline", url=url, query="dose")
    get.assert_not_called()
    assert out["url"] == url and out["full_text_snippet"] is None
    assert "does not allow" in out["full_text_error"]
    assert (title or "") in (out["title"] or "") and bool(title) == bool(out["title"])
    assert out["publication_date"] == date
    assert topic in out["note"] and "IDSA_search_guidelines" in out["note"]


def test_no_other_address_is_accepted():
    out = _call(
        society.IDSAGuidelineTool,
        "get_guideline",
        url="https://evil.example.com/practice-guideline/x/",
    )
    assert out["status"] == "error"


def test_search_lists_what_stands_only_on_the_societys_site(ncbi):
    out = _call(society.IDSAGuidelineTool, "search", query="COVID-19 remdesivir")
    assert [d["url"] for d in out["on_society_site"]] == [COVID_URL]
    assert not any("idsociety" in url for url, _params in ncbi)
    out = _call(society.IDSAGuidelineTool, "search", query="vancomycin")
    assert "on_society_site" not in out


def test_an_article_outside_pubmed_central_says_why_there_is_no_text(ncbi):
    record = {**RECORDS["32191793"], "articleids": []}
    with patch.dict(RECORDS, {"32191793": record}):
        out = _call(society.IDSAGuidelineTool, "get_guideline", pmid="32191793")
    assert out["full_text_snippet"] is None and out["is_open_access"] is False
    assert "not in PubMed Central" in out["full_text_error"]


def test_an_unreachable_service_is_an_error(monkeypatch):
    monkeypatch.setattr(society.time, "sleep", lambda s: None)
    down = requests.ConnectionError("down")
    with patch.object(society.requests, "get", side_effect=down):
        out = _call(society.IDSAGuidelineTool, "get_guideline", pmid="32191793")
        assert out["status"] == "error"
        out = _call(society.IDSAGuidelineTool, "search", query="candidiasis")
        assert out["status"] == "error"
