"""Unit tests for ANMFNeonatalFormularyTool and KDIGOGuidelineTool."""

from unittest.mock import patch

import pytest

from tooluniverse.anmf_neonatal_formulary_tool import (
    ANMFNeonatalFormularyTool,
    _parse_sections,
)
from tooluniverse.kdigo_guideline_tool import (
    KDIGOGuidelineTool,
    _resolve_topic,
    _split_chunks,
)


@pytest.mark.unit
def test_anmf_search_and_url_validation():
    """ANMF search matches monographs with NSW Health CC BY-NC 4.0 attribution and blocks non-ANMF URLs."""
    fake_index = [
        {
            "drug": "Gentamicin",
            "drug_norm": "gentamicin",
            "version": "v3.0",
            "year": 2024,
            "url": "https://www.anmfonline.org/wp-content/uploads/2024/01/Gentamicin.pdf",
        },
        {
            "drug": "Piperacillin-tazobactam",
            "drug_norm": "piperacillin tazobactam",
            "version": "v2.0",
            "year": 2024,
            "url": "https://www.anmfonline.org/wp-content/uploads/2024/01/PipTazo.pdf",
        },
    ]
    search_tool = ANMFNeonatalFormularyTool({"name": "ANMF_search_monographs", "fields": {"operation": "search"}})
    get_tool = ANMFNeonatalFormularyTool({"name": "ANMF_get_monograph", "fields": {"operation": "get_monograph"}})

    with patch("tooluniverse.anmf_neonatal_formulary_tool._load_index", return_value=fake_index):
        res = search_tool.run({"query": "gentamicin", "limit": 5})
    assert len(res["matches"]) == 1
    assert "CC BY-NC 4.0" in res["attribution"]

    err = get_tool.run({"url": "https://evil.example.com/fake.pdf"})
    assert err["status"] == "error"


@pytest.mark.unit
def test_anmf_parse_sections_preserves_dose_and_monitoring():
    """ANMF monograph section parser extracts Dose and Monitoring sections cleanly."""
    sample = (
        "Gentamicin\n"
        "ALERT\nMonitor trough concentrations before second dose.\n"
        "Dose\n< 30+0 weeks: 5 mg/kg 48 hourly\n30+0 to 34+6 weeks: 4.5 mg/kg 36 hourly\n"
        "Monitoring\nCheck serum trough < 1 mg/L prior to next dose.\n"
    )
    sections = _parse_sections(sample)
    assert "Dose" in sections
    assert "48 hourly" in sections["Dose"]
    assert "Monitoring" in sections


@pytest.mark.unit
def test_kdigo_list_topic_resolution_and_search():
    """KDIGO list filters by query, resolves topics, and ranks recommendation chunks."""
    fake_guides = [
        {
            "title": "Chronic Kidney Disease (CKD)",
            "slug": "ckd-evaluation-and-management",
            "url": "https://kdigo.org/guidelines/ckd-evaluation-and-management/",
        },
        {
            "title": "Acute Kidney Injury (AKI)",
            "slug": "acute-kidney-injury",
            "url": "https://kdigo.org/guidelines/acute-kidney-injury/",
        },
    ]
    assert _resolve_topic(fake_guides, "ckd")["slug"] == "ckd-evaluation-and-management"

    list_tool = KDIGOGuidelineTool({"name": "KDIGO_list_guidelines", "fields": {"operation": "list"}})
    with patch("tooluniverse.kdigo_guideline_tool._load_guideline_index", return_value=fake_guides):
        res = list_tool.run({"query": "ckd"})
    assert len(res["guidelines"]) == 1
    assert "Kidney International" in res["usage_note"]

    raw_text = (
        "Recommendation 3.2.1: We recommend initiating metformin in patients with T2D and CKD when eGFR >= 30 mL/min/1.73 m2 "
        "and discontinuing metformin when eGFR falls below 30 mL/min/1.73 m2.\n\n"
        "General background paragraph about epidemiology of kidney disease without dosing specifics."
    )
    assert len(_split_chunks(raw_text)) >= 1

    pdf_url = "https://kdigo.org/wp-content/uploads/2024/03/KDIGO-2024-CKD-Guideline.pdf"
    search_tool = KDIGOGuidelineTool({"name": "KDIGO_search_guideline", "fields": {"operation": "search"}})
    with patch("tooluniverse.kdigo_guideline_tool._load_guideline_index", return_value=fake_guides), patch(
        "tooluniverse.kdigo_guideline_tool._find_best_pdf_on_page",
        return_value=(pdf_url, [pdf_url]),
    ), patch(
        "tooluniverse.kdigo_guideline_tool._fetch_pdf_text",
        return_value=(raw_text, 10),
    ):
        found = search_tool.run({"topic": "ckd", "query": "metformin eGFR 30", "max_passages": 3})

    assert found["matched_passages"] >= 1
    assert "metformin" in found["summary_text"].lower()
    assert "[KDIGO guideline:" in found["summary_text"]
