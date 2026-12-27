"""PMC_search_fulltext: query analysis, table reading and honest failures. No network."""

import xml.etree.ElementTree as ET
from unittest.mock import patch

import pytest
import requests

from tooluniverse.clinical_query_terms import clinical_terms, parse_clinical_query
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
