"""ANMF neonatal formulary: the right monograph, the newest one, whole doses."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse import anmf_neonatal_formulary_tool as anmf

pytestmark = pytest.mark.unit

UPLOADS = "https://www.anmfonline.org/wp-content/uploads/2024/01/"
FILES = [
    "Gentamicin_ANMFv4.0_20240424.pdf",
    "Gentamicineyedrops_ANMFv1.0_20250101.pdf",
    "Morphine-Intravenous_ANMFv5.2_20260312.pdf",
    "Morphine-5-mg-per-mL-IV-18022021-4.0.pdf",
    "Indometacin_ANMFv3.1_20260416.pdf",
    "indometacin-indomethacin-18022021-2.0.pdf",
    "Potassium-chloride-IV_ANMFv4.1_20261008.pdf",
    "Insulin-for-hyperkalaemia_ANMFv3.1_20270730-1.pdf",
    "spironolactone-18032021-4.0.pdf",
]
MONOGRAPH = """
  Gentamicin                                    2024
  Newborn use only
  Alert          High risk medicine.
  Dose           5 mg/kg as follows:
                 < 30+0 weeks      IV/IM     48 hourly
                 >= 35+0 weeks     IV/IM     24 hourly
  Drug           Avoid cyclo-oxygenase inhibitors.
  Interactions   Extend the interval.
  Evidence       Efficacy
                 Several trials compared intervals.
  References     1. Somebody, 1999.

  Version 3.0    18/02/2021
  Current 4.0    24/04/2024
  REVIEW         24/04/2025
"""


@pytest.fixture
def site(monkeypatch, tmp_path):
    """The formulary's site, answering from memory."""
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path))
    monkeypatch.setattr(anmf.time, "sleep", lambda s: None)
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: (MONOGRAPH, 7))

    def get(url, **kwargs):
        page = " ".join(f'<a href="{UPLOADS}{f}">' for f in FILES)
        return MagicMock(status_code=200, url=url, text=page, content=b"%PDF-1.7")

    with patch.object(anmf.requests, "get", side_effect=get) as mock:
        yield mock


def _call(operation, **arguments):
    tool = anmf.ANMFNeonatalFormularyTool(
        {"name": "t", "fields": {"operation": operation}}
    )
    return tool.run(arguments)


def test_monograph_states_version_date_review_and_what_is_left_out(site):
    out = _call("get_monograph", drug="gentamicin sulfate")
    assert (out["drug"], out["version"], out["dated"]) == (
        "Gentamicin",
        "4.0",
        "2024-04-24",
    )
    assert "due for review on 2025-04-24" in out["note"]
    assert "< 30+0 weeks | IV/IM | 48 hourly" in out["summary_text"]
    assert (
        "Drug Interactions: Avoid cyclo-oxygenase inhibitors.\nExtend"
        in out["summary_text"]
    )
    assert "Somebody" not in out["summary_text"]
    assert "CC BY-NC 4.0" in out["attribution"]


@pytest.mark.parametrize("drug", ["potassium phosphate", "insulin glargine", "iron"])
def test_another_medicine_is_never_returned_instead(site, drug):
    out = _call("get_monograph", drug=drug)
    assert out["status"] == "not_found"
    assert "summary_text" not in out


def test_several_monographs_are_listed_newest_first(site):
    out = _call("get_monograph", drug="morphine")
    assert out["status"] == "choose_monograph"
    assert [m["version"] for m in out["monographs"]] == ["5.2", "4.0"]


def test_old_spelling_reaches_the_newest_edition(site):
    out = _call("get_monograph", drug="indomethacin")
    assert out["drug"] == "Indometacin"
    assert out["related_monographs"][0]["year"] == 2021


def test_a_date_still_to_come_is_not_a_year(site):
    out = _call("search", query="insulin")
    assert out["matches"][0]["year"] is None


def test_a_long_dose_section_is_never_cut(site):
    rows = "\n".join(f"{n} weeks | {n} mg/kg" for n in range(1500))
    text, complete = anmf._select_relevant_content(
        "X", "2024", "", {"Dose": rows, "Administration": rows}
    )
    assert "1499 weeks | 1499 mg/kg" in text
    assert complete == ["Dose"]


def test_words_stay_whole_and_cells_apart_without_pdftotext():
    def word(text, x0, x1, bottom=20):
        return {"text": text, "x0": x0, "x1": x1, "bottom": bottom}

    page = anmf._page_layout(
        [
            word("Dose", 30, 55),
            word("10", 100, 110),
            word("mg/mL", 112, 140),
            word("IV", 200, 210),
        ]
    )
    assert page.split("  ")[-1].strip() == "IV"
    assert "10 mg/mL  " in page


def test_unreadable_pdf_outage_and_foreign_url_are_errors(site, monkeypatch):
    assert (
        _call("get_monograph", url="https://evil.example.com/a.pdf")["status"]
        == "error"
    )
    assert _call("get_monograph")["status"] == "error"
    monkeypatch.setattr(anmf, "_extract_pdf_text", lambda data: ("", 3))
    assert "no text" in _call("get_monograph", drug="gentamicin")["error"]
    site.side_effect = requests.ConnectionError("down")
    assert _call("get_monograph", drug="spironolactone")["status"] == "error"


def test_an_index_page_without_monographs_is_an_error(site):
    site.side_effect = lambda url, **k: MagicMock(
        status_code=200, url=url, text="maintenance"
    )
    assert _call("search", query="gentamicin")["status"] == "error"
