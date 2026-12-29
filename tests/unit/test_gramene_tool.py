"""Mocked unit tests for GrameneTool (no network)."""

from unittest.mock import patch, MagicMock

import pytest

from tooluniverse.gramene_tool import GrameneTool

pytestmark = pytest.mark.unit


def _mock_response(status_code=200, json_data=None, content_type="application/json"):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {"content-type": content_type}
    resp.url = "https://data.gramene.org/v70/genes"
    resp.json.return_value = json_data if json_data is not None else []
    resp.text = "" if json_data is not None else "<!doctype html>"
    return resp


def _tool(operation):
    return GrameneTool(
        {"name": f"Gramene_{operation}", "fields": {"operation": operation}}
    )


def test_search_genes_success():
    """Gene search reads the Solr core and forwards the taxon as a filter."""
    tool = _tool("search_genes")
    search_payload = {
        "response": {
            "numFound": 13,
            "docs": [{"id": "Os06g0133000", "name": "WX1"}],
        }
    }
    gene_payload = [{"_id": "Os06g0133000", "name": "WX1", "taxon_id": 39947001}]
    responses = [
        _mock_response(json_data=search_payload),
        _mock_response(json_data=gene_payload),
    ]
    with patch.object(tool.session, "get", side_effect=responses) as g:
        out = tool.run({"query": "waxy", "taxon_id": 39947})
    assert out["status"] == "success"
    assert out["count"] == 1
    assert out["total"] == 13
    assert out["data"][0]["name"] == "WX1"
    first_params = g.call_args_list[0].kwargs["params"]
    assert first_params["q"] == "waxy"
    # Release 70 numbers assemblies inside a species, so an NCBI taxon id is
    # widened to that species' block rather than sent as an equality.
    assert first_params["fq"] == "taxon_id:[39947000 TO 39947999]"


def test_search_genes_missing_query():
    """Missing query yields an error dict."""
    tool = _tool("search_genes")
    out = tool.run({})
    assert out["status"] == "error"
    assert "query" in out["error"]


def test_search_species_lists_the_releases_genomes():
    """An empty species query lists every genome in the release."""
    tool = _tool("search_species")
    with patch.object(
        tool.session,
        "get",
        return_value=_mock_response(json_data=[{"_id": 4530, "name": "Oryza sativa"}]),
    ) as g:
        out = tool.run({})
    assert out["status"] == "success"
    assert out["total"] == 1
    # Release 70's taxonomy endpoint no longer answers `q`; `subset=gramene`
    # is what returns the genomes Gramene carries.
    assert g.call_args.kwargs["params"]["subset"] == "gramene"


def test_search_pathways_success():
    """Pathway search returns Plant Reactome records."""
    tool = _tool("search_pathways")
    payload = [{"_id": 1119570, "name": "Cytosolic glycolysis", "type": "Pathway"}]
    with patch.object(
        tool.session, "get", return_value=_mock_response(json_data=payload)
    ):
        out = tool.run({"query": "glycolysis"})
    assert out["status"] == "success"
    assert out["data"][0]["type"] == "Pathway"
    assert out["total"] == 1


def test_rows_clamped():
    """rows is clamped to this wrapper's 500-row page."""
    tool = _tool("search_genes")
    with patch.object(
        tool.session, "get", return_value=_mock_response(json_data=[])
    ) as g:
        tool.run({"query": "x", "rows": 99999})
    assert g.call_args.kwargs["params"]["rows"] == 500


def test_http_error_returns_error_dict():
    """Non-200 HTTP returns an error dict, not an exception."""
    tool = _tool("search_genes")
    with patch.object(
        tool.session, "get", return_value=_mock_response(status_code=500)
    ):
        out = tool.run({"query": "x"})
    assert out["status"] == "error"
    assert "500" in out["error"]


def test_html_body_returns_error_dict():
    """An HTML (non-JSON) body returns an error dict."""
    tool = _tool("search_genes")
    resp = _mock_response(content_type="text/html")
    resp.json.side_effect = ValueError("not json")
    with patch.object(tool.session, "get", return_value=resp):
        out = tool.run({"query": "x"})
    assert out["status"] == "error"
    assert "HTML" in out["error"]


def test_json_under_a_text_plain_label_is_parsed():
    """Solr answers /search with JSON labelled text/plain."""
    tool = _tool("search_genes")
    resp = _mock_response(
        json_data={"response": {"numFound": 0, "docs": []}},
        content_type="text/plain;charset=utf-8",
    )
    with patch.object(tool.session, "get", return_value=resp):
        out = tool.run({"query": "x"})
    assert out["status"] == "success"
    assert out["total"] == 0


def test_unknown_operation():
    """An unknown operation returns an error dict."""
    tool = GrameneTool({"name": "x", "fields": {"operation": "bogus"}})
    out = tool.run({"query": "x"})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]
