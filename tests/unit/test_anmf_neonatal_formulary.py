"""ANMF neonatal formulary: the right monograph, the current one, whole doses."""

import threading
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse import anmf_neonatal_formulary_tool as anmf

pytestmark = pytest.mark.unit

UPLOADS = "https://www.anmfonline.org/wp-content/uploads/2024/01/"
# The page's lists, with names as it spells them.
CURRENT = [
    ("Gentamicin", "Gentamicin_ANMFv4.0_20240424.pdf"),
    ("Morphine - Intravenous", "Morphine-Intravenous_ANMFv5.2_20260312.pdf"),
    ("Morphine ORAL", "Morphine-Oral_ANMFv3.0_20210916.pdf"),
    (
        "Adrenaline (Epinephrine) Nebulised",
        "Adrenaline-Nebulised_ANMFv1.0_20220101.pdf",
    ),
    ("Indometacin (Indomethacin)", "Indometacin_ANMFv3.1_20260416.pdf"),
    ("Potassium chloride IV", "Potassium-chloride-IV_ANMFv4.1_20261008.pdf"),
    (
        "Insulin for Hyperkalaemia (superseded, see new release monohraph)",
        "Insulin-for-hyperkalaemia_ANMFv3.1_20270730-1.pdf",
    ),
    (
        "Colecalciferol (Cholecalciferol) &#8211; Vitamin D3",
        "../02/Vitamin-D_v4.0.pdf",
    ),
    ("Vitamin D (Cholecalciferol)", "Vitamin-D_v4.0.pdf"),
    ("Amphotericin B Conventional", "amphotericin-b-conventional-05012021-2.0.pdf"),
    ("Amphotericin B Liposomal", "amphoterician-b-liposomal-16112020-1.2.pdf"),
    ("Pyridoxal-5-Phosphate", "Pyridoxal-5-phosphate_ANMFv1.0_20250526.pdf"),
    ("Phosphorus", "Phosphorus_ANMFv5.0_20251204-1.pdf"),
    ("Pentavite", "Pentavite_ANMFv3.0_20240711.pdf"),
    ("Ranitidine (Discontinued)", "ranitidine-18022021-2.0.pdf"),
]
NEW = [
    ("Insulin for Hyperkalaemia", "Insulin-for-hyperkalaemia_ANMFv4.0_20261105.pdf"),
    ("Pentavite", "Pentavite__ANMFv4.0_20250717.pdf"),
]
ARCHIVED = [
    ("Cholecalciferol &#8211; Vitamin D3", "colecalciferol-20052021-3.0.pdf"),
    ("Infanrix Hexa", "infanrix-hexa-15042021-2.0.pdf"),
]
MONOGRAPH = """
  Gentamicin                                    2024
  Newborn use only
  Alert          High risk medicine.
  Dose           5 mg/kg as follows:
                 < 30^+0 weeks     IV/IM     48 hourly
                 >= 35^+0 weeks    IV/IM     24 hourly
  Drug           Avoid cyclo-oxygenase inhibitors.
  Interactions   Extend the interval.
  Monitoring     {monitoring}
  Evidence       Efficacy
                 Several trials compared intervals.
  References     1. Somebody, 1999.

  Version 3.0    18/02/2021
  {label}    24/04/2024
  ANMF consensus group      Gentamicin      Page 7 of 7
  REVIEW         24/04/2025
"""


def _page():
    def links(entries):
        return "".join(
            f'<li><a href="{UPLOADS}{f}" class="medlist">{t}</a></li>'
            for t, f in entries
        )

    return (
        f"<h4>ANMF – Current Monographs</h4>{links(CURRENT)}"
        f"<h4>ANMF – New Monograph Releases (awaiting electronic build)</h4>{links(NEW)}"
        f"<h4>ANMF – Archived Monographs<br>(previous versions)</h4>{links(ARCHIVED)}"
        f"<h4>CONTACT US</h4><a href='{UPLOADS}Stray_ANMFv1.0_20200101.pdf'>Stray</a>"
        f"<h4>ANMF– Current Monographs</h4>{links(CURRENT)}"
    )


def _text(label="Current 4.0", monitoring="Trough concentrations."):
    return MONOGRAPH.format(label=label, monitoring=monitoring)


@pytest.fixture
def site(monkeypatch, tmp_path):
    """The formulary's site, answering from memory."""
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path))
    monkeypatch.setattr(anmf.time, "sleep", lambda s: None)
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: (_text(), 7))

    def get(url, **kwargs):
        return MagicMock(status_code=200, url=url, text=_page(), content=b"%PDF-1.7")

    with patch.object(anmf.requests, "get", side_effect=get) as mock:
        yield mock


def _call(operation, **arguments):
    tool = anmf.ANMFNeonatalFormularyTool(
        {"name": "t", "fields": {"operation": operation}}
    )
    return tool.run(arguments)


def test_monograph_states_version_date_review_and_what_is_left_out(site):
    out = _call("get_monograph", drug="gentamicin sulfate")
    assert (out["drug"], out["state"], out["version"], out["dated"]) == (
        "Gentamicin",
        "current",
        "4.0",
        "2024-04-24",
    )
    assert "due for review on 2025-04-24" in out["note"]
    assert "< 30^+0 weeks | IV/IM | 48 hourly" in out["summary_text"]
    assert (
        "Drug Interactions: Avoid cyclo-oxygenase inhibitors.\nExtend"
        in out["summary_text"]
    )
    assert "Somebody" not in out["summary_text"]
    assert "CC BY-NC 4.0" in out["attribution"]


@pytest.mark.parametrize(
    "drug, file",
    [
        ("cholecalciferol", "Vitamin-D_v4.0.pdf"),
        ("vitamin d3", "Vitamin-D_v4.0.pdf"),
        ("insulin for hyperkalemia", "Insulin-for-hyperkalaemia_ANMFv4.0_20261105.pdf"),
        ("pentavite", "Pentavite__ANMFv4.0_20250717.pdf"),
        ("indomethacin", "Indometacin_ANMFv3.1_20260416.pdf"),
        ("nebulised epinephrine", "Adrenaline-Nebulised_ANMFv1.0_20220101.pdf"),
        ("epinephrine nebulised", "Adrenaline-Nebulised_ANMFv1.0_20220101.pdf"),
    ],
)
def test_a_name_leads_to_the_current_edition(site, drug, file):
    out = _call("get_monograph", drug=drug)
    assert out["url"].endswith("/" + file)
    assert out["state"] == "current"


@pytest.mark.parametrize("drug", ["infanrix hexa", "ranitidine"])
def test_an_edition_no_longer_current_is_named_but_not_given(site, drug):
    out = _call("get_monograph", drug=drug)
    assert out["status"] == "not_found"
    assert "summary_text" not in out
    assert out["archived_monographs"][0]["state"] in ("archived", "discontinued")


def test_an_old_edition_asked_for_by_url_says_so(site):
    out = _call("get_monograph", url=UPLOADS + "colecalciferol-20052021-3.0.pdf")
    assert out["state"] == "archived"
    assert out["note"].startswith("NOT CURRENT")
    assert "Vitamin-D_v4.0.pdf" in out["note"]
    assert "ARCHIVED EDITION" in out["summary_text"]


def test_search_lists_the_state_and_current_editions_first(site):
    out = _call("search", query="insulin")
    assert [(m["version"], m["state"]) for m in out["matches"]] == [
        ("4.0", "current"),
        ("3.1", "superseded"),
    ]
    # its file name has a date still to come
    assert out["matches"][1]["year"] is None
    everything = _call("search", limit=400)
    states = {m["url"].rsplit("/", 1)[1]: m["state"] for m in everything["matches"]}
    assert len(states) == everything["total_matches"] == 19
    assert states["Pentavite_ANMFv3.0_20240711.pdf"] == "superseded"
    assert states["Stray_ANMFv1.0_20200101.pdf"] == "not stated"


@pytest.mark.parametrize("drug", ["insulin glargine", "iron", "fentanyl"])
def test_another_medicine_is_never_returned_instead(site, drug):
    out = _call("get_monograph", drug=drug)
    assert out["status"] == "not_found"
    assert "summary_text" not in out


@pytest.mark.parametrize(
    "drug, names",
    [
        ("morphine", {"Morphine - Intravenous", "Morphine ORAL"}),
        ("amphotericin", {"Amphotericin B Conventional", "Amphotericin B Liposomal"}),
        ("phosphate", {"Phosphorus", "Pyridoxal-5-Phosphate"}),
        ("potassium phosphate", {"Phosphorus"}),
        ("insulin", {"Insulin for Hyperkalaemia"}),
        ("chloride", {"Potassium chloride IV"}),
    ],
)
def test_a_part_of_a_name_gives_a_list_and_no_dose(site, drug, names):
    out = _call("get_monograph", drug=drug)
    assert out["status"] == "choose_monograph"
    assert {m["drug"] for m in out["monographs"]} == names
    assert "summary_text" not in out


@pytest.mark.parametrize(
    "label, version",
    [
        ("Current 4.0", "4.0"),
        ("Revised 4.1", "4.1"),
        ("Version: 4.2", "4.2"),
        ("Current version 4.3 (minor errata)", "4.3"),
        ("4.4", "4.4"),
        ("Fourth edition", "not stated"),
    ],
)
def test_the_version_is_the_documents_own_or_not_stated(
    site, monkeypatch, label, version
):
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: (_text(label), 7))
    out = _call("get_monograph", drug="gentamicin")
    assert out["version"] == version
    if version == "not stated":
        assert out["dated"] == "2024-04-24"
        assert "file name says 4.0" in out["note"]


def test_the_older_form_of_a_monograph_is_read(site, monkeypatch):
    text = """
  Calogen                                 2018
  Key points          4.5 kcal/mL.
                      This has been so since 2015
  Indication          Fat supplementation for neonates.
  Dosage / Interval   1-2 g/kg/day in 3-4 divided doses.
  Stability           Once opened, 14 days.
  Special             Shake well.
  comments            Not for IV use.
  Evidence summary    Dose
                      One trial used 4 g/kg/day.
  Original version Date:            Author: Somebody
  Current Version number: 2         Version Date: 26/06/2018
  Risk Rating: Low                  Due for Review: 26/06/2023
"""
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: (text, 1))
    out = _call("get_monograph", drug="gentamicin")
    assert (out["version"], out["dated"], out["review_due"]) == (
        "2",
        "2018-06-26",
        "2023-06-26",
    )
    sections = anmf._parse_sections(text)
    assert "Overview" not in sections  # the page's title is no content
    assert sections["Key Points"] == "4.5 kcal/mL.\nThis has been so since 2015"
    assert "4.5 kcal/mL" in out["summary_text"]
    assert sections["Dose"] == "1-2 g/kg/day in 3-4 divided doses."
    assert sections["Special Comments"] == "Shake well.\nNot for IV use."


def test_the_appendix_behind_the_references_is_a_section(site, monkeypatch):
    """Infusion-rate tables; the references and the authors are left out."""
    text = _text().replace(
        "  Version 3.0",
        """  Appendix       Infusion tables
                 Table 1: 1000 microgram/mL
                 Rate (mL/hr)     0.1      0.2
  Dose                 0.5        3        7
\x0c  Gentamicin                                    2024
  Newborn use only
  Route                 1         2        3
  VERSION/NUMBER    DATE
  Version 3.0""",
    )
    monkeypatch.setattr(
        anmf,
        "_extract_pdf_text",
        lambda data: (text + "  Author/s   Somebody Else\n", 7),
    )
    out = _call("get_monograph", drug="gentamicin")
    assert "Appendix" in out["sections_not_shown_in_full"]
    assert out["version"] == "4.0"
    out = _call("get_monograph", drug="gentamicin", query="Appendix")
    assert (
        "Rate (mL/hr) | 0.1 | 0.2\nDose | 0.5 | 3 | 7\nRoute | 1 | 2 | 3"
        in (out["summary_text"])
    )
    assert "Dose: 5 mg/kg as follows:" in out["summary_text"]
    assert "Somebody" not in out["summary_text"]


def test_only_the_pages_own_year_and_footer_are_left_out():
    page = """
                         Magnesium
                         Newborn use only
                                                     2026
  Dose           BSA = square root of (height x weight)
                                                     3600
                 1000
                 ANMF consensus group recommends 2 mg.
                 Used since
                 2015
  ANMF consensus group         Magnesium         Page 1 of 9
"""
    assert anmf._parse_sections(page) == {
        "Dose": "BSA = square root of (height x weight)\n3600\n1000\n"
        "ANMF consensus group recommends 2 mg.\nUsed since\n2015",
    }


@pytest.mark.parametrize(
    "heading",
    [
        "ANMF – Current Monographs",
        "ANMF– Current Monographs",
        "ANMF – New Monograph Releases (awaiting electronic build)",
        "ANMF – Archived Monographs<br>(previous versions)",
    ],
)
@pytest.mark.parametrize("change", ["renamed", "no heading"])
def test_a_missing_heading_of_the_page_is_an_error(site, heading, change):
    """Else the old editions below it would count as current."""
    new = "<h4>Files</h4>" if change == "renamed" else f"<p>{heading}</p>"
    page = _page()
    if "Current" in heading:  # it stands on the page twice
        for h in ("ANMF – Current Monographs", "ANMF– Current Monographs"):
            page = page.replace(f"<h4>{h}</h4>", new)
    else:
        page = page.replace(f"<h4>{heading}</h4>", new)
    site.side_effect = lambda url, **k: MagicMock(status_code=200, url=url, text=page)
    out = _call("get_monograph", drug="gentamicin")
    assert out["status"] == "error"
    assert "not all found" in out["error"]


def test_a_misspelt_name_gets_a_suggestion_and_a_vitamin_its_monograph(site):
    out = _call("get_monograph", drug="gentamycin")
    assert (out["status"], out["similar_names"]) == ("not_found", ["Gentamicin"])
    out = _call("get_monograph", drug="insullin")
    assert out["similar_names"] == ["Insulin for Hyperkalaemia"]
    out = _call("get_monograph", drug="vitamin b6")
    assert out["status"] == "choose_monograph"
    assert [m["drug"] for m in out["monographs"]] == ["Pyridoxal-5-Phosphate"]


def test_a_section_named_in_query_is_shown_whole(site, monkeypatch):
    rows = "\n                 ".join(f"row {n} of monitoring" for n in range(600))
    text = _text(monitoring=rows)
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: (text, 7))
    out = _call("get_monograph", drug="gentamicin")
    assert "Monitoring" in out["sections_not_shown_in_full"]
    out = _call("get_monograph", drug="gentamicin", query="Monitoring")
    assert "Monitoring" not in out.get("sections_not_shown_in_full", [])
    assert "row 599 of monitoring" in out["summary_text"]


def test_a_long_dose_section_is_never_cut(site):
    rows = "\n".join(f"{n} weeks | {n} mg/kg" for n in range(1500))
    text, complete = anmf._select_relevant_content(
        "X", "2024", "", {"Dose": rows, "Administration": rows}
    )
    assert "1499 weeks | 1499 mg/kg" in text
    assert complete == ["Dose"]


def test_threads_keep_the_crawl_delay_between_them(monkeypatch):
    clock, asked, guard = [1000.0], [], threading.Lock()

    def sleep(seconds):
        with guard:
            clock[0] += seconds

    def get(url, **kwargs):
        asked.append(clock[0])
        return MagicMock(status_code=200, url=url)

    monkeypatch.setattr(anmf.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(anmf.time, "sleep", sleep)
    monkeypatch.setattr(anmf, "_LAST_REQ_TS", 0.0)
    monkeypatch.setattr(anmf.requests, "get", get)
    start = threading.Barrier(6)

    def work():
        start.wait()
        anmf._polite_get(anmf.ANMF_INDEX_URL)

    threads = [threading.Thread(target=work) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    gaps = [b - a for a, b in zip(asked, asked[1:])]
    assert len(asked) == 6
    assert min(gaps) >= anmf._MIN_REQ_INTERVAL


def test_threads_asking_for_one_page_fetch_it_once(site):
    start = threading.Barrier(5)

    def work():
        start.wait()
        _call("search", query="gentamicin")

    threads = [threading.Thread(target=work) for _ in range(5)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert site.call_count == 1


def _word(text, x0, x1, bottom=20.0, size=10.0):
    return {"text": text, "x0": x0, "x1": x1, "bottom": bottom, "size": size}


def test_words_stay_whole_and_cells_apart():
    page = anmf._page_layout(
        [
            _word("Dose", 30, 55),
            _word("10", 100, 110),
            _word("mg/mL", 112, 140),
            _word("IV", 200, 210),
        ]
    )
    assert page.split("  ")[-1].strip() == "IV"
    assert "10 mg/mL  " in page


def test_raised_characters_are_marked_and_lowered_ones_are_not():
    page = anmf._page_layout(
        [
            _word("10", 100, 110),
            _word("9", 110.4, 113.7, 15.6, 6.5),
            _word("/L", 113.7, 122),
            _word("HCO", 140, 160),
            _word("3", 160, 163, 23.0, 6.5),
            _word("2-8", 200, 213),
            _word("0", 213, 216, 15.6, 6.5),
            _word("C", 216.3, 222),
        ]
    )
    assert page.split() == ["10^9/L", "HCO3", "2-8°C"]


def test_unreadable_pdf_outage_and_foreign_url_are_errors(site, monkeypatch):
    assert (
        _call("get_monograph", url="https://evil.example.com/a.pdf")["status"]
        == "error"
    )
    assert _call("get_monograph")["status"] == "error"
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: ("", 3))
    assert "no text" in _call("get_monograph", drug="gentamicin")["error"]
    site.side_effect = requests.ConnectionError("down")
    assert _call("get_monograph", drug="phosphorus")["status"] == "error"


@pytest.mark.parametrize(
    "page", ["maintenance", f'<h4>Files</h4><a href="{UPLOADS}A_v1.0.pdf">A</a>']
)
def test_a_page_without_its_list_of_current_monographs_is_an_error(site, page):
    site.side_effect = lambda url, **k: MagicMock(status_code=200, url=url, text=page)
    assert _call("search", query="gentamicin")["status"] == "error"
