"""Unit tests for IDSAGuidelineTool, progressive query fallback, and PMC passage ranking."""

from unittest.mock import MagicMock, patch

from tooluniverse.clinical_society_tools import (
    ADAStandardsTool,
    AHAACCGuidelineTool,
    IDSAGuidelineTool,
    _eutils_get,
    _fetch_pmc_passages,
    _reduced_query_candidates,
    _search_and_fetch_with_fallback,
)


def test_reduced_query_candidates_strips_filler_and_keeps_min_two_tokens():
    cands = _reduced_query_candidates(
        "prosthetic joint infection empirical treatment guidelines levofloxacin monotherapy MRSA coverage rifampin"
    )
    assert cands
    assert all(len(c.split()) >= 2 for c in cands)
    assert any("prosthetic joint infection" in c.lower() for c in cands)
    assert _reduced_query_candidates("single") == []


def test_search_and_fetch_with_fallback_uses_reduced_query_on_zero_hits():
    seen = []

    def fake_search_and_fetch(query, limit=5, sort="relevance"):
        seen.append(query)
        if len(seen) == 1:
            return []
        return [{"pmid": "32191793", "title": "Vancomycin Consensus Guideline"}]

    with patch("tooluniverse.clinical_society_tools._search_and_fetch", side_effect=fake_search_and_fetch), patch(
        "tooluniverse.clinical_society_tools._rate_limit"
    ):
        results, matched_q, fb_used, fb_note = _search_and_fetch_with_fallback(
            '"IDSA"[Title]',
            "vancomycin therapeutic monitoring empirical dosing guidelines AUC trough",
            limit=3,
        )

    assert len(results) == 1
    assert fb_used is True
    assert matched_q != "vancomycin therapeutic monitoring empirical dosing guidelines AUC trough"
    assert fb_note and matched_q in fb_note


def test_eutils_get_retries_on_429_then_succeeds():
    resp_429 = MagicMock(status_code=429)
    resp_ok = MagicMock(status_code=200)
    resp_ok.raise_for_status.return_value = None

    with patch("tooluniverse.clinical_society_tools.requests.get", side_effect=[resp_429, resp_ok]), patch(
        "tooluniverse.clinical_society_tools._rate_limit"
    ), patch("tooluniverse.clinical_society_tools.time.sleep"):
        resp = _eutils_get("https://example.org/esearch.fcgi", retries=2)

    assert resp.status_code == 200


def test_fetch_pmc_passages_ranks_by_query_and_tags_chunks():
    bioc_payload = {
        "documents": [
            {
                "passages": [
                    {"text": "Introduction background text without target keywords.", "infons": {"section_type": "INTRO"}},
                    {
                        "text": "We recommend targeting an AUC/MIC ratio of 400 to 600 for serious MRSA infections.",
                        "infons": {"section_type": "RESULTS"},
                    },
                    {"text": "References entry should be ignored.", "infons": {"section_type": "REF", "type": "ref"}},
                ]
            }
        ]
    }
    resp = MagicMock(status_code=200)
    resp.json.return_value = bioc_payload

    with patch("tooluniverse.clinical_society_tools.requests.get", return_value=resp):
        snippet = _fetch_pmc_passages("PMC12345", query="AUC MRSA target", max_chars=2000, header="[IDSA guideline: Test]")

    assert snippet is not None
    assert snippet.startswith("[IDSA guideline: Test] We recommend targeting an AUC/MIC ratio")
    assert "References entry" not in snippet


def test_idsa_search_and_get_guideline_by_pmid():
    search_tool = IDSAGuidelineTool({"name": "IDSA_search_guidelines", "fields": {"operation": "search"}})
    get_tool = IDSAGuidelineTool({"name": "IDSA_get_guideline", "fields": {"operation": "get_guideline"}})

    with patch(
        "tooluniverse.clinical_society_tools._search_and_fetch_with_fallback",
        return_value=([{"pmid": "32191793", "title": "Vancomycin Guideline"}], "vancomycin AUC", False, None),
    ):
        res = search_tool.run({"query": "vancomycin AUC", "limit": 3})
    assert res["source"] == "Infectious Diseases Society of America (IDSA)"
    assert res["fallback_used"] is False
    assert len(res["guidelines"]) == 1

    fake_summary = {
        "32191793": {
            "title": "Therapeutic monitoring of vancomycin",
            "source": "Am J Health Syst Pharm",
            "pubdate": "2020 May",
            "articleids": [{"idtype": "pmc", "value": "PMC7449439"}],
        }
    }
    with patch("tooluniverse.clinical_society_tools._pubmed_summaries", return_value=fake_summary), patch(
        "tooluniverse.clinical_society_tools._pubmed_abstracts", return_value={"32191793": "Abstract text."}
    ), patch("tooluniverse.clinical_society_tools._fetch_pmc_passages", return_value="[IDSA] AUC 400-600"), patch(
        "tooluniverse.clinical_society_tools._rate_limit"
    ):
        detail = get_tool.run({"pmid": "32191793", "query": "AUC"})

    assert detail["is_open_access"] is True
    assert detail["full_text_snippet"] == "[IDSA] AUC 400-600"


def test_ada_and_aha_preserve_upstream_fields_on_fallback():
    ada = ADAStandardsTool({"name": "ADA_search_standards", "fields": {"operation": "search"}})
    aha = AHAACCGuidelineTool({"name": "AHA_ACC_search_guidelines", "fields": {"operation": "search"}})
    sample = [{"pmid": "1", "title": "T", "authors": ["A"], "publication_types": ["Practice Guideline"]}]

    with patch(
        "tooluniverse.clinical_society_tools._search_and_fetch_with_fallback",
        return_value=(sample, "heart failure", True, "Fallback note"),
    ):
        out_ada = ada.run({"query": "very long query terms"})
        out_aha = aha.run({"query": "very long query terms"})

    assert out_ada[0]["authors"] == ["A"]
    assert out_ada[0]["fallback_note"] == "Fallback note"
    assert out_aha[0]["publication_types"] == ["Practice Guideline"]
