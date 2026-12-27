"""Mocked unit tests for GrameneTool (no network)."""

from unittest.mock import patch, MagicMock

import pytest

from tooluniverse.gramene_tool import GrameneTool

pytestmark = pytest.mark.unit


def _mock_response(status_code=200, json_data=None, content_type="application/json"):
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {"content-type": content_type}
    resp.url = "https://data.gramene.org/v62/genes"
    resp.json.return_value = json_data if json_data is not None else []
    resp.text = "" if json_data is not None else "<!doctype html>"
    return resp


def _tool(operation):
    return GrameneTool(
        {"name": f"Gramene_{operation}", "fields": {"operation": operation}}
    )


def test_search_genes_success():
    """Gene search returns parsed records and forwards taxon_id."""
    tool = _tool("search_genes")
    payload = [{"_id": "Os06g0133000", "name": "WX1", "taxon_id": 39947}]
    with patch.object(
        tool.session, "get", return_value=_mock_response(json_data=payload)
    ) as g:
        out = tool.run({"query": "waxy", "taxon_id": 39947})
    assert out["status"] == "success"
    assert out["count"] == 1
    assert out["data"][0]["name"] == "WX1"
    # taxon_id must be forwarded as a request param
    assert g.call_args.kwargs["params"]["taxon_id"] == 39947
    assert g.call_args.kwargs["params"]["q"] == "waxy"


def test_search_genes_missing_query():
    """Missing query yields an error dict."""
    tool = _tool("search_genes")
    out = tool.run({})
    assert out["status"] == "error"
    assert "query" in out["error"]


def test_search_species_defaults_to_wildcard():
    """Empty species query falls back to wildcard."""
    tool = _tool("search_species")
    with patch.object(
        tool.session, "get", return_value=_mock_response(json_data=[{"_id": 4530}])
    ) as g:
        out = tool.run({})
    assert out["status"] == "success"
    assert g.call_args.kwargs["params"]["q"] == "*"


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


def test_rows_clamped():
    """rows is clamped to the 200 maximum."""
    tool = _tool("search_genes")
    with patch.object(
        tool.session, "get", return_value=_mock_response(json_data=[])
    ) as g:
        tool.run({"query": "x", "rows": 99999})
    assert g.call_args.kwargs["params"]["rows"] == 200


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
    with patch.object(
        tool.session, "get", return_value=_mock_response(content_type="text/html")
    ):
        out = tool.run({"query": "x"})
    assert out["status"] == "error"
    assert "JSON" in out["error"]


def test_unknown_operation():
    """An unknown operation returns an error dict."""
    tool = GrameneTool({"name": "x", "fields": {"operation": "bogus"}})
    out = tool.run({"query": "x"})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]
