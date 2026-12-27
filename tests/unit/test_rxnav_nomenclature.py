"""RxNav nomenclature tools: fuzzy approximate match and spelling suggestions.

The payloads below are trimmed copies of live NLM RxNav responses for these
terms. All network calls are mocked; no request leaves the test.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest
import requests

from tooluniverse.rxnav_nomenclature_tool import RXNAV_BASE, RxNavNomenclatureTool

pytestmark = pytest.mark.unit

CONFIG = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "src/tooluniverse/data/rxnav_nomenclature_tools.json"
    ).read_text()
)
APPROX_ENTRY = next(t for t in CONFIG if t["name"] == "RxNav_approximate_match")
SPELL_ENTRY = next(t for t in CONFIG if t["name"] == "RxNav_spelling_suggestions")

# Live approximateTerm.json?term=ibruprofen response, trimmed.
APPROX_PAYLOAD = {
    "approximateGroup": {
        "inputTerm": None,
        "candidate": [
            {
                "rxcui": "5640",
                "rxaui": "10282384",
                "score": "8.11",
                "rank": "1",
                "name": "Ibuprofen",
                "source": "USP",
            },
            {
                "rxcui": "5640",
                "rxaui": "10326351",
                "score": "8.11",
                "rank": "1",
                "source": "GS",
            },
            {
                "rxcui": "5640",
                "rxaui": "12254458",
                "score": "8.11",
                "rank": "1",
                "name": "ibuprofen",
                "source": "RXNORM",
            },
        ],
    }
}
# Live spellingsuggestions.json?name=metformn response.
SPELL_PAYLOAD = {
    "suggestionGroup": {
        "name": None,
        "suggestionList": {"suggestion": ["metformin", "metformine"]},
    }
}
# Live spellingsuggestions.json with no confident correction (empty object).
SPELL_EMPTY_PAYLOAD = {"suggestionGroup": {"name": None, "suggestionList": {}}}


def _response(payload, status_code=200):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = payload
    resp.raise_for_status = MagicMock()
    return resp


def _tool(operation):
    return RxNavNomenclatureTool({"fields": {"operation": operation}})


def _run(operation, arguments, payload):
    tool = _tool(operation)
    with patch(
        "tooluniverse.rxnav_nomenclature_tool.requests.get",
        return_value=_response(payload),
    ) as mock:
        # The framework injects operation from fields; mimic that here.
        args = dict(arguments)
        args.setdefault("operation", operation)
        return tool.run(args), mock


def _valid(result, entry):
    jsonschema.validate(result, entry["return_schema"])
    return result


# --- config -----------------------------------------------------------------


def test_config_entries_route_to_their_operations():
    assert APPROX_ENTRY["type"] == "RxNavNomenclatureTool"
    assert APPROX_ENTRY["fields"]["operation"] == "approximate_match"
    assert "operation" not in APPROX_ENTRY["parameter"]["required"]
    assert SPELL_ENTRY["fields"]["operation"] == "spelling_suggestions"
    assert "operation" not in SPELL_ENTRY["parameter"]["required"]


# --- approximate_match -------------------------------------------------------


def test_approximate_match_returns_every_candidate_unmodified():
    result, mock = _run(
        "approximate_match", {"term": "ibruprofen", "max_entries": 4}, APPROX_PAYLOAD
    )
    data = _valid(result, APPROX_ENTRY)["data"]
    assert result["status"] == "success"
    assert data["term"] == "ibruprofen"
    assert data["candidate_count"] == 3
    # Nothing is dropped or re-shaped: the raw candidate list is returned.
    assert data["candidates"] == APPROX_PAYLOAD["approximateGroup"]["candidate"]
    url = mock.call_args.args[0]
    assert url == RXNAV_BASE + "/approximateTerm.json"
    assert mock.call_args.kwargs["params"] == {"term": "ibruprofen", "maxEntries": 4}


def test_approximate_match_omits_maxentries_when_not_given():
    _, mock = _run("approximate_match", {"term": "zocor"}, APPROX_PAYLOAD)
    assert mock.call_args.kwargs["params"] == {"term": "zocor"}


def test_approximate_match_empty_candidate_list_is_success_not_error():
    result, _ = _run(
        "approximate_match", {"term": "zzzz"}, {"approximateGroup": {"inputTerm": None}}
    )
    data = _valid(result, APPROX_ENTRY)["data"]
    assert result["status"] == "success"
    assert data["candidates"] == [] and data["candidate_count"] == 0


@pytest.mark.parametrize("value", [None, "", "   "])
def test_approximate_match_requires_a_term(value):
    tool = _tool("approximate_match")
    with patch("tooluniverse.rxnav_nomenclature_tool.requests.get") as mock:
        result = tool.run({"operation": "approximate_match", "term": value})
    assert result["status"] == "error"
    _valid(result, APPROX_ENTRY)
    mock.assert_not_called()


def test_approximate_match_rejects_non_integer_max_entries():
    tool = _tool("approximate_match")
    with patch("tooluniverse.rxnav_nomenclature_tool.requests.get") as mock:
        result = tool.run(
            {"operation": "approximate_match", "term": "x", "max_entries": "many"}
        )
    assert result["status"] == "error"
    mock.assert_not_called()


# --- spelling_suggestions ----------------------------------------------------


def test_spelling_suggestions_returns_the_suggestion_list():
    result, mock = _run("spelling_suggestions", {"name": "metformn"}, SPELL_PAYLOAD)
    data = _valid(result, SPELL_ENTRY)["data"]
    assert result["status"] == "success"
    assert data["name"] == "metformn"
    assert data["suggestions"] == ["metformin", "metformine"]
    assert data["suggestion_count"] == 2
    assert mock.call_args.args[0] == RXNAV_BASE + "/spellingsuggestions.json"
    assert mock.call_args.kwargs["params"] == {"name": "metformn"}


def test_spelling_suggestions_handles_empty_suggestion_object():
    result, _ = _run("spelling_suggestions", {"name": "asprin"}, SPELL_EMPTY_PAYLOAD)
    data = _valid(result, SPELL_ENTRY)["data"]
    assert result["status"] == "success"
    assert data["suggestions"] == [] and data["suggestion_count"] == 0


@pytest.mark.parametrize("value", [None, "", "   "])
def test_spelling_suggestions_requires_a_name(value):
    tool = _tool("spelling_suggestions")
    with patch("tooluniverse.rxnav_nomenclature_tool.requests.get") as mock:
        result = tool.run({"operation": "spelling_suggestions", "name": value})
    assert result["status"] == "error"
    _valid(result, SPELL_ENTRY)
    mock.assert_not_called()


# --- shared behaviour --------------------------------------------------------


def test_unknown_operation_is_an_error():
    """An unrecognized operation returns an error, not an exception."""
    tool = _tool("approximate_match")
    result = tool.run({"operation": "nonsense"})
    assert result["status"] == "error"


def test_missing_operation_is_an_error():
    """With no operation supplied the tool reports a clear error."""
    tool = _tool("approximate_match")
    result = tool.run({"term": "ibuprofen"})
    assert result["status"] == "error"


def test_network_failure_is_an_error_not_an_exception():
    """A connection failure is caught and returned as an error dict."""
    tool = _tool("approximate_match")
    with patch(
        "tooluniverse.rxnav_nomenclature_tool.requests.get",
        side_effect=requests.exceptions.ConnectionError("unreachable"),
    ):
        result = tool.run({"operation": "approximate_match", "term": "ibuprofen"})
    assert result["status"] == "error"
    assert "RxNav request failed" in result["error"]
    _valid(result, APPROX_ENTRY)


def test_http_error_is_reported_with_status_code():
    """An HTTP error surfaces its status code in the error message."""
    err = requests.exceptions.HTTPError()
    err.response = MagicMock(status_code=500)
    resp = MagicMock()
    resp.raise_for_status.side_effect = err
    tool = _tool("spelling_suggestions")
    with patch("tooluniverse.rxnav_nomenclature_tool.requests.get", return_value=resp):
        result = tool.run({"operation": "spelling_suggestions", "name": "x"})
    assert result["status"] == "error"
    assert "500" in result["error"]
