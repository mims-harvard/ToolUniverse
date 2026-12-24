"""Unit tests for the ESM Atlas tool's error handling and operation dispatch.

All network access is mocked; no live HTTP is performed. The routing between
the public Atlas API and the keyed legacy MGnify route is pinned separately in
``test_esm_atlas_moved_to_biohub.py``; this file covers the edges that are the
same whichever route answers.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.esm_atlas_tool import ESMAtlasTool, sequence_hash

pytestmark = pytest.mark.unit

_SEQUENCE = "MNRMRSR"
_HASH = sequence_hash(_SEQUENCE)


def _resp(*, text=None, json_data=None, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text if text is not None else ""
    if json_data is not None:
        resp.json = MagicMock(return_value=json_data)
    else:
        resp.json = MagicMock(side_effect=ValueError("no json"))
    return resp


def _tool(operation):
    return ESMAtlasTool(
        {
            "name": f"ESMAtlas_{operation}",
            "type": "ESMAtlasTool",
            "fields": {"operation": operation},
        }
    )


def test_get_structure_rejects_bad_format():
    out = _tool("get_structure").run({"protein_hash": _HASH, "format": "xyz"})
    assert out["status"] == "error"
    assert "pdb" in out["error"]


def test_404_passes_the_detail_body_through():
    """The Atlas names the missing protein in ``detail``; keep its wording."""
    resp = _resp(json_data={"detail": "Protein abc not found"}, status=404)
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_sequence").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert out["error"] == "Protein abc not found"


def test_404_without_a_json_body_still_says_what_happened():
    resp = _resp(status=404, text="<html>nope</html>")
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_sequence").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "Not found in the ESM Protein Atlas" in out["error"]


def test_401_names_the_key_and_where_to_get_it():
    """Only the legacy route can 401, and the fix is a specific key."""
    resp = _resp(status=401, json_data={"error": "Unauthorized"})
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_structure").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "ESM_API_KEY" in out["error"]
    assert "https://biohub.ai/api-access/api-keys" in out["error"]


def test_other_http_errors_report_their_status():
    resp = _resp(status=503, text="upstream unavailable")
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_sequence").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "503" in out["error"]
    assert "upstream unavailable" in out["error"]


def test_a_non_json_success_body_is_reported_not_crashed():
    resp = _resp(status=200, text="not json at all")
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_sequence").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "non-JSON" in out["error"]


def test_missing_id():
    out = _tool("get_structure").run({})
    assert out["status"] == "error"
    assert "uniprot_id" in out["error"]


def test_a_malformed_protein_hash_is_refused_before_a_request():
    out = _tool("get_structure").run({"protein_hash": "not-a-hash"})
    assert out["status"] == "error"
    assert "32 lowercase hex" in out["error"]


def test_timeout():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        out = _tool("get_sequence").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "Timeout" in out["error"]


def test_connection_error():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        side_effect=requests.exceptions.ConnectionError("no route"),
    ):
        out = _tool("get_sequence").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "Request failed" in out["error"]


def test_a_record_without_a_structure_says_so():
    """The Atlas can hold a protein whose ``pdb`` field is null."""
    resp = _resp(json_data={"protein_hash": _HASH, "sequence": _SEQUENCE, "pdb": None})
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_structure").run({"protein_hash": _HASH})
    assert out["status"] == "error"
    assert "no predicted structure" in out["error"]


def test_unknown_operation():
    out = _tool("bogus").run({})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]
