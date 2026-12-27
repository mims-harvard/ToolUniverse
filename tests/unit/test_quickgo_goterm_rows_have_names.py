"""QuickGO leaves goName null in every row unless the request asks for it."""

from unittest.mock import Mock, patch

import pytest

from tooluniverse import quickgo_tool

pytestmark = pytest.mark.unit


def test_annotations_of_a_go_term_ask_for_its_name():
    tool = quickgo_tool.QuickGOTool(
        {"name": "x", "fields": {"endpoint": "annotation_goterm"}}
    )

    def answer(url, params=None, **_):
        asked = "goName" in (params or {}).get("includeFields", "")
        name = "apoptotic DNA fragmentation" if asked else None
        row = {"goId": "GO:0006309", "goName": name}
        return Mock(json=lambda: {"results": [row], "numberOfHits": 1})

    with patch.object(quickgo_tool.requests, "get", side_effect=answer):
        result = tool.run({"go_id": "GO:0006915"})
    assert result["data"][0]["go_name"] == "apoptotic DNA fragmentation"
