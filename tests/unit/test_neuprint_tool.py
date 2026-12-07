"""neuPrint connectome tools.

The two token-gated operations (find_neurons, get_connectivity) cannot be
live-called here because ToolUniverse holds no neuPrint token, so their HTTP
is faked: a canned ``{columns, data}`` Cypher result from neuprint.janelia.org.
The tests assert the Bearer token is sent and the result is parsed into rows.
"""

import json
from pathlib import Path

import pytest

from tooluniverse import neuprint_tool as N

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CONFIGS = {
    c["name"]: c
    for c in json.loads(
        (ROOT / "src" / "tooluniverse" / "data" / "neuprint_tools.json").read_text()
    )
}


class _Response:
    def __init__(self, body, status=200):
        self.body, self.status_code = body, status

    def json(self):
        return self.body


def _tool(name):
    return N.NeuPrintTool(CONFIGS[name])


def test_find_neurons_sends_bearer_and_parses(monkeypatch):
    """Bearer token is sent and the Cypher result is parsed into rows."""
    monkeypatch.setenv("NEUPRINT_TOKEN", "secret-token-123")
    captured = {}

    def fake_post(url, json=None, timeout=None, headers=None):
        captured["url"] = url
        captured["headers"] = headers
        captured["cypher"] = json["cypher"]
        captured["dataset"] = json["dataset"]
        return _Response(
            {
                "columns": ["bodyId", "type", "instance", "status", "pre", "post"],
                "data": [
                    [1700946756, "EPG", "EPG(PB08)_R1", "Traced", 321, 450],
                    [1660946751, "EPG", "EPG(PB08)_R2", "Traced", 300, 410],
                ],
            }
        )

    monkeypatch.setattr(N.requests, "post", fake_post)
    result = _tool("NeuPrint_find_neurons").run(
        {"dataset": "hemibrain:v1.2.1", "type": "EPG", "limit": 10}
    )

    assert result["status"] == "success"
    assert captured["headers"]["Authorization"] == "Bearer secret-token-123"
    assert captured["url"].endswith("/custom/custom")
    assert captured["dataset"] == "hemibrain:v1.2.1"
    assert "n.type = 'EPG'" in captured["cypher"]
    assert result["data"][0] == {
        "bodyId": 1700946756,
        "type": "EPG",
        "instance": "EPG(PB08)_R1",
        "status": "Traced",
        "pre": 321,
        "post": 450,
    }
    assert result["metadata"]["returned"] == 2


def test_get_connectivity_both_directions(monkeypatch):
    """direction='both' issues upstream and downstream queries, both authed."""
    monkeypatch.setenv("NEUPRINT_TOKEN", "secret-token-123")
    cyphers = []

    def fake_post(url, json=None, timeout=None, headers=None):
        assert headers["Authorization"] == "Bearer secret-token-123"
        cyphers.append(json["cypher"])
        return _Response(
            {
                "columns": ["partnerId", "type", "instance", "weight"],
                "data": [[5813021736, "PEN_a", "PEN_a(PB06)_L", 42]],
            }
        )

    monkeypatch.setattr(N.requests, "post", fake_post)
    result = _tool("NeuPrint_get_connectivity").run(
        {"dataset": "hemibrain:v1.2.1", "body_id": 1700946756, "direction": "both"}
    )

    assert result["status"] == "success"
    assert result["data"]["body_id"] == 1700946756
    assert "downstream" in result["data"] and "upstream" in result["data"]
    assert result["data"]["downstream"][0]["weight"] == 42
    # Two queries issued: one per direction.
    assert len(cyphers) == 2
    assert any("-[w:ConnectsTo]->(m:Neuron)" in c for c in cyphers)
    assert any("(m:Neuron)-[w:ConnectsTo]->" in c for c in cyphers)


def test_token_gated_op_without_token_returns_error(monkeypatch):
    """Without a token the op errors naming NEUPRINT_TOKEN and makes no HTTP call."""
    monkeypatch.delenv("NEUPRINT_TOKEN", raising=False)

    def fail_post(*args, **kwargs):  # must never be reached
        raise AssertionError("no HTTP call should be made without a token")

    monkeypatch.setattr(N.requests, "post", fail_post)
    result = _tool("NeuPrint_find_neurons").run(
        {"dataset": "hemibrain:v1.2.1", "type": "EPG"}
    )
    assert result["status"] == "error"
    assert "NEUPRINT_TOKEN" in result["error"]


def test_find_neurons_requires_a_filter(monkeypatch):
    """find_neurons needs at least one of type/name/status."""
    monkeypatch.setenv("NEUPRINT_TOKEN", "secret-token-123")
    result = _tool("NeuPrint_find_neurons").run({"dataset": "hemibrain:v1.2.1"})
    assert result["status"] == "error"
    assert "type" in result["error"]


def test_get_connectivity_rejects_non_integer_body_id(monkeypatch):
    """A non-integer body_id is rejected with an error."""
    monkeypatch.setenv("NEUPRINT_TOKEN", "secret-token-123")
    result = _tool("NeuPrint_get_connectivity").run(
        {"dataset": "hemibrain:v1.2.1", "body_id": "not-a-number"}
    )
    assert result["status"] == "error"
    assert "body_id" in result["error"]
