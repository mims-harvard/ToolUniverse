"""A neuPrint page must say that the connectome holds more than it shows.

find_neurons and get_connectivity cut their Cypher with LIMIT and reported
only how many rows came back, so a page of exactly `limit` rows looked the
same whether or not more neurons matched -- and connectivity rows are the
strongest partners by synapse weight, so counting partners or summing weights
from a full page silently undercounts. The queries also cap limit at 500
without saying so. The HTTP layer is mocked; no token is used.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.neuprint_tool import NeuPrintTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = {
    item["name"]: item
    for item in json.loads(
        (ROOT / "src/tooluniverse/data/neuprint_tools.json").read_text()
    )
}


def _tool(name, monkeypatch):
    tool = NeuPrintTool(CONFIGS[name])
    monkeypatch.setattr(tool, "_token", lambda: "test-token")
    return tool


def _payload(columns, count):
    return {
        "columns": columns,
        "data": [[index] * len(columns) for index in range(count)],
    }


def _post(payload):
    response = Mock()
    response.status_code = 200
    response.json.return_value = payload
    return response


def test_find_neurons_says_more_neurons_match(monkeypatch):
    tool = _tool("NeuPrint_find_neurons", monkeypatch)
    sent = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        sent["cypher"] = json["cypher"]
        # One row more than the page: the service has more to give.
        return _post(_payload(["bodyId", "type", "instance", "status"], 4))

    with patch("tooluniverse.neuprint_tool.requests.post", fake_post):
        result = tool.run({"dataset": "hemibrain:v1.2.1", "type": "EPG", "limit": 3})

    # The query has to over-fetch by one, or 'has_more' cannot be known.
    assert "LIMIT 4" in sent["cypher"]
    assert len(result["data"]) == 3
    assert result["metadata"]["returned"] == 3
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["result_set_complete"] is False
    assert "raise limit" in result["metadata"]["note"]


def test_find_neurons_complete_page_is_marked_complete(monkeypatch):
    tool = _tool("NeuPrint_find_neurons", monkeypatch)
    with patch("tooluniverse.neuprint_tool.requests.post") as post:
        post.return_value = _post(_payload(["bodyId", "type"], 2))
        result = tool.run({"dataset": "hemibrain:v1.2.1", "type": "EPG", "limit": 3})

    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["result_set_complete"] is True


def test_connectivity_reports_truncation_per_direction(monkeypatch):
    tool = _tool("NeuPrint_get_connectivity", monkeypatch)
    with patch("tooluniverse.neuprint_tool.requests.post") as post:
        post.return_value = _post(
            _payload(["partnerId", "type", "instance", "weight"], 3)
        )
        result = tool.run(
            {"dataset": "hemibrain:v1.2.1", "body_id": 1700946756, "limit": 2}
        )

    assert len(result["data"]["downstream"]) == 2
    pages = result["metadata"]["pages"]
    assert pages["downstream"]["has_more"] is True
    assert "summing weights" in result["metadata"]["note"]


def test_a_limit_above_the_cap_is_disclosed(monkeypatch):
    tool = _tool("NeuPrint_find_neurons", monkeypatch)
    with patch("tooluniverse.neuprint_tool.requests.post") as post:
        post.return_value = _post(_payload(["bodyId"], 1))
        result = tool.run(
            {"dataset": "hemibrain:v1.2.1", "status": "Traced", "limit": 2000}
        )

    assert result["metadata"]["limit"] == 500
    assert result["metadata"]["limit_requested"] == 2000
    assert result["metadata"]["limit_capped_at"] == 500
