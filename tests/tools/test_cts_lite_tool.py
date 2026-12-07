"""
Unit tests for the CTS-Lite compound-matching tool.

Network calls are mocked so the suite runs offline and deterministically. The
live response shape (per-query objects with matches[], plus the server's 400
error body for a bad query_type) was captured from cts-lite.metabolomics.us and
is reproduced in the fixtures below.
"""

import json
from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.cts_lite_tool import CTSLiteTool


pytestmark = pytest.mark.unit

TOOL_NAME = "CTSLite_match_compounds"


@pytest.fixture
def tool_config():
    with open("src/tooluniverse/data/cts_lite_tools.json") as f:
        tools = json.load(f)
    return next(t for t in tools if t["name"] == TOOL_NAME)


@pytest.fixture
def tool(tool_config):
    return CTSLiteTool(tool_config)


_CAFFEINE_MATCH = {
    "identifier": "2519",
    "inchikey": "RYYVLZVUVIJVGH-UHFFFAOYSA-N",
    "inchi": "InChI=1S/C8H10N4O2/c1-10-4-9-6-5(10)7(13)12(3)8(14)11(6)2/h4H,1-3H3",
    "smiles": "CN1C=NC2=C1C(=O)N(C(=O)N2C)C",
    "compound_name": "Caffeine",
    "molecular_formula": "C8H10N4O2",
    "exact_mass": 194.080368,
    "literature_count": 73561,
    "patent_count": 30606,
    "annotation_type_count": 19,
    "cas_ids": ["58-08-2", "114303-55-8"],
    "hmdb_ids": ["HMDB0001847"],
}


def _ok_response(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


def test_batch_match_success(tool):
    payload = [
        {
            "query": "caffeine",
            "query_type": "name",
            "found_match": True,
            "match_level": "Exact Name",
            "matches": [_CAFFEINE_MATCH],
            "error_message": "",
        },
        {
            "query": "zzqxnotreal",
            "query_type": "name",
            "found_match": False,
            "match_level": "",
            "matches": None,
            "error_message": "No compound found",
        },
    ]
    with patch("tooluniverse.cts_lite_tool.requests.post") as mock_post:
        mock_post.return_value = _ok_response(payload)
        result = tool.run({"queries": ["caffeine", "zzqxnotreal"]})

    assert result["status"] == "success"
    # Full upstream records are preserved, not hand-picked.
    assert result["data"] == payload
    assert result["data"][0]["matches"][0]["hmdb_ids"] == ["HMDB0001847"]
    assert result["metadata"]["query_count"] == 2
    assert result["metadata"]["matched_count"] == 1
    assert result["metadata"]["unmatched_count"] == 1

    # The queries are POSTed in the JSON body; no operation is sent by the caller.
    _, kwargs = mock_post.call_args
    assert kwargs["json"] == {"queries": ["caffeine", "zzqxnotreal"]}


def test_query_type_and_toggles_are_passed_as_params(tool):
    with patch("tooluniverse.cts_lite_tool.requests.post") as mock_post:
        mock_post.return_value = _ok_response([])
        tool.run(
            {
                "queries": ["HMDB0001847"],
                "query_type": "hmdb",
                "top_hit_only": False,
                "first_block_matches": False,
            }
        )
    _, kwargs = mock_post.call_args
    assert kwargs["params"]["query_type"] == "hmdb"
    # The API reads "present and false" as disabling the default-on behaviour.
    assert kwargs["params"]["top_hit_only"] == "false"
    assert kwargs["params"]["first_block_matches"] == "false"


def test_auto_query_type_omitted_from_params(tool):
    with patch("tooluniverse.cts_lite_tool.requests.post") as mock_post:
        mock_post.return_value = _ok_response([])
        tool.run({"queries": ["caffeine"], "query_type": "auto"})
    _, kwargs = mock_post.call_args
    assert "query_type" not in kwargs["params"]


def test_empty_queries_is_error(tool):
    result = tool.run({"queries": []})
    assert result["status"] == "error"
    assert "queries" in result["error"]


def test_non_string_query_is_error(tool):
    result = tool.run({"queries": ["caffeine", 2519]})
    assert result["status"] == "error"
    assert "non-empty string" in result["error"]


def test_too_many_queries_is_error(tool):
    result = tool.run({"queries": ["c"] * 201})
    assert result["status"] == "error"
    assert "at most" in result["error"]


def test_invalid_query_type_is_error(tool):
    result = tool.run({"queries": ["caffeine"], "query_type": "bogus"})
    assert result["status"] == "error"
    assert "query_type" in result["error"]


def test_server_400_surfaced(tool):
    resp = MagicMock()
    resp.status_code = 400
    resp.text = "Invalid query_type, expected auto, ..."
    with patch("tooluniverse.cts_lite_tool.requests.post") as mock_post:
        mock_post.return_value = resp
        result = tool.run({"queries": ["caffeine"]})
    assert result["status"] == "error"
    assert "CTS-Lite rejected" in result["error"]


def test_timeout_is_error(tool):
    """A request timeout returns an actionable error dict, never raises."""
    with patch("tooluniverse.cts_lite_tool.requests.post") as mock_post:
        mock_post.side_effect = requests.exceptions.Timeout()
        result = tool.run({"queries": ["caffeine"]})
    assert result["status"] == "error"
    assert "timed out" in result["error"]
