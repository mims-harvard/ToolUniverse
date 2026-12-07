"""Mocked unit tests for ModelArchiveTool (no network access)."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.modelarchive_tool import ModelArchiveTool

pytestmark = pytest.mark.unit


def _make_tool(operation):
    return ModelArchiveTool(
        {
            "name": f"ModelArchive_{operation}",
            "type": "ModelArchiveTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}, "required": []},
        }
    )


def _resp(status_code=200, json_data=None, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data
    resp.text = text
    resp.raise_for_status.return_value = None
    return resp


def test_missing_operation_returns_error():
    tool = _make_tool("get_model")
    # Simulate the framework not injecting an operation.
    result = tool.run({})
    assert result["status"] == "error"
    assert "operation" in result["error"]


def test_get_model_strips_private_fields():
    payload = {
        "id": "ma-bak-cepc-0001",
        "title": "Demo model",
        "basic": {"model_type": "de novo"},
        "model_validation": {"status": None},
        "private_access_pwd": "secret",
        "created_by": {"email": "someone@example.org"},
        "modified_by": {"email": "admin@example.org"},
        "created_at": "2021-11-12T08:53:39Z",
    }
    tool = _make_tool("get_model")
    with patch("tooluniverse.modelarchive_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(json_data=payload)
        result = tool.run({"operation": "get_model", "accession": "ma-bak-cepc-0001"})
    assert result["status"] == "success"
    data = result["data"]
    assert data["id"] == "ma-bak-cepc-0001"
    assert data["title"] == "Demo model"
    for leaked in ("private_access_pwd", "created_by", "modified_by", "created_at"):
        assert leaked not in data


def test_get_model_missing_accession():
    tool = _make_tool("get_model")
    result = tool.run({"operation": "get_model"})
    assert result["status"] == "error"
    assert "accession" in result["error"]


def test_get_model_404():
    tool = _make_tool("get_model")
    with patch("tooluniverse.modelarchive_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(status_code=404, json_data={"detail": "none"})
        result = tool.run({"operation": "get_model", "accession": "ma-nope"})
    assert result["status"] == "error"
    assert "ma-nope" in result["error"]


def test_get_model_timeout_returns_error():
    tool = _make_tool("get_model")
    with patch("tooluniverse.modelarchive_tool.requests.get") as mock_get:
        mock_get.side_effect = requests.exceptions.Timeout()
        result = tool.run({"operation": "get_model", "accession": "ma-x"})
    assert result["status"] == "error"
    assert "timed out" in result["error"].lower()


def test_get_model_file_returns_content():
    cif = "data_ma-bak-cepc-0002\n_entry.id ma-bak-cepc-0002\n"
    tool = _make_tool("get_model_file")
    with patch("tooluniverse.modelarchive_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(text=cif)
        result = tool.run(
            {"operation": "get_model_file", "accession": "ma-bak-cepc-0002"}
        )
    assert result["status"] == "success"
    assert result["data"]["format"] == "mmCIF"
    assert result["data"]["accession"] == "ma-bak-cepc-0002"
    assert result["data"]["content"] == cif
    assert result["data"]["size_bytes"] == len(cif.encode("utf-8"))


def test_list_models_pagination_and_stripping():
    payload = {
        "count": 3507,
        "results": [
            {"id": "ma-a", "title": "A", "private_access_pwd": "p1"},
            {"id": "ma-b", "title": "B", "created_by": {"email": "x@y.z"}},
        ],
    }
    tool = _make_tool("list_models")
    with patch("tooluniverse.modelarchive_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(json_data=payload)
        result = tool.run({"operation": "list_models", "limit": 2, "offset": 0})
    assert result["status"] == "success"
    data = result["data"]
    assert data["total_count"] == 3507
    assert data["has_more"] is True
    assert data["next_offset"] == 2
    assert [r["id"] for r in data["results"]] == ["ma-a", "ma-b"]
    assert all("private_access_pwd" not in r for r in data["results"])
    assert all("created_by" not in r for r in data["results"])


def test_unknown_operation():
    tool = _make_tool("get_model")
    result = tool.run({"operation": "bogus"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]
