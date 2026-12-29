"""Unit tests for the NCBI Pathogen Detection AMR tools (mocked HTTP)."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.ncbi_pathogen_amr_tool import NCBIPathogenAMRTool

pytestmark = pytest.mark.unit


def _tool():
    return NCBIPathogenAMRTool(
        {
            "name": "ncbi_amr_test",
            "type": "NCBIPathogenAMRTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _response(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _ok(content, total):
    return {
        "success": True,
        "ngout": {"data": {"content": content, "totalCount": total}},
    }


def test_search_builds_ngram_clause_and_returns_records():
    """Search builds the field==[value] ngram clause and returns records."""
    payload = _ok(
        [{"element_symbol": "blaNDM-1"}, {"element_symbol": "blaNDM-1"}], 21665
    )
    with patch(
        "tooluniverse.ncbi_pathogen_amr_tool.requests.post",
        return_value=_response(payload),
    ) as post:
        result = _tool().run(
            {
                "operation": "search_amr_elements",
                "element_symbol": "blaNDM-1",
                "organism": "Klebsiella pneumoniae",
                "drug_class": "beta-lactam",
                "limit": 2,
            }
        )

    sent = post.call_args.kwargs["data"]
    assert sent["collection"] == "amr"
    assert sent["limit"] == 2
    # Field filters use the field==["value"] DSL; class is upper-cased, and the
    # symbol and organism go to the backend's case-insensitive twin fields,
    # because the case-sensitive ones answer a mis-cased value with zero rows.
    assert 'element_symbol_nocase==["blandm-1"]' in sent["q"]
    assert 'taxgroup_name_nocase==["klebsiella pneumoniae"]' in sent["q"]
    assert 'class==["BETA-LACTAM"]' in sent["q"]
    assert "from(amr)" in sent["q"]
    assert result["status"] == "success"
    assert result["total_count"] == 21665
    assert result["count"] == 2


def test_reference_lookup_uses_refgene_collection_and_free_text():
    """Reference lookup targets the refgene collection with free text."""
    payload = _ok([{"allele": "blaNDM-1"}], 1)
    with patch(
        "tooluniverse.ncbi_pathogen_amr_tool.requests.post",
        return_value=_response(payload),
    ) as post:
        result = _tool().run(
            {"operation": "reference_gene_lookup", "query": "colistin"}
        )

    sent = post.call_args.kwargs["data"]
    assert sent["collection"] == "refgene"
    assert 'q=="colistin"' in sent["q"]
    assert sent["limit"] == 20  # default
    assert result["status"] == "success"
    assert result["results"] == [{"allele": "blaNDM-1"}]


def test_no_filters_returns_error_without_calling_api():
    """Empty filters short-circuit to an error before any HTTP call."""
    with patch("tooluniverse.ncbi_pathogen_amr_tool.requests.post") as post:
        result = _tool().run({"operation": "search_amr_elements"})
    post.assert_not_called()
    assert result["status"] == "error"
    assert "at least one" in result["error"]


def test_unknown_operation_returns_error():
    """An unknown operation returns an error dict."""
    result = _tool().run({"operation": "bogus"})
    assert result["status"] == "error"
    assert "operation" in result["error"]


def test_user_quotes_are_stripped_from_dsl():
    """User-supplied quotes are stripped so the DSL cannot be broken."""
    payload = _ok([], 0)
    with patch(
        "tooluniverse.ncbi_pathogen_amr_tool.requests.post",
        return_value=_response(payload),
    ) as post:
        _tool().run(
            {"operation": "search_amr_elements", "element_symbol": 'bla") injected('}
        )
    sent = post.call_args.kwargs["data"]
    assert (
        '"'
        not in sent["q"]
        .split("matching(")[1]
        .replace('element_symbol_nocase==["', "")
        .split('"]')[0]
    )
    assert "injected" in sent["q"]  # sanitized content still present, quotes removed


def test_backend_failure_is_reported_as_error():
    """A backend success=false response becomes an error dict."""
    payload = {"success": False, "error": "boom"}
    with patch(
        "tooluniverse.ncbi_pathogen_amr_tool.requests.post",
        return_value=_response(payload),
    ):
        result = _tool().run(
            {"operation": "reference_gene_lookup", "allele": "blaKPC-2"}
        )
    assert result["status"] == "error"
    assert "boom" in result["error"]
