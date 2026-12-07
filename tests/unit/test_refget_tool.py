"""Unit tests for the GA4GH refget tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.refget_tool import RefgetTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return RefgetTool(
        {
            "name": f"Refget_{operation}",
            "type": "RefgetTool",
            "fields": {"operation": operation},
        }
    )


def _resp(status_code=200, json_body=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.text = text
    r.json.return_value = json_body
    r.raise_for_status.side_effect = None
    return r


def test_missing_operation():
    """run() without an operation returns an error dict."""
    out = RefgetTool({"name": "x", "type": "RefgetTool"}).run({})
    assert out["status"] == "error"
    assert "operation" in out["error"]


def test_unknown_operation():
    """An unrecognized operation returns an error dict."""
    out = _tool("get_metadata").run({"operation": "bogus"})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]


def test_missing_checksum():
    """A checksum-requiring op without checksum errors."""
    out = _tool("get_metadata").run({"operation": "get_metadata"})
    assert out["status"] == "error"
    assert "checksum" in out["error"]


def test_get_metadata_success():
    """get_metadata returns parsed metadata on 200."""
    meta = {"metadata": {"id": "abc", "md5": "abc", "length": 16569, "aliases": []}}
    with patch("tooluniverse.refget_tool.requests.get", return_value=_resp(200, meta)):
        out = _tool("get_metadata").run(
            {"operation": "get_metadata", "checksum": "abc"}
        )
    assert out["status"] == "success"
    assert out["data"]["length"] == 16569


def test_get_metadata_not_found_404():
    """A 404 metadata response maps to not-found error."""
    with patch(
        "tooluniverse.refget_tool.requests.get",
        return_value=_resp(404, {"metadata": {}}),
    ):
        out = _tool("get_metadata").run(
            {"operation": "get_metadata", "checksum": "nope"}
        )
    assert out["status"] == "error"
    assert "No sequence found" in out["error"]


def test_get_metadata_null_body_treated_as_not_found():
    """A 200 with all-null fields is treated as not-found."""
    body = {"metadata": {"id": None, "md5": None, "length": None, "aliases": []}}
    with patch("tooluniverse.refget_tool.requests.get", return_value=_resp(200, body)):
        out = _tool("get_metadata").run(
            {"operation": "get_metadata", "checksum": "nope"}
        )
    assert out["status"] == "error"
    assert "No sequence found" in out["error"]


def test_get_sequence_subsequence_success():
    """get_sequence returns a bounded window."""
    meta = {"metadata": {"id": "abc", "length": 16569, "aliases": []}}
    seq = _resp(200, None, "GATCACAGGT")
    with patch(
        "tooluniverse.refget_tool.requests.get",
        side_effect=[_resp(200, meta), seq],
    ):
        out = _tool("get_sequence").run(
            {"operation": "get_sequence", "checksum": "abc", "start": 0, "end": 10}
        )
    assert out["status"] == "success"
    assert out["data"]["sequence"] == "GATCACAGGT"
    assert out["data"]["length_returned"] == 10
    assert out["data"]["total_length"] == 16569


def test_get_sequence_unbounded_large_is_refused():
    """An unbounded large sequence request is refused."""
    meta = {"metadata": {"id": "chr1", "length": 248956422, "aliases": []}}
    with patch("tooluniverse.refget_tool.requests.get", return_value=_resp(200, meta)):
        out = _tool("get_sequence").run(
            {"operation": "get_sequence", "checksum": "chr1"}
        )
    assert out["status"] == "error"
    assert "exceeds" in out["error"]
    assert "start and end" in out["error"]


def test_get_sequence_bad_window():
    """end <= start is rejected before any request."""
    out = _tool("get_sequence").run(
        {"operation": "get_sequence", "checksum": "abc", "start": 30, "end": 10}
    )
    assert out["status"] == "error"
    assert "greater than start" in out["error"]


def test_service_info_success():
    """service_info returns the server capability document."""
    body = {"id": "ena", "refget": {"algorithms": ["md5"]}}
    with patch("tooluniverse.refget_tool.requests.get", return_value=_resp(200, body)):
        out = _tool("service_info").run({"operation": "service_info"})
    assert out["status"] == "success"
    assert out["data"]["refget"]["algorithms"] == ["md5"]


def test_timeout_returns_error():
    """A request timeout maps to an error dict."""
    with patch(
        "tooluniverse.refget_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        out = _tool("service_info").run({"operation": "service_info"})
    assert out["status"] == "error"
    assert "timed out" in out["error"]
