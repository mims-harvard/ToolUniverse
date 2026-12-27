"""The full text of ADA and AHA/ACC guidelines: numbers, tables, failures."""

import json
import re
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


@pytest.mark.parametrize(
    "formula, text",
    [
        ("<mfrac><mn>1</mn><mn>2</mn></mfrac>", "k = 1/2"),
        (
            "<msup><mfrac><mi>WT</mi><mn>70</mn></mfrac><mn>0.75</mn></msup>",
            "k = (WT/70)^0.75",
        ),
        (
            "<msup><mfenced><mrow><mi>a</mi><mo>+</mo><mi>b</mi></mrow></mfenced>"
            "<mn>2</mn></msup>",
            "k = (a+b)^2",
        ),
        ("<msqrt><mi>x</mi></msqrt>", "k = √(x)"),
        ("<mn>5</mn><mo>\u2062</mo><mn>3</mn>", "k = 5·3"),
        ("<mn>5</mn><mn>3</mn>", "k = 5 3"),
        ("<msubsup><mi>x</mi><mn>1</mn><mn>2</mn></msubsup>", "k = x_1^2"),
    ],
)
def test_formulas_keep_powers_fractions_and_brackets(formula, text):
    math = f'<math xmlns="http://www.w3.org/1998/Math/MathML">{formula}</math>'
    assert _text(f"<p>k = <inline-formula>{math}</inline-formula></p>") == text


@pytest.mark.parametrize(
    "cell, text",
    [
        ("<p>10</p><p>5</p>", "10; 5"),
        ("10<break/>5", "10; 5"),
        ("5 mg<break/>10 mg", "5 mg; 10 mg"),
        ("once<break/>daily", "once daily"),
        (
            "<list><list-item><p>A</p></list-item><list-item><p>B</p></list-item></list>",
            "A; B",
        ),
        ("Dose<p>(mg)</p>", "Dose (mg)"),
        (
            "<p>(1)</p><p>The best</p><p>•</p><p>Penicillin</p>",
            "(1) The best; • Penicillin",
        ),
        ("<p>2.</p><p>5 mg</p>", "2. 5 mg"),
        ("HBsAg (-), HIV (–)", "HBsAg (-), HIV (–)"),
        ("1<sup>1</sup>/<sub>2</sub> tablets", "1 1/2 tablets"),
        ("50 × 10 <sup>9</sup>/L", "50 × 10^9/L"),
        ("the 2<sup>nd</sup> dose", "the 2nd dose"),
    ],
)
def test_parts_of_a_cell_stay_apart(cell, text):
    table = f"<table><tbody><tr><td>h</td></tr><tr><td>{cell}</td></tr></tbody></table>"
    assert _text(f"<table-wrap>{table}</table-wrap>").splitlines() == ["h", text]


def test_a_cut_is_marked_and_never_falls_inside_a_number_or_range():
    text = "dose of 10 000 mg or < 5 mg/kg or 10 – 20 mg every 12 hours " * 3
    for limit in range(20, 120):
        for end in (True, False):
            shown = jats_text.cut(text, limit, end)
            kept = shown.replace("[…]", "").strip()
            assert kept in text and "[…]" in shown
            left = kept if end else text[: text.index(kept)]
            assert not re.search(r"[\d<–]\s*$", left), (limit, shown)
    assert jats_text.cut("5 mg", 100) == "5 mg"


def test_abstract_appendix_sections_and_text_behind_a_table():
    article = ET.fromstring(
        "<article><front><article-meta><abstract><sec><title>Aim</title><p>Why.</p></sec>"
        "</abstract></article-meta></front><body><sec><title>Results</title><sec><title>"
        "Dose</title><p>See <table-wrap><label>Table 1</label></table-wrap> and 5 mg/kg."
        "</p></sec></sec></body><back><app-group><app><title>Extra</title><p>More.</p>"
        "</app></app-group></back></article>"
    )
    found = [
        (p.path, p.text.split("\n")[0], p.heading)
        for p in jats_text.article_passages(article, everything=True)
    ]
    assert found == [
        (("Abstract", "Aim"), "Aim", True),
        (("Abstract", "Aim"), "Why.", False),
        (("Results",), "Results", True),
        (("Results", "Dose"), "Dose", True),
        (("Results", "Dose"), "See", False),
        (("Results", "Dose"), "Table 1", False),
        (("Results", "Dose"), "and 5 mg/kg.", False),
        (("Extra",), "Extra", True),
        (("Extra",), "More.", False),
    ]
    assert "Why." not in jats_text.render(jats_text.article_passages(article))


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
    text, more = jats_text.select(passages, "levofloxacin", 6000)
    assert (text, more) == (_text(TABLE), 0)  # whole, as there is room
    text, more = jats_text.select(passages, "levofloxacin", len(text) - 1)
    assert text.splitlines() == [
        "Table 3. Doses by renal function",
        "Drug | CrCl (mL/min) | CrCl (mL/min)",
        "Drug | >50 | ≤50",
        "Adults",
        "[…]",
        "Apixaban [note *] | 5 mg | 2.5 mg",
        "Levofloxacin [note ‖] | 750 mg | ",
        "CrCl = creatinine clearance.",
        "[note *] 2.5 mg if two of three criteria are met.",
        "[note ‖] Every 48 h below 20.",
    ]
    assert jats_text.select(passages, "zebra", 6000) == ("", 0)


def _table(*rows):
    cells = "".join(
        "<tr>" + "".join(c if c[:1] == "<" else f"<td>{c}</td>" for c in row) + "</tr>"
        for row in rows
    )
    return (
        "<table-wrap><table><thead><tr><th>Drug</th><th>Dose</th></tr></thead>"
        f"<tbody>{cells}</tbody></table></table-wrap>"
    )


def _select(body, query, room):
    text, more = jats_text.select(
        jats_text.article_passages(_article(body)), query, room
    )
    return text.splitlines(), more


def test_a_regimen_is_not_torn_apart():
    """Pneumonia guideline 2019, Table 3: the macrolide is half of a combination."""
    rows = [["filler", "x"]] * 9 + [
        ["<td rowspan='4'>With comorbidities</td>", "Combination therapy with"],
        ["amoxicillin/clavulanate or cephalosporin"],
        ["AND"],
        ["macrolide or doxycycline"],
        ["Without", "amoxicillin"],
        ["filler", "y"],
    ]
    lines, _ = _select(_table(*rows), "doxycycline", 260)
    assert lines == [
        "Drug | Dose",
        "[…]",
        "With comorbidities | Combination therapy with",
        "With comorbidities | amoxicillin/clavulanate or cephalosporin",
        "With comorbidities | AND",
        "With comorbidities | macrolide or doxycycline",
        "Without | amoxicillin",
        "[…]",
    ]


def test_group_rows_and_headings_inside_the_body_come_along():
    filler = [["filler", "x"]] * 9
    rows = [
        *filler,
        ["Children", ""],
        ["Below 40 kg", ""],
        ["<th>Drug</th>", "<th>mg per kg</th>"],
        *filler,
        ["Amoxicillin", "90"],
        *filler,
    ]
    lines, more = _select(_table(*rows), "amoxicillin", 120)
    assert lines == [
        "Drug | Dose",
        "[…]",
        "Children | ",
        "Below 40 kg | ",
        "Drug | mg per kg",
        "[…]",
        "filler | x",
        "Amoxicillin | 90",
        "filler | x",
        "[…]",
    ]
    assert more == 0


def test_gaps_introductions_and_further_matches_are_told():
    body = (
        "<p>For adults with kidney disease we advise:</p><list>"
        "<list-item><p>insulin</p></list-item>"
        "<list-item><p>metformin 500 mg</p></list-item></list>"
        "<p>Unrelated.</p><p>Metformin was also studied.</p>"
        f"<p>Metformin again. {'word ' * 40}</p>"
    )
    lines, more = _select(body, "metformin", 130)
    assert [line for line in lines if line] == [
        "For adults with kidney disease we advise:",
        "[…]",
        "metformin 500 mg",
        "[…]",
        "Metformin was also studied.",
    ]
    assert more == 1


def test_a_query_finds_the_simple_forms_of_its_words():
    for query, text in (
        ("dose", "Dosing is by weight."),
        ("dosing", "The doses differ."),
        ("statins", "One statin is enough."),
        ("treated", "Treat early."),
        ("apixa", "Apixaban is given."),
    ):
        assert _select(f"<p>{text}</p>", query, 999)[0] == [text]
    assert _select("<p>A rat was studied.</p>", "rate", 999)[0] == []


@pytest.mark.parametrize("cell", [True, False])
def test_a_table_printed_as_a_picture_is_named_with_its_footnotes(cell):
    picture = "<graphic href='x.jpg'/>"
    if cell:  # 2018 cholesterol guideline: the picture is the table's only cell
        picture = f"<table><tbody><tr><td>{picture}</td></tr></tbody></table>"
    front = (
        '<article-meta><article-id pub-id-type="pmcid">PMC7</article-id></article-meta>'
    )
    foot = "<table-wrap-foot><p>*ASCVD includes stroke.</p></table-wrap-foot>"

    def text(name):
        wrap = f'<table-wrap id="T1">{name}{picture}{foot}</table-wrap>'
        body = f"<sec><title>Secondary prevention</title>{wrap}</sec>"
        return jats_text.render(jats_text.article_passages(_article(body, front)))

    says = (
        "[This table is a picture, its content is not in this text: "
        "https://www.ncbi.nlm.nih.gov/pmc/articles/PMC7/#T1]\n*ASCVD includes stroke."
    )
    assert text("<label>Table 1</label><caption><p>Doses</p></caption>") == (
        f"Secondary prevention\n\nTable 1. Doses\n{says}"
    )
    assert text("") == (
        "Secondary prevention\n\nA table without a name in the section "
        f'"Secondary prevention"\n{says}'
    )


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
    assert out["full_text_more_matches"] == 0
    out = call({"pmid": PMID, "query": "what is the"})
    assert "only common words" in out["full_text_error"]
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
    assert ncbi["asked"].count("pmc") == 3  # tried twice more
    ncbi["summary"] = {"error": "Internal error"}
    out = call({"pmid": PMID})
    assert out["status"] == "error" and "Internal error" in out["error"]


def test_what_the_publisher_does_not_allow_is_said(ncbi, call):
    ncbi["pmc"] = (
        b"<pmc-articleset><article><!--The publisher of this article does not allow "
        b"downloading of the full text in XML form.--><front/></article></pmc-articleset>"
    )
    out = call({"pmid": PMID})
    assert "publisher" in out["full_text_error"]
    assert out.get("is_open_access") is not True


def test_an_article_of_another_society_gets_a_remark(ncbi, call):
    ncbi["pmc"] = _pmc("<p>First.</p>")
    assert "probably not one of its guidelines" in call({"pmid": PMID})["note"]
    record = {"title": "A Report of the AHA and the ADA", "articleids": []}
    ncbi["summary"] = {"result": {PMID: record}}
    assert "note" not in call({"pmid": PMID})


def test_a_pmid_that_does_not_exist_is_an_error(ncbi, call):
    out = call({"pmid": "99999999999"})
    assert out["status"] == "error" and "not found" in out["error"]
