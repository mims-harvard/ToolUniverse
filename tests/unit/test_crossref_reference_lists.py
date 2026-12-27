"""Crossref search hits come without the articles each one cites."""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.crossref_tool import CrossrefRESTTool

pytestmark = pytest.mark.unit
CONFIGS = json.loads(
    (
        Path(__file__).parents[2] / "src/tooluniverse/data/crossref_tools.json"
    ).read_text()
)


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_hits_come_without_their_reference_lists(mock_request):
    """They were most of a search answer; Crossref_get_work has them."""
    config = next(t for t in CONFIGS if t["name"] == "Crossref_search_works")
    items = [
        {"DOI": "a", "reference-count": 2, "reference": [{"key": 1}, {"key": 2}]},
        {"DOI": "b", "reference-count": 0},
    ]
    mock_request.return_value = Mock(status_code=200, text="")
    mock_request.return_value.json.return_value = {
        "message": {"items": items, "total-results": 2}
    }
    result = CrossrefRESTTool(config).run({"query": "x"})

    assert result["data"] == [
        {"DOI": "a", "reference-count": 2},
        {"DOI": "b", "reference-count": 0},
    ]
    assert "Crossref_get_work" in result["metadata"]["left_out"]
