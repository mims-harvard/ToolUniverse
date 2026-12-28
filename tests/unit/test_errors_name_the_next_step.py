"""An error that cannot be acted on is a dead end: these four now say what to try.

Each case was measured against the live service on 2026-12-28 and the answer it
used to give is quoted beside the test that replaces it.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.base_tool import BaseTool
from tooluniverse.oncokb_tool import OncoKBTool
from tooluniverse.pubchem_tool import PubChemRESTTool

pytestmark = pytest.mark.unit


# --------------------------------------------------------------------------
# A value the schema's `pattern` refuses: say what the right kind of value is.
# NCBIDatasets_get_orthologs({"gene_id": "BRCA1"}) answered only
# "Parameter validation failed for 'gene_id': 'BRCA1' does not match
# '^[1-9][0-9]*$'" -- 1,369 characters that never say the parameter is an NCBI
# Gene id, nor which tool turns a symbol into one.
# --------------------------------------------------------------------------


def _patterned_tool(description):
    return BaseTool(
        {
            "name": "Demo_get_orthologs",
            "description": description,
            "parameter": {
                "type": "object",
                "properties": {
                    "gene_id": {
                        "type": "string",
                        "pattern": "^[1-9][0-9]*$",
                        "description": "NCBI Gene ID (numeric). Examples: '7157' (TP53).",
                    }
                },
                "required": ["gene_id"],
            },
        }
    )


def test_a_pattern_refusal_says_what_the_parameter_is():
    tool = _patterned_tool("Get orthologs for an NCBI Gene ID.")
    message = str(tool.validate_parameters({"gene_id": "BRCA1"}))
    assert "does not match" in message
    assert "gene_id: NCBI Gene ID (numeric). Examples: '7157' (TP53)." in message


def test_a_pattern_refusal_names_the_tool_that_resolves_the_id():
    tool = _patterned_tool(
        "Get orthologs for an NCBI Gene ID. Use Demo_get_gene_by_symbol to turn "
        "a gene symbol into the NCBI Gene id this tool needs."
    )
    assert "Demo_get_gene_by_symbol" in str(
        tool.validate_parameters({"gene_id": "BRCA1"})
    )


def test_a_valid_value_is_still_accepted():
    tool = _patterned_tool("Get orthologs for an NCBI Gene ID.")
    assert tool.validate_parameters({"gene_id": "7157"}) is None


def test_suggest_named_tools_count_as_finders():
    """NCBIDatasets_suggest_taxonomy resolves an id as plainly as a *_search_* tool."""
    tool = BaseTool(
        {
            "name": "Demo_get_taxonomy",
            "description": (
                "Get taxonomy by tax id. Use Demo_suggest_taxonomy to turn an "
                "organism name into the taxonomy id this tool needs."
            ),
            "parameter": {
                "type": "object",
                "properties": {
                    "tax_id": {"type": "integer", "description": "NCBI Taxonomy ID."}
                },
                "required": ["tax_id"],
            },
        }
    )
    assert "Demo_suggest_taxonomy" in str(tool.validate_parameters({}))


# --------------------------------------------------------------------------
# PubChem: a name it does not know answered "No CID found" and nothing else.
# --------------------------------------------------------------------------


def _pubchem_404(url):
    response = MagicMock()
    response.status_code = 404
    response.url = url
    response.text = "No CID found"
    response.json.return_value = {"Fault": {"Message": "No CID found"}}
    return response


def test_an_unknown_compound_name_says_what_to_try_next():
    detail = PubChemRESTTool._failure(
        _pubchem_404(
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/ibuprofin/cids/JSON"
        )
    )["detail"]
    assert "No CID found" in detail
    assert "check the spelling" in detail
    assert "PubChem_get_CID_by_SMILES" in detail


def test_a_failure_that_is_not_a_name_lookup_is_left_alone():
    """A 404 on another namespace, and any non-404, must not gain the hint."""
    by_cid = _pubchem_404(
        "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/0/property/X/JSON"
    )
    assert "spelling" not in PubChemRESTTool._failure(by_cid)["detail"]

    server_error = _pubchem_404(
        "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/aspirin/cids/JSON"
    )
    server_error.status_code = 503
    server_error.json.return_value = {"Fault": {"Message": "Server too busy"}}
    assert "spelling" not in PubChemRESTTool._failure(server_error)["detail"]


# --------------------------------------------------------------------------
# OncoKB: without a token the tools asked demo.oncokb.org, which has answered
# HTTP 503 to every request including its home page, so every OncoKB_* tool
# returned {"status": "error", "error": "HTTP error: 503"}.
# --------------------------------------------------------------------------


def _oncokb(token=""):
    tool = OncoKBTool({"name": "OncoKB_get_levels", "parameter": {}})
    tool.credential = lambda name: token  # type: ignore[method-assign]
    return tool


def test_oncokb_without_a_token_names_the_token_and_not_a_status_code():
    with patch("tooluniverse.oncokb_tool.requests.get") as get:
        result = _oncokb()._make_request("levels", {})
    assert get.call_count == 0, "a request that cannot succeed should not be made"
    assert result["ok"] is False
    assert "ONCOKB_API_TOKEN" in result["error"]
    assert "oncokb.org/apiAccess" in result["error"]
    assert "503" not in result["error"]


def test_oncokb_never_asks_the_retired_demo_host():
    assert "demo.oncokb.org" not in _oncokb().base_url
    assert "demo.oncokb.org" not in _oncokb("tok").base_url
    with patch("tooluniverse.oncokb_tool.requests.get") as get:
        get.return_value = MagicMock(
            raise_for_status=MagicMock(), json=MagicMock(return_value={})
        )
        _oncokb("tok")._make_request("levels", {})
    assert "demo.oncokb.org" not in get.call_args[0][0]


# --------------------------------------------------------------------------
# Europe PMC: a PMID with no PMC copy said only that it might not be there.
# --------------------------------------------------------------------------


def test_a_pmid_with_no_pmc_copy_names_where_the_article_can_be_read():
    from tooluniverse.europe_pmc_tool import EuropePMCStructuredFullTextTool

    tool = EuropePMCStructuredFullTextTool({"name": "EuropePMC_get_full_text", "parameter": {}})
    with patch.object(tool, "_resolve_pmid_to_pmcid", return_value=None):
        result = tool.run({"pmid": "27633186"})
    assert result["status"] == "error"
    assert "Could not resolve PMID 27633186" in result["error"]
    assert "PubMed_get_article" in result["error"]
    assert "Unpaywall_get_full_text_url" in result["error"]
