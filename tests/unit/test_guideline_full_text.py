"""The full text of ADA and AHA/ACC guidelines: numbers, tables, failures."""

import json
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import clinical_society_tools as society
from tooluniverse import jats_text

pytestmark = pytest.mark.unit

PMID = "38033089"
REF = '<xref ref-type="bibr" rid="R{0}">{0}</xref>'.format


def _article(body, front=""):
    return ET.fromstring(
        f"<article><front>{front}</front><body>{body}</body></article>"
    )


def _text(body):
    return jats_text.render(jats_text.article_passages(_article(body)))


@pytest.mark.parametrize(
    "source, text",
    [
        (f"a score of 0 to 1<sup>{REF(22)}</sup> or", "a score of 0 to 1 [22] or"),
        (f"0 to 1.<sup>{REF(4)},{REF(5)}</sup>9 of", "0 to 1. [4,5] 9 of"),
        (f"rate 3{REF(7)} in", "rate 3 [7] in"),
        (f"studies,{REF(20)},{REF(23)} they", "studies, [20], [23] they"),
        (f"as reported ({REF(20)},{REF(23)}–{REF(25)}).", "as reported (20,23–25)."),
        (f"shown [{REF(1)}{REF(2)}].", "shown [1 2]."),
        ("P=4.3×10<sup>−8</sup>)", "P=4.3×10^−8)"),
        ("200 × 10<sup>9</sup>/L", "200 × 10^9/L"),
        (f"1.73 m<sup>2,{REF(3)}</sup> is", "1.73 m^2 [3] is"),
        ("CHA<sub>2</sub>DS<sub>2</sub> and 10<sub>2</sub>", "CHA2DS2 and 10_2"),
        ("Ca<sup>2+</sup> and Brand<sup>®</sup>", "Ca^2+ and Brand®"),
        ("0<italic>.</italic>5 mg", "0.5 mg"),
        ("5 mg<break/>10 mg", "5 mg 10 mg"),
    ],
)
def test_raised_text_never_joins_the_number_before_it(source, text):
    assert _text(f"<p>{source}</p>") == text


def test_formula_keeps_its_exponent():
    math = (
        "<p>k = <inline-formula><alternatives><tex-math>10^{-3}</tex-math>"
        '<m:math xmlns:m="http://www.w3.org/1998/Math/MathML"><m:msup><m:mn>10</m:mn>'
        "<m:mn>-3</m:mn></m:msup></m:math></alternatives></inline-formula></p>"
    )
    assert _text(math) == "k = 10^-3"


TABLE = """
<table-wrap><label>Table 3</label><caption><p>Doses by renal function</p></caption>
<table><thead>
<tr><th rowspan="2">Drug</th><th colspan="2">CrCl (mL/min)</th></tr>
<tr><th>&gt;50</th><th>&#8804;50</th></tr></thead><tbody>
<tr><td colspan="3">Adults</td></tr>
<tr><td rowspan="2">Apixaban<sup><xref ref-type="table-fn" rid="T3F1">*</xref></sup></td>
<td colspan="2">5 mg</td></tr>
<tr><td>5 mg</td><td>2.5 mg</td></tr>
<tr><td>Levofloxacin <xref ref-type="table-fn" rid="T3F2">||</xref></td><td>750 mg</td><td/></tr>
</tbody></table>
<table-wrap-foot><p>CrCl = creatinine clearance.</p>
<fn id="T3F1"><label>*</label><p>2.5 mg if two of three criteria are met.</p></fn>
<fn id="T3F2"><p><sup>||</sup>Every 48 h below 20.</p></fn>
</table-wrap-foot></table-wrap>
"""


def test_table_carries_merged_cells_and_keeps_name_and_footnotes():
    assert _text(TABLE).splitlines() == [
        "Table 3. Doses by renal function",
        "Drug | CrCl (mL/min) | CrCl (mL/min)",
        "Drug | >50 | ≤50",
        "Adults",
        "Apixaban [note *] | 5 mg | 5 mg",
        "Apixaban [note *] | 5 mg | 2.5 mg",
        "Levofloxacin [note ‖] | 750 mg | ",
        "CrCl = creatinine clearance.",
        "[note *] 2.5 mg if two of three criteria are met.",
        "[note ‖] Every 48 h below 20.",
    ]


def test_a_row_found_by_a_query_comes_with_all_it_needs():
    passages = jats_text.article_passages(
        _article(f"<p>Apart from this, nothing.</p>{TABLE}<p>The end.</p>")
    )
    assert jats_text.select(passages, "levofloxacin dose", 6000).splitlines() == [
        "Table 3. Doses by renal function",
        "Drug | CrCl (mL/min) | CrCl (mL/min)",
        "Drug | >50 | ≤50",
        "Adults",
        "Levofloxacin [note ‖] | 750 mg | ",
        "CrCl = creatinine clearance.",
        "[note ‖] Every 48 h below 20.",
    ]
    assert jats_text.select(passages, "zebra", 6000) == ""


def test_labels_nested_lists_and_references():
    body = (
        "<sec><label>2.1</label><title>Dosing</title><p>Give one of"
        "<list><list-item><label>a.</label><p>5 mg</p></list-item></list> daily.</p>"
        "</sec><ref-list><ref><mixed-citation>Somebody 1999</mixed-citation></ref></ref-list>"
    )
    assert _text(body) == "2.1 Dosing\n\nGive one of\n\na. 5 mg\n\ndaily."


# ------------------------------------------------------------- the two tools
@pytest.fixture
def ncbi(monkeypatch):
    """NCBI answering from memory; the test sets the PMC answer."""
    answers = {"pmc": b"", "asked": []}
    summary = {"title": "T", "articleids": [{"idtype": "pmc", "value": "PMC1"}]}

    def get(url, params=None, timeout=None):
        answers["asked"].append(params["db"])
        if url.endswith("esummary.fcgi"):
            pmid = params["id"]
            found = summary if pmid == PMID else {"uid": pmid, "error": "cannot get"}
            data = answers.get("summary") or {"result": {"uids": [pmid], pmid: found}}
            content = json.dumps(data).encode()
            return MagicMock(content=content, json=lambda: json.loads(content))
        if params["db"] == "pubmed":
            return MagicMock(content=b"<PubmedArticleSet/>")
        return MagicMock(content=answers["pmc"])

    monkeypatch.setattr(society, "wait_for_ncbi", lambda key: None)
    monkeypatch.setattr(society.time, "sleep", lambda s: None)
    with patch.object(society.requests, "get", side_effect=get):
        yield answers


@pytest.fixture(params=["AHA", "ADA"])
def call(request):
    cls, operation = {
        "AHA": (society.AHAACCGuidelineTool, "get_guideline"),
        "ADA": (society.ADAStandardsTool, "get_section"),
    }[request.param]
    return cls({"name": "t", "fields": {"operation": operation}}).run


def _pmc(body):
    article = ET.tostring(_article(body), encoding="unicode")
    return f"<pmc-articleset>{article}</pmc-articleset>".encode()


def test_full_text_arrives_with_the_disclosure_of_its_length(ncbi, call):
    ncbi["pmc"] = _pmc("<p>First.</p>" + "<p>word</p>" * 3000 + "<p>Apixaban 5 mg.</p>")
    out = call({"pmid": PMID})
    assert out["full_text_snippet"].startswith("First.")
    assert out["full_text_truncated"] is True
    assert out["full_text_total_chars"] > 18000
    out = call({"pmid": PMID, "query": "apixaban"})
    assert out["full_text_snippet"] == "Apixaban 5 mg."
    assert out["full_text_truncated"] is True
    out = call({"pmid": PMID, "query": "zebra"})
    assert out["full_text_snippet"] is None and "zebra" in out["full_text_error"]


@pytest.mark.parametrize(
    "answer, words",
    [
        (b'{"error":"API rate limit exceeded","count":"4"}', "rate limit"),
        (b"<pmc-articleset><error>Internal error</error></pmc-articleset>", "Internal"),
        (b"<!DOCTYPE html><html><body>Maintenance</body></html>", "not XML"),
        (b"", "not XML"),
    ],
)
def test_an_error_inside_a_200_answer_is_an_error(ncbi, call, answer, words):
    ncbi["pmc"] = answer
    out = call({"pmid": PMID})
    assert out["full_text_snippet"] is None
    assert words in out["full_text_error"]
    assert ncbi["asked"].count("pmc") == 2  # tried once more
    ncbi["summary"] = {"error": "Internal error"}
    out = call({"pmid": PMID})
    assert out["status"] == "error" and "Internal error" in out["error"]


def test_what_the_publisher_does_not_allow_is_said(ncbi, call):
    ncbi["pmc"] = (
        b"<pmc-articleset><article><!--The publisher of this article does not allow "
        b"downloading of the full text in XML form.--><front/></article></pmc-articleset>"
    )
    assert "publisher" in call({"pmid": PMID})["full_text_error"]


def test_a_pmid_that_does_not_exist_is_an_error(ncbi, call):
    out = call({"pmid": "99999999999"})
    assert out["status"] == "error" and "not found" in out["error"]
