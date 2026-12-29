"""Mocked unit tests for the JensenLab DISEASES tools."""

from unittest.mock import patch

import pytest

from tooluniverse.jensenlab_diseases_tool import JensenLabDISEASESTool

pytestmark = pytest.mark.unit


def _make_tool(operation):
    return JensenLabDISEASESTool(
        {
            "name": f"JensenLabDISEASES_{operation}",
            "type": "JensenLabDISEASESTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


class _FakeResponse:
    def __init__(self, payload, status_code=200, is_json=True):
        self._payload = payload
        self.status_code = status_code
        self._is_json = is_json

    def json(self):
        if not self._is_json:
            raise ValueError("not json")
        return self._payload


def test_get_disease_genes_parses_textmining_payload():
    """Disease->genes hits /Textmining with -26/9606 types and lifts the id field."""
    payload = [
        {
            "ENSP00000284981": {
                "name": "APP",
                "evidence": "9.111698",
                "score": 4.0,
                "visible": True,
                "url": "http://api.jensenlab.org/Entity?id2=ENSP00000284981",
            }
        },
        True,
    ]
    tool = _make_tool("get_disease_genes")
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse(payload),
    ) as mock_get:
        result = tool.run(
            {"disease_id": "DOID:10652", "channel": "textmining", "limit": 5}
        )

    # Endpoint, type codes and format=json must be sent correctly.
    args, kwargs = mock_get.call_args
    assert args[0] == "https://api.jensenlab.org/Textmining"
    assert kwargs["params"]["type1"] == "-26"
    assert kwargs["params"]["id1"] == "DOID:10652"
    assert kwargs["params"]["type2"] == "9606"
    assert kwargs["params"]["format"] == "json"
    assert kwargs["timeout"] == 30

    assert result["status"] == "success"
    assert result["data"][0]["id"] == "ENSP00000284981"
    assert result["data"][0]["name"] == "APP"
    assert result["metadata"]["channel"] == "textmining"
    assert result["metadata"]["count"] == 1
    # The API's second value is true when MORE associations exist.
    assert result["metadata"]["complete"] is False


def test_get_gene_diseases_uses_knowledge_endpoint_and_swaps_types():
    """Gene->diseases hits /Knowledge, swaps the type codes, and preserves all fields."""
    payload = [
        {
            "DOID:0050177": {
                "name": "Monogenic disease",
                "source": "MedlinePlus",
                "evidence": "CURATED",
                "score": 5.0,
                "explicit": False,
            }
        },
        True,
    ]
    tool = _make_tool("get_gene_diseases")
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse(payload),
    ) as mock_get:
        result = tool.run({"protein_id": "ENSP00000269305", "channel": "knowledge"})

    args, kwargs = mock_get.call_args
    assert args[0] == "https://api.jensenlab.org/Knowledge"
    assert kwargs["params"]["type1"] == "9606"
    assert kwargs["params"]["type2"] == "-26"
    assert result["status"] == "success"
    # All upstream fields are preserved, not just a hand-picked subset.
    assert result["data"][0]["source"] == "MedlinePlus"
    assert result["data"][0]["explicit"] is False


def test_search_textmining_genes_sends_free_text_query():
    """Free-text search sends the query and type2=9606 to /Textmining."""
    payload = [
        {"ENSP00000384517": {"name": "ARNTL", "foreground": 246, "score": 5.58}},
        True,
    ]
    tool = _make_tool("search_textmining_genes")
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse(payload),
    ) as mock_get:
        result = tool.run({"query": "jetlag[tiab]", "limit": 3})

    args, kwargs = mock_get.call_args
    assert args[0] == "https://api.jensenlab.org/Textmining"
    assert kwargs["params"]["query"] == "jetlag[tiab]"
    assert kwargs["params"]["type2"] == "9606"
    assert result["status"] == "success"
    assert result["data"][0]["foreground"] == 246


def test_missing_required_argument_returns_error():
    """A missing required argument returns an error envelope, never raises."""
    tool = _make_tool("get_disease_genes")
    result = tool.run({})
    assert result["status"] == "error"
    assert "disease_id" in result["error"]


def test_unknown_channel_returns_error():
    """An unknown channel returns an error envelope."""
    tool = _make_tool("get_disease_genes")
    result = tool.run({"disease_id": "DOID:10652", "channel": "bogus"})
    assert result["status"] == "error"
    assert "channel" in result["error"].lower()


def test_empty_payload_is_success_with_empty_data():
    """An empty [{}, False] payload is a success with empty data: nothing more exists."""
    tool = _make_tool("get_disease_genes")
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse([{}, False]),
    ):
        result = tool.run({"disease_id": "DOID:NOPE"})
    assert result["status"] == "success"
    assert result["data"] == []
    assert result["metadata"]["complete"] is True


def test_http_error_returns_error_envelope():
    """A non-200 status returns an error envelope naming the code."""
    tool = _make_tool("get_disease_genes")
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse(None, status_code=500),
    ):
        result = tool.run({"disease_id": "DOID:10652"})
    assert result["status"] == "error"
    assert "500" in result["error"]


@pytest.mark.parametrize("payload", [None, {}, [], [{}], {"error": "maintenance"}])
def test_an_answer_of_another_shape_is_an_error_not_nothing_found(payload):
    tool = _make_tool("get_gene_diseases")
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse(payload),
    ):
        result = tool.run({"protein_id": "ENSP00000269305"})
    assert result["status"] == "error"
    assert "data" not in result


@pytest.mark.parametrize(
    "operation,arguments",
    [
        ("get_disease_genes", {"disease_id": "DOID:10652"}),
        ("get_gene_diseases", {"protein_id": "ENSP00000269305"}),
        ("search_textmining_genes", {"query": "jetlag[tiab]"}),
    ],
)
@pytest.mark.parametrize("more", [True, False])
def test_complete_is_the_opposite_of_the_apis_more_flag(operation, arguments, more):
    """DOID:10652: true with 3 of its genes, false with all 46 of experiments."""
    with patch(
        "tooluniverse.jensenlab_diseases_tool.requests.get",
        return_value=_FakeResponse([{"ENSP00000284981": {"name": "APP"}}, more]),
    ):
        result = _make_tool(operation).run(arguments)
    assert result["metadata"]["complete"] is (not more)
