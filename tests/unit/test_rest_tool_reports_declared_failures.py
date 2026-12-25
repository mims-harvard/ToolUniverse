"""A 200 whose own body says the request failed is a failure, not an answer.

WAQI answers HTTP 200 with {"status": "error", "data": "Invalid key"} for a token it rejects
(checked live on 2026-12-23), so a caller that reads only the HTTP status was handed
{"status": "success", "data": {"status": "error", "data": "Invalid key"}} -- a refusal wearing
the word success. api.census.gov is the other shape: without a key it redirects to its
missing_key.html page, and the HTML branch blamed the record ("may not exist").
"""

from unittest.mock import MagicMock

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

MISSING_KEY_PAGE = '<html style="font-size: 14px;"><head>    <title>Missing Key</title>'


def _response(status=200, json_body=None, text="", headers=None):
    response = MagicMock()
    response.status_code = status
    response.headers = headers or {}
    response.text = text
    if json_body is None:
        response.json.side_effect = ValueError("not json")
    else:
        response.json.return_value = json_body
    return response


def _tool(fields=None):
    return BaseRESTTool(
        {
            "name": "Probe_tool",
            "type": "BaseRESTTool",
            "fields": {"endpoint": "https://example.org/api/things", **(fields or {})},
            "parameter": {"type": "object", "properties": {}},
        }
    )


@pytest.mark.parametrize(
    "body,expected",
    [
        ({"status": "error", "data": "Invalid key"}, "Invalid key"),
        ({"status": "error", "data": "Unknown station"}, "Unknown station"),
        ({"status": "ERROR", "message": "quota exceeded"}, "quota exceeded"),
        ({"status": "fail", "error": "bad request"}, "bad request"),
        ({"status": "failure", "detail": "not permitted"}, "not permitted"),
        ({"status": "error", "errors": ["one", "two"]}, "one"),
        ({"status": "error"}, "error"),
    ],
)
def test_a_body_that_declares_failure_is_an_error(body, expected):
    result = _tool()._process_response(
        _response(json_body=body), "https://example.org/x"
    )
    assert result["status"] == "error"
    assert expected in result["error"]
    assert result["data"] == body, "the provider's own answer is still there to read"


@pytest.mark.parametrize(
    "body",
    [
        {"status": "ok", "data": {"aqi": 41}},
        {"status": "success", "data": []},
        # A record of its own with a status field, or an errors count, is not a failed request.
        {"status": "active", "data": {"trial": "NCT1"}},
        {"results": [{"status": "error"}]},
        {"status": "ok", "data": {"status": "error"}},
        {"error_count": 3, "data": [1]},
        {"status": None, "data": {"x": 1}},
        {"status": "errored_runs", "data": {"n": 2}},
    ],
)
def test_an_answer_stays_an_answer(body):
    assert (
        _tool()._process_response(_response(json_body=body), "https://example.org/x")[
            "status"
        ]
        == "success"
    )


def test_a_list_answer_is_never_read_as_a_status():
    result = _tool()._process_response(
        _response(json_body=[{"status": "error"}]), "https://example.org/x"
    )
    assert result["status"] == "success"
    assert result["count"] == 1


def test_a_sign_up_page_names_the_key_this_tool_sends(monkeypatch):
    tool = _tool({"auth_param": {"env_var": "CENSUS_API_KEY", "param": "key"}})
    monkeypatch.setattr(tool, "credential", lambda name, default=None: "")
    result = tool._process_response(
        _response(text=MISSING_KEY_PAGE, headers={"content-type": "text/html"}),
        "https://api.census.gov/data/2022/acs/acs5?get=NAME",
    )
    assert result["status"] == "error"
    assert "CENSUS_API_KEY" in result["error"] and "'key'" in result["error"]
    assert "may not exist" not in result["error"], (
        "the record is fine; the key is missing"
    )


def test_with_a_key_set_the_page_is_not_blamed_on_it(monkeypatch):
    tool = _tool({"auth_param": {"env_var": "CENSUS_API_KEY", "param": "key"}})
    monkeypatch.setattr(tool, "credential", lambda name, default=None: "a-real-key")
    result = tool._process_response(
        _response(text=MISSING_KEY_PAGE, headers={"content-type": "text/html"}),
        "https://api.census.gov/data/x",
    )
    assert "CENSUS_API_KEY" not in result["error"]
    assert "may not exist" in result["error"]


def test_a_tool_without_a_key_parameter_is_unchanged(monkeypatch):
    result = _tool()._process_response(
        _response(
            text="<html><body>404</body></html>", headers={"content-type": "text/html"}
        ),
        "https://example.org/x",
    )
    assert "may not exist" in result["error"]


def test_the_key_never_appears_in_the_reported_address():
    result = _tool()._process_response(
        _response(json_body={"status": "error", "data": "Invalid key"}),
        "https://api.waqi.info/feed/shanghai/?token=secret-token-value",
    )
    assert "secret-token-value" not in result["url"]
