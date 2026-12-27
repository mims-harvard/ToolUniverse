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
from tooluniverse.pmc_fulltext_search_tool import PMCFullTextSearchTool

pytestmark = pytest.mark.unit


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


def _article(body):
    return ET.fromstring("<article><body>%s</body></article>" % body)


def _table(name, *rows):
    """An article with one table. A row is written "a | b", its cells followed by
    ">2" (columns) or "v2" (rows) where merged; the first rows, down to "---",
    are the heading rows."""
    lines, part = {"thead": [], "tbody": []}, "thead"
    for row in rows:
        if row == "---":
            part = "tbody"
            continue
        cells = ""
        for cell in row.split("|"):
            text, span = cell.strip(), ""
            number = re.search(r" ([>v])(\d)$", text)
            if number:
                text = text[:-3].strip()
                kind = "colspan" if number[1] == ">" else "rowspan"
                span = ' %s="%s"' % (kind, number[2])
            text = text.replace("&", "&amp;").replace("<", "&lt;")
            cells += "<td%s>%s</td>" % (span, text)
        lines[part].append("<tr>%s</tr>" % cells)
    return _article(
        "<table-wrap><label>Table 1</label><caption><p>%s</p></caption><table>"
        "<thead>%s</thead><tbody>%s</tbody></table></table-wrap>"
        % (name, "".join(lines["thead"]), "".join(lines["tbody"]))
    )


def _found(article, words, room=100):
    """The lines given for the row with ``words``, of a table that is too long."""
    with patch.object(pmc, "TABLE_CHARS", room):
        units = [u for u in pmc._article_units(article, 0) if u.table is not None]
        table = units[0].table
        row = next(k for k, r in enumerate(table.rows) if words in r.text)
        assert row in {u.row for u in units}
        return pmc._table_answer(table, {row})[0].split("\n")


def test_a_small_table_is_given_whole_and_as_printed():
    article = _table(
        "Dose",
        "Drug v2 | CrCl >2",
        "30-50 | <30",
        "---",
        "Adults >3",
        "levofloxacin | 500 mg | 250 mg",
        "aspirin | 100 mg >2",
    )
    (unit,) = pmc._article_units(article, 0)
    assert pmc._table_answer(unit.table, None)[0].split("\n") == [
        "Table 1. Dose",
        "Drug | CrCl | CrCl",
        "Drug | 30-50 | <30",
        "Adults",
        "levofloxacin | 500 mg | 250 mg",
        "aspirin | 100 mg | 100 mg",
    ]


# Tables whose values an earlier version gave to a heading or group not theirs.
def test_cefiderocol_second_cvvh_block_is_not_labelled_cvvhd():
    """PMC9167810, Table 1: the filter stands in the middle of the line "CVVH"."""
    article = _table(
        "Cefiderocol during in vitro CRRT",
        "CRRT modality | Cmax (mg/L) | t½ (h) | CLCRRT (L/h)",
        "---",
        "CVVH | | | HF1400",
        "2 L/h, 50/50% | 87.7 ± 5.59 | 0.54 ± 0.04 | 1.98 ± 0.07",
        "4 L/h, 50/50% | 96.7 ± 4.87 | 0.31 ± 0.01 | 3.11 ± 0.34",
        "CVVHD | | | ",
        "2 L/h | 88.0 ± 4.53 | 0.48 ± 0.03 | 1.88 ± 0.16",
        "4 L/h | 86.9 ± 3.04 | 0.29 ± 0.02 | 3.36 ± 0.21",
        "CVVH | | | M150",
        "2 L/h, 50/50% | 93.2 ± 18.20 | 0.49 ± 0.02 | 1.68 ± 0.48",
        "4 L/h, 50/50% | 90.6 ± 6.68 | 0.30 ± 0.02 | 3.13 ± 0.34",
        "CVVHD | | | ",
        "2 L/h | 85.8 ± 4.52 | 0.52 ± 0.04 | 1.77 ± 0.15",
        "4 L/h | 97.2 ± 8.27 | 0.36 ± 0.03 | 2.50 ± 0.09",
    )
    assert _found(article, "90.6") == [
        "Table 1. Cefiderocol during in vitro CRRT",
        "CRRT modality | Cmax (mg/L) | t½ (h) | CLCRRT (L/h)",
        "CVVH |  |  | HF1400",
        "[…]",
        "CVVHD |  |  | ",
        "[…]",
        "CVVH |  |  | M150",
        "[…]",
        "4 L/h, 50/50% | 90.6 ± 6.68 | 0.30 ± 0.02 | 3.13 ± 0.34",
        "[…]",
    ]


def test_lopinavir_mean_ratios_come_with_their_own_heading_row():
    """PMC10501348, Table 1: "GMR" replaces "P" half-way down."""
    article = _table(
        "Lopinavir during and after rifampicin",
        "Patient Characteristics | 8-hourly | 12-hourly | P",
        "---",
        "Number of patients | 15 | 12 | ",
        "Sex, male | 10 | 7 | 0.66",
        "WAZ, median (IQR) | –1.2 (–1.6 to –0.5) | –1.0 (–2.2 to –0.7) | 0.53",
        "Pharmacokinetic Characteristics | n = 15 | n = 12 | GMR* (90% CI)",
        "Cmax, mg/L | 3.04 | 9.45 | 0.39 (0.24–0.64)",
        "AUC24, mg/h/L | 55.32 | 121.63 | 0.35 (0.21–0.61)",
    )
    assert _found(article, "AUC24")[1:] == [
        "Patient Characteristics | 8-hourly | 12-hourly | P",
        "[…]",
        "Pharmacokinetic Characteristics | n = 15 | n = 12 | GMR* (90% CI)",
        "[…]",
        "AUC24, mg/h/L | 55.32 | 121.63 | 0.35 (0.21–0.61)",
    ]


def test_a_row_of_dashes_is_a_line_like_the_others():
    """PMC13650489, Table 2: "Pharmacist" without a case is no group."""
    article = _table(
        "Caller settings",
        "Setting | 2020 | 2021 | Total",
        "---",
        "Medical centre | 15 | 21 | 103",
        "Nurse | 4 | 4 | 18",
        "Pharmacist | — | — | —",
        "Other health | — | 1 | 2",
        "Other setting | 4 | 3 | 11",
        "Doctor | 3 | 1 | 6",
    )
    assert _found(article, "Doctor")[1:] == [
        "Setting | 2020 | 2021 | Total",
        "[…]",
        "Pharmacist | — | — | —",
        "[…]",
        "Doctor | 3 | 1 | 6",
    ]


def test_amikacin_nomogram_keeps_all_age_lines_above_the_row():
    """PMC12507653, Table 3: weight across, creatinine down, age between."""
    ages = ("1–7", "8–14", "15–21")
    rows = []
    for n, age in enumerate(ages):
        rows += ["PNA: %s days >4" % age]
        rows += ["0.15–0.29 | %d q 24H | 15 q 21H | 12 q 18H" % (17 + n)]
        rows += ["0.30–0.49 | %d q 30H | 13 q 24H | 12 q 24H" % (17 + n)]
    article = _table(
        "Amikacin in term neonates",
        "WT | 2.00–2.49 v2 | 2.50–2.99 v2 | 3.00–3.49 v2",
        "SCR",
        "---",
        *rows,
    )
    assert _found(article, "19 q 30H")[1:] == [
        "WT | 2.00–2.49 | 2.50–2.99 | 3.00–3.49",
        "SCR | 2.00–2.49 | 2.50–2.99 | 3.00–3.49",
        "PNA: 1–7 days",
        "[…]",
        "PNA: 8–14 days",
        "[…]",
        "PNA: 15–21 days",
        "[…]",
        "0.30–0.49 | 19 q 30H | 13 q 24H | 12 q 24H",
    ]


def test_vancomycin_heading_rows_inside_the_body_come_along():
    """PMC10101232, Table 1: age in the upper part, creatinine in the lower one."""
    article = _table(
        "Vancomycin dosing regimens",
        "Reference | PMA (weeks) | PNA (days) | Dose (mg/kg/dose) | Interval (hours)",
        "---",
        "NeoFax v4 | ≤29 v2 | ≤14 | 10–15 | 18",
        ">14 | 10–15 | 12",
        "30–36 v2 | ≤14 | 10–15 | 12",
        ">14 | 10–15 | 8",
        "Lexicomp, age v3 | PMA (weeks) | PNA (days) | Dose (mg/kg/dose) | Interval (hours)",
        "≤29 | ≤21 | 15 | 18",
        "| > 21 | 15 | 12",
        "Lexicomp, kidney v4 | GA (weeks) | Scr (mg/dl) | | ",
        "≤28 v2 | <0.5 | 15 | 12",
        "0.5–0.7 | 20 | 24",
        ">28 | >1.6 | 15 | 48",
    )
    assert _found(article, ">1.6")[1:] == [
        "Reference | PMA (weeks) | PNA (days) | Dose (mg/kg/dose) | Interval (hours)",
        "[…]",
        "Lexicomp, age | PMA (weeks) | PNA (days) | Dose (mg/kg/dose) | Interval (hours)",
        "[…]",
        "Lexicomp, kidney | GA (weeks) | Scr (mg/dl) |  | ",
        "[…]",
        "Lexicomp, kidney | >28 | >1.6 | 15 | 48",
    ]


def test_warfarin_after_rifampicin_shows_both_lines():
    """PMC12324922, Table 2: "Before" is a heading row, "After" is in the body."""
    article = _table(
        "Warfarin and INR",
        "Before initiation of rifampicin >2",
        "---",
        "Warfarin dose at baseline | 5 (5-6)",
        "Baseline INR | 2 (1.4–2.5)",
        "After initiation of rifampicin >2",
        "INR level after starting rifampicin | 1.3 (1.1–1.6)",
        "Warfarin dose once INR stabilized | 10 (5–14)",
        "INR reached desired target | ",
        "Yes | 57 (55.9%)",
    )
    assert _found(article, "stabilized")[1:] == [
        "Before initiation of rifampicin",
        "[…]",
        "After initiation of rifampicin",
        "[…]",
        "Warfarin dose once INR stabilized | 10 (5–14)",
        "[…]",
    ]


def test_bands_as_second_headings_and_a_row_without_a_name():
    article = _table(
        "Amikacin",
        "Drug | PNA 0-7 days | PNA 8-28 days",
        "---",
        "Amikacin | 15 mg/kg | 18 mg/kg",
        "Gentamicin | 4 mg/kg | 5 mg/kg",
        "Drug | CrCl 30-50 | CrCl 10-29",
        "Amikacin | 7.5 mg/kg | 4 mg/kg",
        "Gentamicin | 3 mg/kg | 2 mg/kg",
        "| every 24 h | every 48 h",
    )
    lines = _found(article, "every 48 h")
    assert "Drug | CrCl 30-50 | CrCl 10-29" in lines
    assert lines[-2:] == [
        "Gentamicin | 3 mg/kg | 2 mg/kg",
        " | every 24 h | every 48 h",
    ]


def test_long_lines_are_cut_with_a_mark_and_rows_come_with_their_neighbours():
    article = _table(
        "word " * 200,
        "Drug | Dose",
        "---",
        "Children | ",
        *["name %d | %d mg" % (n, n) for n in range(60)],
        "remark " * 100 + "| ",
        "last | 5 mg",
    )
    lines = _found(article, "last", room=600)
    assert lines[0].endswith("word […]") and len(lines[0]) < 420
    assert lines[3].startswith("remark") or "[…]" in lines
    assert lines[-1] == "last | 5 mg"
    lines = _found(
        _table("D", "A | B", "---", *["n%d | %d mg" % (n, n) for n in range(99)]),
        "n50 ",
        600,
    )
    assert lines == [
        "Table 1. D",
        "A | B",
        "[…]",
        "n49 | 49 mg",
        "n50 | 50 mg",
        "n51 | 51 mg",
        "[…]",
    ]


def test_sentences_are_not_split_behind_an_initial():
    assert pmc._sentences("As J. V. Aranda said. [3] Give 5 mg.") == [
        "As J. V. Aranda said. [3]",
        "Give 5 mg.",
    ]


def test_rows_of_one_table_come_together_and_methods_are_left_out():
    article = _article(
        "<sec><title>Methods</title><p>Amikacin was given.</p><sec><title>Dose</title>"
        "<p>Amikacin 99 mg/kg was measured.</p></sec></sec><sec><title>Results</title>"
        "<p>We advise:</p><list><list-item><p>amikacin 15 mg/kg</p></list-item></list>"
        '<p>First.<sup><xref ref-type="bibr">3</xref></sup> Amikacin is cleared.</p></sec>'
    )
    units = pmc._article_units(article, 0)
    assert [(u.section, u.text, u.context) for u in units] == [
        ("Results", "We advise:", ("", "")),
        ("Results", "amikacin 15 mg/kg", ("We advise:", "")),
        ("Results", "First. [3]", ("", "Amikacin is cleared.")),
        ("Results", "Amikacin is cleared.", ("First. [3]", "")),
    ]
    table = _table("D", "A | B", "---", *["n%d | %d mg" % (n, n) for n in range(300)])
    units = pmc._article_units(table, 0)
    scored = [(1.0, k, (), [], 0) for k in (250, 10, 11)]
    info = [dict.fromkeys(("pmcid", "title", "year", "type"))]
    passages, _together, shown = PMCFullTextSearchTool._select(
        scored, units, [set()] * len(units), info
    )
    assert (len(passages), shown) == (1, 3)
    assert passages[0]["text"].split("\n") == [
        "Table 1. D",
        "A | B",
        "[…]",
        *["n%d | %d mg" % (n, n) for n in (9, 10, 11, 12)],
        "[…]",
        *["n%d | %d mg" % (n, n) for n in (249, 250, 251)],
        "[…]",
    ]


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


def _hits(url, **_):
    if "esearch" in url:
        return _Answer(200, {"esearchresult": {"count": "2", "idlist": ["1", "2"]}})
    return None


def test_empty_query_is_refused():
    assert _run(None, query=" ")["status"] == "error"


def test_an_outage_is_an_error_and_not_an_empty_answer():
    """Search down, and search up but the article service down."""
    for answer in (
        lambda url, **k: _Answer(503),
        lambda url, **k: _hits(url) or _Answer(503),
    ):
        reply = _run(answer)
        assert reply["status"] == "error" and reply["error"]


def test_articles_without_open_text_and_no_hits_are_no_match():
    assert _run(lambda url, **k: _hits(url) or _Answer(200, {}))["status"] == (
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
    reply = _run(lambda url, **k: _hits(url) or broken)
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
    reply = _run(lambda url, **k: _hits(url) or article)
    assert reply["status"] == "success"
    assert reply["passages_matching"] == 24 > len(reply["passages"])
    assert "%d more sentences" % (24 - len(reply["passages"])) in reply["note"]
    assert "The text of methods sections was not searched" in reply["note"]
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


NAMES = {
    "tacrolimus": "tacrolimus",
    "fluconazole": "fluconazole",
    "rifampin": "rifampicin",
    "rifampicin": "rifampicin",
}


def _two_medicines(query, together, apart=()):
    """The reply for ``query`` and the searches made; the articles, each a text,
    are found for both medicines or for one of them."""
    texts = dict(enumerate([*together, *apart], 1))
    searches = []

    def answer(url, params=None, **_):
        if "esearch" in url:
            searches.append(params["term"])
            both = " AND flucon" in params["term"] or " AND (rifam" in params["term"]
            ids = [n for n in texts if (n <= len(together)) == both]
            found = {"count": str(len(ids)), "idlist": list(map(str, ids))}
            return _Answer(200, {"esearchresult": found})
        if (params or {}).get("db") != "pmc" or "efetch" not in url:
            return _Answer(200, {})
        reply = _Answer(200, {})
        reply.content = (
            "<article><front><article-meta><title-group><article-title>A study"
            "</article-title></title-group></article-meta></front><body>%s</body>"
            "</article>" % texts[int(params["id"])]
        ).encode()
        return reply

    with patch("tooluniverse.clinical_query_terms.drug_lexicon", return_value=NAMES):
        return _run(answer, query=query), searches


def _texts(sentence, n):
    return ["<p>%s</p>" % sentence.format(k="abcdefgh"[k] * 5) for k in range(n)]


def test_two_medicines_are_searched_together_and_not_apart_when_enough_is_found():
    reply, searches = _two_medicines(
        "tacrolimus fluconazole interaction",
        [
            "<p>Tacrolimus alone has an interaction %s.</p>%s" % (k * 5, text)
            for k, text in zip(
                "stuvwx",
                _texts("The {k} interaction of fluconazole raised tacrolimus.", 6),
            )
        ],
    )
    assert all("tacrolimus" in s and "fluconazole" in s for s in searches)
    assert len(reply["articles_read"]) == 6
    first = reply["passages"][:6]
    assert all("fluconazole raised tacrolimus" in p["text"] for p in first)
    assert {p["medicine"] for p in first} == {"tacrolimus + fluconazole"}
    assert "Articles on tacrolimus and fluconazole together" in reply["note"]


@pytest.mark.parametrize("n_together", [0, 2])
def test_too_little_on_two_medicines_together_is_filled_up_and_said(n_together):
    reply, searches = _two_medicines(
        "tacrolimus fluconazole interaction",
        _texts("The {k} interaction of fluconazole raised tacrolimus.", n_together),
        _texts("The {k} interaction of tacrolimus with food.", 3)
        + _texts("The {k} interaction of fluconazole with food.", 3),
    )
    assert any("fluconazole" not in s for s in searches)
    medicines = [p["medicine"] for p in reply["passages"]]
    assert medicines[:n_together] == ["tacrolimus + fluconazole"] * n_together
    assert set(medicines[n_together:]) == {"tacrolimus", "fluconazole"}
    assert "tacrolimus and fluconazole together: %d." % n_together in reply["note"]
    assert "also searched separately" in reply["note"]


def test_a_list_of_names_does_not_answer_a_question_for_two_doses():
    reply, _ = _two_medicines(
        "tacrolimus fluconazole dose",
        _texts("Drugs given were {k}, tacrolimus and fluconazole.", 6),
        _texts("The {k} dose of tacrolimus was 5 mg.", 3)
        + _texts("The {k} dose of fluconazole was 200 mg.", 3),
    )
    assert "mg" in reply["passages"][0]["text"]
    assert "together with a dose: 0." in reply["note"]


def test_two_names_of_a_medicine_are_one_word_of_the_query():
    read = pmc._term_reader([("rifampin", ["rifampin", "rifampicin"])])
    assert read("rifampin and rifampicin") == clinical_terms("rifampicin") * 2
