"""Answers that were shortened now say so, and a failed fetch is not silence."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse import clinical_society_tools
from tooluniverse.compound_disease_tool import CompoundDiseaseProfileTool

pytestmark = pytest.mark.unit

_DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"


def _article(chars):
    return (
        f"<pmc-articleset><article><front/><body><p>{'x' * chars}</p></body>"
        "</article></pmc-articleset>"
    ).encode()


@pytest.mark.parametrize("chars, truncated", [(12000, True), (120, False)])
def test_a_shortened_full_text_says_how_long_it_really_is(chars, truncated):
    response = MagicMock(status_code=200, content=_article(chars))
    with patch.object(clinical_society_tools.requests, "get", return_value=response):
        snippet, total, error, _ = clinical_society_tools._pmc_full_text("PMC1", 6000)
    assert error is None
    assert total == chars
    assert (len(snippet) < total) is truncated


def test_a_refused_full_text_request_is_reported_not_swallowed():
    """A 429 used to leave full_text_snippet null, like an article with no text."""
    calls = []

    def get(url, params=None, timeout=None):
        calls.append(url)
        response = requests.Response()
        response.status_code = 429
        return response

    with patch.object(clinical_society_tools.requests, "get", get):
        with patch.object(clinical_society_tools.time, "sleep"):
            snippet, total, error, _ = clinical_society_tools._pmc_full_text(
                "PMC1", 6000
            )
    assert snippet is None and total == 0
    assert "429" in error
    assert len(calls) == 2  # one retry, because the service answers 429 under load


def test_an_unreachable_full_text_service_is_reported():
    with patch.object(
        clinical_society_tools.requests, "get", side_effect=OSError("no route")
    ):
        with patch.object(clinical_society_tools.time, "sleep"):
            snippet, _, error, _ = clinical_society_tools._pmc_full_text("PMC1", 100)
    assert snippet is None
    assert "no route" in error


def _profile_tool():
    config = {
        t["name"]: t
        for t in json.loads((_DATA / "compound_disease_tools.json").read_text())
    }["gather_disease_profile"]
    return CompoundDiseaseProfileTool(config)


def test_the_cut_lists_of_a_disease_profile_report_their_totals():
    tool = _profile_tool()
    omim = tool._parse_omim(
        {"data": {"results": [{"mim_number": i} for i in range(9)]}}
    )
    assert (len(omim["entries"]), omim["entries_total"]) == (5, 9)
    assert omim["entries_truncated"] is True

    genes = [{"gene_symbol": f"G{i}", "score": 0.5} for i in range(31)]
    disgenet = tool._parse_disgenet({"data": {"results": genes}})
    assert (len(disgenet["associated_genes"]), disgenet["associated_genes_total"]) == (
        20,
        31,
    )

    ols = tool._parse_ols({"terms": [{"label": f"t{i}"} for i in range(7)]})
    assert (len(ols["terms"]), ols["terms_total"]) == (5, 7)
    assert ols["terms_truncated"] is True

    profile = tool._build_profile("x", {"disgenet": disgenet})
    assert len(profile["top_genes"]) == 10
    assert profile["top_genes_of"] == 31


def test_a_complete_list_is_not_marked_truncated():
    tool = _profile_tool()
    ols = tool._parse_ols({"terms": [{"label": "t"}]})
    assert ols["terms_total"] == 1
    assert "terms_truncated" not in ols


def test_inspirehep_asks_for_a_field_list_by_default():
    """A record with its author list is about 2 MB; the default fields are 2.5 KB."""
    config = {
        t["name"]: t for t in json.loads((_DATA / "inspirehep_tools.json").read_text())
    }["InspireHEP_search_papers"]
    default = config["parameter"]["properties"]["fields"]["default"]
    assert "titles" in default and "citation_count" in default
    assert "authors" not in default.split(",")
    assert "references" not in default.split(",")
