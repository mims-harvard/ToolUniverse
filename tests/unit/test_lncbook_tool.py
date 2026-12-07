"""Mocked unit tests for the LncBook 2.0 lncRNA tool.

No network access: the LncBook JSON endpoints are stubbed so the tests pin the
request shape and the response normalization. Real-API behaviour is covered by
the tool's test_examples.
"""

from unittest.mock import patch, MagicMock

import pytest

from tooluniverse.lncbook_tool import LncBookTool

pytestmark = pytest.mark.unit


def _make_tool(operation):
    config = {
        "name": f"LncBook_{operation}",
        "type": "LncBookTool",
        "parameter": {
            "properties": {"operation": {"enum": [operation], "default": operation}},
            "required": [],
        },
    }
    return LncBookTool(config)


def _resp(payload):
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_search_entities_parses_categories():
    """Typeahead results are split into value/category/raw."""
    tool = _make_tool("search_entities")
    payload = {
        "results": [
            {"id": "HOTAIR|Gene ID", "text": "HOTAIR|Gene ID"},
            {"id": "HOTAIR:11|Transcript ID", "text": "HOTAIR:11|Transcript ID"},
        ]
    }
    with patch(
        "tooluniverse.lncbook_tool.requests.get", return_value=_resp(payload)
    ) as g:
        # operation omitted -> resolved from config enum
        result = tool.run({"query": "HOTAIR"})
    assert result["status"] == "success"
    assert result["count"] == 2
    assert result["data"][0] == {
        "value": "HOTAIR",
        "category": "Gene ID",
        "raw": "HOTAIR|Gene ID",
    }
    # typeahead endpoint queried via `type` param
    assert g.call_args.kwargs["params"] == {"type": "HOTAIR"}


def test_search_entities_requires_query():
    """Missing query is reported as an error dict."""
    tool = _make_tool("search_entities")
    result = tool.run({})
    assert result["status"] == "error"
    assert "query" in result["error"]


def test_get_lncrna_genes_returns_full_records():
    """Gene records are returned with no field dropped."""
    tool = _make_tool("get_lncrna_genes")
    payload = {
        "data": [
            {
                "geneid": "HSALNG0091318",
                "symbol": "HOTAIR",
                "chromosome": "chr12",
                "classification": "anti_sense",
                "trans_number": "18",
            }
        ]
    }
    with patch(
        "tooluniverse.lncbook_tool.requests.post", return_value=_resp(payload)
    ) as p:
        result = tool.run({"symbol": "HOTAIR"})
    assert result["status"] == "success"
    assert result["count"] == 1
    # no field dropped from the upstream record
    assert result["data"][0]["classification"] == "anti_sense"
    assert p.call_args.kwargs["params"]["symbol"] == "HOTAIR"


def test_get_lncrna_genes_requires_a_filter():
    """At least one filter is required."""
    tool = _make_tool("get_lncrna_genes")
    result = tool.run({})
    assert result["status"] == "error"
    assert "filter" in result["error"]


def test_resolve_transcript_id():
    """Transcript ID resolves to its parent gene."""
    tool = _make_tool("resolve_transcript_id")
    payload = [
        {
            "geneid": "HSALNG0091318",
            "symbol": "HOTAIR",
            "transcriptid": "HOTAIR:11",
            "source": "LNCipedia",
        }
    ]
    with patch(
        "tooluniverse.lncbook_tool.requests.post", return_value=_resp(payload)
    ) as p:
        result = tool.run({"transcript_id": "HOTAIR:11"})
    assert result["status"] == "success"
    assert result["data"][0]["geneid"] == "HSALNG0091318"
    assert p.call_args.kwargs["params"] == {"transcriptid": "HOTAIR:11"}


def test_resolve_transcript_id_requires_id():
    """Missing transcript_id is an error."""
    tool = _make_tool("resolve_transcript_id")
    result = tool.run({})
    assert result["status"] == "error"


def test_timeout_normalized_to_error():
    """A request timeout becomes an error dict, not an exception."""
    import requests

    tool = _make_tool("search_entities")
    with patch(
        "tooluniverse.lncbook_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        result = tool.run({"query": "HOTAIR"})
    assert result["status"] == "error"
    assert "timed out" in result["error"].lower()


def test_unknown_operation():
    """An unrecognized operation returns an error dict."""
    tool = _make_tool("search_entities")
    result = tool.run({"operation": "bogus"})
    assert result["status"] == "error"
