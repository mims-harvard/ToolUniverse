"""DepMap_search_genes finds any gene of the ~45,751-gene catalogue.

It once scanned the first 500 records only, then binary-searched the sorted
catalogue page by page. It now uses the API's own prefix filter on `symbol`,
and sends a request again when the API stalls.

DepMap_search_cell_lines/get_cell_line/get_cell_lines had a related but
distinct set of bugs, fixed and covered separately in
test_depmap_cell_line_lookup.py (Fix-R27A): those use the real
/search/models?q=... endpoint (discovered live) rather than a filter or a
binary search, and resolve tissue/cancer_type/gender/etc. via the JSON:API
`include` relationship graph.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.depmap_tool import DepMapTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return DepMapTool({"name": "depmap_test", "fields": {"operation": operation}})


def _resp(json_body, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    r.raise_for_status = MagicMock()
    return r


def _gene_item(symbol, gene_id="SIDGxxxxx"):
    return {
        "id": gene_id,
        "attributes": {"symbol": symbol, "name": None, "hgnc_id": None},
    }


def test_search_genes_asks_the_api_for_the_prefix():
    """One request, with the filter the API supports, instead of a page hunt."""
    tool = _tool("search_genes")
    asked = []

    def fake_get(url, params=None, **kwargs):
        asked.append((url, dict(params)))
        return _resp(
            {"meta": {"count": 2}, "data": [_gene_item("KRASP1"), _gene_item("KRAS")]}
        )

    with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
        result = tool.run({"query": "kras"})

    assert len(asked) == 1
    assert json.loads(asked[0][1]["filter"]) == [
        {"name": "symbol", "op": "ilike", "val": "kras%"}
    ]
    # Whole records also list every screen of the gene.
    assert "symbol" in asked[0][1]["fields[gene]"]
    genes = result["data"]["genes"]
    assert [g["symbol"] for g in genes] == ["KRAS", "KRASP1"]
    assert genes[0]["exact_match"] is True


def test_search_genes_escapes_like_wildcards():
    tool = _tool("search_genes")
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        return_value=_resp({"meta": {"count": 0}, "data": []}),
    ) as get:
        result = tool.run({"query": "C1_%"})
    value = json.loads(get.call_args.kwargs["params"]["filter"])[0]["val"]
    assert value == "C1\\_\\%%"
    assert result["data"]["genes"] == []
    assert result["data"]["count"] == 0


def test_prefix_search_reads_every_page_and_paginates():
    tool = _tool("search_genes")
    pages = {
        1: [_gene_item("C01"), _gene_item("C02"), _gene_item("C03")],
        2: [_gene_item("C04"), _gene_item("C05"), _gene_item("C06")],
    }

    def fake_get(url, params=None, **kwargs):
        return _resp({"meta": {"count": 6}, "data": pages[params["page[number]"]]})

    with patch("tooluniverse.depmap_tool.requests.get", side_effect=fake_get):
        result = tool.run({"query": "C", "limit": 2, "offset": 2})

    data = result["data"]
    assert data["total_genes"] == 6
    assert data["count"] == 2
    assert data["returned"] == 2
    assert data["has_more"] is True
    assert data["next_offset"] == 4
    assert [gene["symbol"] for gene in data["genes"]] == ["C03", "C04"]


@pytest.mark.parametrize(
    "stall", [requests.exceptions.ReadTimeout("stalled"), _resp({}, status_code=500)]
)
def test_a_stalled_request_is_sent_again(stall):
    tool = _tool("search_genes")
    good = _resp({"meta": {"count": 1}, "data": [_gene_item("KRAS")]})
    with patch(
        "tooluniverse.depmap_tool.requests.get", side_effect=[stall, stall, good]
    ) as get:
        result = tool.run({"query": "KRAS"})
    assert result["data"]["genes"][0]["symbol"] == "KRAS"
    # Given up before the 30 s the API takes to admit the stall.
    assert get.call_args_list[0].kwargs["timeout"] < 30


def test_a_service_that_stays_down_is_an_error():
    tool = _tool("search_genes")
    with patch(
        "tooluniverse.depmap_tool.requests.get",
        side_effect=requests.exceptions.ReadTimeout("stalled"),
    ) as get:
        result = tool.run({"query": "KRAS"})
    assert result["status"] == "error"
    assert get.call_count == 4
