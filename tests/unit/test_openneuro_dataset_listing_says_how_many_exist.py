"""Listing OpenNeuro datasets must say how large the archive is.

OpenNeuro's dataset connection exposes ``pageInfo.count`` (1,998 datasets
measured 2026-12-29) and serves up to 100 rows a page, but
OpenNeuro_list_datasets asked for neither: a ten-row first page came back with
no total, no has_more and no cursor in metadata, while the tools' `first`
parameter was declared "max 25". Network access is mocked.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.openneuro_tool import OpenNeuroTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = {
    item["name"]: item
    for item in json.loads(
        (ROOT / "src/tooluniverse/data/openneuro_tools.json").read_text()
    )
}


def _response(ids, count, has_more, cursor):
    response = Mock()
    response.ok = True
    response.json.return_value = {
        "data": {
            "datasets": {
                "edges": [{"node": {"id": item, "public": True}} for item in ids],
                "pageInfo": {
                    "count": count,
                    "hasNextPage": has_more,
                    "endCursor": cursor,
                },
            }
        }
    }
    return response


@patch("tooluniverse.graphql_tool.requests.post")
def test_list_datasets_reports_the_archive_total_and_next_cursor(mock_post):
    mock_post.return_value = _response(["ds000001", "ds000002"], 1998, True, "cur-2")
    result = OpenNeuroTool(CONFIGS["OpenNeuro_list_datasets"]).run({"first": 2})

    assert result["status"] == "success"
    assert result["metadata"] == {
        "returned": 2,
        "total_results": 1998,
        "total_results_is_exact": True,
        "has_more": True,
        "next_cursor": "cur-2",
        "result_set_complete": False,
    }


def test_list_datasets_asks_the_service_for_the_total():
    query = CONFIGS["OpenNeuro_list_datasets"]["query_schema"]
    assert "pageInfo { count" in query


@pytest.mark.parametrize(
    "name",
    [
        "OpenNeuro_list_datasets",
        "OpenNeuro_search_by_modality",
        "OpenNeuro_advanced_search",
    ],
)
def test_page_size_is_not_capped_below_what_openneuro_serves(name):
    """A declared max of 25 refused four fifths of a page the service gives."""
    first = CONFIGS[name]["parameter"]["properties"]["first"]
    assert first["maximum"] == 100
    assert "25" not in first["description"]
