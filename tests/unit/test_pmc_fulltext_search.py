"""PMC_search_fulltext: query analysis, table reading and honest failures. No network."""

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from tooluniverse.clinical_query_terms import clinical_terms, parse_clinical_query
from tooluniverse import pmc_fulltext_search_tool as pmc
from tooluniverse.pmc_fulltext_search_tool import (
    PMCFullTextSearchTool,
    _element_text,
    _table_passages,
)

pytestmark = pytest.mark.unit


def _table(rows, caption="Dose"):
    return ET.fromstring(
        "<table-wrap><label>Table 1</label><caption><p>%s</p></caption>"
        "<table>%s</table></table-wrap>" % (caption, rows)
    )


def _text(rows):
    return _table_passages(_table(rows), None)[0][2]


def test_query_is_split_into_topic_and_aspect_words():
    """Without a local name list the medicine is an ordinary topic word."""
    with patch("tooluniverse.clinical_query_terms.drug_lexicon", return_value={}):
        medicines, topic, aspect = parse_clinical_query(
            "vancomycin preterm neonate dosing interval"
        )
    assert (medicines, topic, aspect) == (
        [],
        ["vancomycin", "preterm", "neonate"],
        ["dosing", "interval"],
    )
    assert clinical_terms("newborn kidney dosing") == ["neonat", "renal", "dose"]


def test_a_dose_stays_under_its_own_column_heading():
    """Two heading rows with colspan and rowspan: 500 mg belongs to 30-50, not to <30."""
    text = _text(
        '<thead><tr><th rowspan="2">Drug</th><th colspan="2">CrCl</th></tr>'
        "<tr><th>30-50</th><th>&lt;30</th></tr></thead>"
        "<tbody><tr><td>levofloxacin</td><td>500 mg</td><td>250 mg</td></tr></tbody>"
    )
    assert text == (
        "Table 1. Dose | Drug: levofloxacin; CrCl (30-50): 500 mg; CrCl (<30): 250 mg"
    )


def test_a_cell_spanning_rows_is_repeated_and_nothing_shifts():
    text = _text(
        "<thead><tr><th>CrCl</th><th>Age</th><th>Dose</th></tr></thead><tbody>"
        '<tr><td rowspan="2">&lt;30</td><td>adult</td><td>250 mg</td></tr>'
        "<tr><td>child</td><td>5 mg/kg</td></tr></tbody>"
    )
    assert text.split(" | ")[1].split(" || ") == [
        "CrCl: <30; Age: adult; Dose: 250 mg",
        "CrCl: <30; Age: child; Dose: 5 mg/kg",
    ]


def test_a_row_across_the_table_names_the_group_of_the_rows_below():
    text = _text(
        "<thead><tr><th>Drug</th><th>Dose</th></tr></thead><tbody>"
        '<tr><td colspan="2">Children</td></tr><tr><td>A</td><td>5 mg/kg</td></tr>'
        '<tr><td colspan="2">Adults</td></tr><tr><td>A</td><td>500 mg</td></tr>'
        '<tr><td colspan="2">Values are means</td></tr></tbody>'
    )
    assert text.split(" | ")[1].split(" || ") == [
        "[Children] Drug: A; Dose: 5 mg/kg",
        "[Adults] Drug: A; Dose: 500 mg",
        "Values are means",
    ]


def test_superscripts_do_not_join_the_number_before_them():
    """10<sup>9</sup>/L is not 109/L and 400<sup>2</sup> mg is not 4002 mg."""
    p = ET.fromstring(
        "<p>50 × 10 <sup>9</sup>/L, 400<sup>2</sup> mg, 75 mg/m<sup>2</sup>, the "
        '2<sup>nd</sup> dose of X<sup>®</sup><sup><xref ref-type="bibr">12</xref></sup>.</p>'
    )
    assert _element_text(p) == "50 × 10^9/L, 400^2 mg, 75 mg/m^2, the 2nd dose of X®."


HEAD = "<thead><tr><th>Age</th><th>PNA (days)</th><th>Dose</th></tr></thead>"


def _rows(*rows):
    return "".join(
        "<tr>%s</tr>" % "".join("<td>%s</td>" % c for c in row) for row in rows
    )


@pytest.mark.parametrize(
    "rows",
    [
        # a second row of headings inside the body (vancomycin, creatinine)
        HEAD
        + _rows(
            ("&lt;29", "0-14", "10 mg/kg"),
            ("30-36", "0-7", "15 mg/kg"),
            ("GA (weeks)", "SCr (mg/dl)", "Dose (mg/kg)"),
            ("29", "1.1-1.4", "12 mg/kg"),
        ),
        # the heading "before" stands above the rows "after" as well
        '<thead><tr><th colspan="2">Before rifampicin</th></tr></thead>'
        + _rows(("Warfarin", "5 mg"))
        + '<tr><td colspan="2">After rifampicin</td></tr>'
        + _rows(("Warfarin", "10 mg")),
        # no headings, a column without one, a blank first cell, uneven rows
        _rows(("Age", "Dose"), ("&lt;29", "10 mg/kg")),
        "<thead><tr><th>Age</th><th>Dose</th><th/></tr></thead>"
        + _rows(("&lt;29", "10 mg/kg", "12 h")),
        HEAD + _rows(("&lt;29", "0-14", "10 mg/kg"), ("", "&gt;14", "15 mg/kg")),
        HEAD + _rows(("&lt;29", "0-14"), ("30-36", "0-7", "15 mg/kg")),
        # two lines across the table, one below the other
        HEAD
        + '<tr><td colspan="3">Children</td></tr><tr><td colspan="3">IV</td></tr>'
        + _rows(("&lt;29", "0-14", "10 mg/kg")),
        # a heading cell reaching into the body
        '<thead><tr><th rowspan="2">Age</th><th>PNA</th></tr></thead>'
        + _rows(("0-14",), ("29", "8")),
    ],
)
def test_headings_are_not_assigned_when_the_layout_is_uncertain(rows):
    text = _text(rows)
    assert "Column headings were not assigned" in text
    assert not re.search(r"\w: \S*\d", text.split("separated by |:)")[1])


def test_a_unit_in_the_second_heading_row_is_not_bracketed_twice():
    text = _text(
        "<thead><tr><th>Drug</th><th>Dose</th></tr><tr><th/><th>(mg/kg)</th></tr>"
        "</thead>" + _rows(("A", "5"))
    )
    assert text == "Table 1. Dose | Drug: A; Dose (mg/kg): 5"


def test_rows_as_printed_keep_their_order_groups_and_empty_cells():
    text = _text(
        _rows(("Drug", "Dose", "Interval"), ("Children", "", ""), ("A", "", "8 h"))
        + '<tr><td colspan="3">Adults</td></tr>'
        + _rows(("A", "500 mg", ""))
    )
    assert text.split("separated by |:) ")[1].split(" || ") == [
        "Drug | Dose | Interval",
        "Children |  |",
        "A |  | 8 h",
        "Adults",
        "A | 500 mg |",
    ]


def test_parts_of_a_long_uncertain_table_begin_with_what_heads_them():
    rows = [("name %d" % n, "text " * 12, "%d mg" % n) for n in range(60)]
    parts = _table_passages(
        _table(_rows(("Age", "Remark", "Dose"), ("Neonates", "", ""), *rows)), None
    )
    assert len(parts) > 2
    for part in parts:
        assert len(part[2]) <= pmc.TABLE_CHARS
        assert "Age | Remark | Dose || Neonates" in part[2]
    shown = " ".join(part[2] for part in parts)
    assert all("| %d mg" % n in shown for n in range(60))


def test_a_group_named_in_the_first_column_only_stays_with_its_rows():
    rows = [("row %d" % n, "1-2", "%d mg" % n) for n in range(60)]
    parts = _table_passages(
        _table(HEAD + _rows(("Neonates", "", "—"), *rows, ("Adults", "", ""), *rows)),
        None,
    )
    assert parts[0][2].endswith("[Neonates] Age: row 0; PNA (days): 1-2; Dose: 0 mg")
    assert parts[119][2].endswith("[Adults] Age: row 59; PNA (days): 1-2; Dose: 59 mg")


@pytest.mark.parametrize(
    "cell, text",
    [
        ("<p>10</p><p>5</p>", "10; 5"),
        ("10<break/>5", "10; 5"),
        (
            "<list><list-item><p>10</p></list-item><list-item><p>5</p></list-item></list>",
        )
        + ("10; 5",),
        ("HBsAg (-), HIV (–)", "HBsAg (-), HIV (–)"),
        ('2017<xref ref-type="bibr">15</xref>', "2017 [15]"),
        ('2017<sup><xref ref-type="bibr">15</xref></sup>', "2017 [15]"),
        ('5 mg [<xref ref-type="bibr">1</xref>,<xref ref-type="bibr">2</xref>]',)
        + ("5 mg [1,2]",),
        ('10<xref ref-type="table-fn">1</xref>', "10^1"),
        ("(kg)<sup>2</sup>", "(kg)^2"),
        ("1<sup>1</sup>/<sub>2</sub> tablets", "1 1/2 tablets"),
        ("10<sub>2</sub>", "10_2"),
        ("C<sub>max</sub>", "Cmax"),
        ("<inline-graphic/>", "[image]"),
    ],
)
def test_parts_of_a_cell_stay_apart_and_keep_their_meaning(cell, text):
    assert pmc._cell_text(ET.fromstring("<td>%s</td>" % cell)) == text


@pytest.mark.parametrize(
    "formula, text",
    [
        ("<m:msup><m:mn>10</m:mn><m:mn>9</m:mn></m:msup><m:mo>/</m:mo><m:mi>L</m:mi>",)
        + ("10^9/L",),
        ("<m:mfrac><m:mn>1</m:mn><m:mn>2</m:mn></m:mfrac>", "1/2"),
        ("<m:mfrac><m:mrow><m:mi>a</m:mi><m:mo>+</m:mo><m:mi>b</m:mi></m:mrow>",)
        + ("(a+b)/2",),
        ("<m:mn>5</m:mn><m:mo>\u2062</m:mo><m:mn>3</m:mn>", "5·3"),
        ("<m:msub><m:mi>C</m:mi><m:mn>0</m:mn></m:msub>", "C_0"),
    ],
)
def test_a_formula_keeps_its_powers_and_fractions(formula, text):
    if text == "(a+b)/2":
        formula += "<m:mn>2</m:mn></m:mfrac>"
    p = ET.fromstring(
        '<p xmlns:m="http://www.w3.org/1998/Math/MathML">x <inline-formula>'
        "<alternatives><tex-math>TeX</tex-math><m:math>%s</m:math></alternatives>"
        "</inline-formula> y</p>" % formula
    )
    assert _element_text(p) == "x %s y" % text


def test_citations_leave_the_text_and_signs_stay():
    p = ET.fromstring(
        '<p>HBsAg (-) patients [<xref ref-type="bibr">3</xref>–<xref ref-type="bibr">5'
        '</xref>] had 201 cells.<sup><xref ref-type="bibr">7</xref></sup> <xref ref-type="ref"><sup>8</sup></xref>, <xref ref-type="ref"><sup>9</sup>'
        "</xref> <xref "
        'ref-type="bibr">Smith et al. (2010)</xref> gave 10 mg.</p>'
    )
    assert _element_text(p) == (
        "HBsAg (-) patients had 201 cells. Smith et al. (2010) gave 10 mg."
    )


def test_text_after_a_table_inside_a_paragraph_is_kept():
    article = ET.fromstring(
        "<article><body><p>Doses are in <table-wrap><label>Table 1</label></table-wrap>"
        " and 5 mg/kg is usual.</p></body></article>"
    )
    texts = [p[2] for p in pmc._article_passages(article) if p[0] == "text"]
    assert texts == ["Doses are in and 5 mg/kg is usual."]


def test_a_cut_is_named_and_never_falls_inside_a_number_or_range():
    text = "dose of 10 000 mg or < 5 mg/kg or 10 – 20 mg every 12 hours " * 3
    for limit in range(20, 120):
        for end in (True, False):
            cut = pmc._cut(text, limit, end)
            assert "[cut: " in cut
            kept = re.sub(r" ?\[cut: \d+ characters \w+\] ?", "", cut)
            assert kept in text
            left = text[: text.index(kept)] if not end else kept
            assert not re.search(r"[\d<–]\s*$", left), (limit, cut)
    assert pmc._cut("5 mg", 100) == "5 mg"


def test_a_long_caption_and_several_footnotes_are_cut_with_a_note():
    table = _table(HEAD + _rows(("&lt;29", "0-14", "10 mg")), caption="word " * 200)
    for n in (1, 2):
        foot = ET.SubElement(table, "table-wrap-foot")
        ET.SubElement(foot, "label").text = "a"
        ET.SubElement(foot, "p").text = "foot %d " % n + "note " * (60 * n)
    text = _table_passages(table, None)[0][2]
    assert text.count("[cut: ") == 2
    assert "a foot 1" in text and "a foot 2" in text


class _Answer:
    def __init__(self, status, body=None):
        self.status_code, self._body, self.content = status, body, b"<html/>"

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


def _run(answer, query="gentamicin neonate dose"):
    tool = PMCFullTextSearchTool({"name": "PMC_search_fulltext"})
    with (
        patch("tooluniverse.pmc_fulltext_search_tool.time.sleep"),
        patch("tooluniverse.pmc_fulltext_search_tool.wait_for_ncbi"),
        patch.object(tool.session, "get", side_effect=answer),
    ):
        return tool.run({"query": query})


def _found(url, **_):
    if "esearch" in url:
        return _Answer(200, {"esearchresult": {"count": "2", "idlist": ["1", "2"]}})
    return None


def test_empty_query_is_refused():
    assert _run(None, query=" ")["status"] == "error"


def test_an_outage_is_an_error_and_not_an_empty_answer():
    """Search down, and search up but the article service down."""
    for answer in (
        lambda url, **k: _Answer(503),
        lambda url, **k: _found(url) or _Answer(503),
    ):
        reply = _run(answer)
        assert reply["status"] == "error" and reply["error"]


def test_articles_without_open_text_and_no_hits_are_no_match():
    assert _run(lambda url, **k: _found(url) or _Answer(200, {}))["status"] == (
        "no_match"
    )
    nothing = _Answer(200, {"esearchresult": {"count": "0", "idlist": []}})
    assert _run(lambda url, **k: nothing)["status"] == "no_match"


@pytest.mark.parametrize(
    "body",
    [
        {"esearchresult": {"ERROR": "Search Backend failed"}},
        {"error": "API rate limit exceeded"},
        {},
    ],
)
def test_an_error_inside_an_ncbi_answer_is_an_error(body):
    reply = _run(lambda url, **k: _Answer(200, body))
    assert reply["status"] == "error"
    assert "NCBI answered" in reply["searched"][0]["error"]


def test_an_error_in_place_of_an_article_is_an_error():
    broken = _Answer(200, {})
    broken.content = (
        b"<eFetchResult><ERROR>Unable to obtain query</ERROR></eFetchResult>"
    )
    reply = _run(lambda url, **k: _found(url) or broken)
    assert reply["status"] == "error"
    assert "Unable to obtain query" in reply["articles_skipped"][0]["reason"]


def test_further_passages_are_announced_and_the_answer_fits_its_schema():
    jsonschema = pytest.importorskip("jsonschema")
    article = _Answer(200, {})
    article.content = (
        "<article><front><article-meta><title-group><article-title>Gentamicin in "
        "neonates</article-title></title-group></article-meta></front><body><sec>"
        "<title>Dose</title><p>%s</p></sec></body></article>"
        % " ".join(
            "Gentamicin dose in neonate group %d was %d mg/kg with remark%d."
            % (n, n, n)
            for n in range(12)
        )
    ).encode()
    reply = _run(lambda url, **k: _found(url) or article)
    assert reply["status"] == "success"
    assert reply["passages_matching"] == 24 > len(reply["passages"])
    assert "%d more passages" % (24 - len(reply["passages"])) in reply["note"]
    assert "Titles or abstracts could not be fetched" in reply["note"]
    data = Path(pmc.__file__).parent / "data" / "europe_pmc_tools.json"
    config = next(
        t for t in json.loads(data.read_text()) if t["name"] == "PMC_search_fulltext"
    )
    jsonschema.validate(reply, config["return_schema"])


def test_the_registry_names_only_classes_that_exist():
    from tooluniverse._lazy_registry_static import STATIC_LAZY_REGISTRY

    source = (
        Path(pmc.__file__).parent / "ncbi_bookshelf_reference_tool.py"
    ).read_text()
    for name, module in STATIC_LAZY_REGISTRY.items():
        if module == "ncbi_bookshelf_reference_tool":
            assert "class %s(" % name in source
