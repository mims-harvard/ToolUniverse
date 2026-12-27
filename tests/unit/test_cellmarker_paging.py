"""CellMarker must not silently drop records past an unreachable cap."""

import json
from pathlib import Path

import pytest

from helpers.cellmarker import publish
from tooluniverse.cellmarker_tool import DEFAULT_RECORD_LIMIT, CellMarkerTool, _page

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/cellmarker_tools.json"
)


@pytest.fixture
def records(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, [{"title": f"Study {i}"} for i in range(384)])
    tool = CellMarkerTool({"name": "cellmarker_search_by_gene"})

    def search(**paging):
        arguments = {"operation": "search_by_gene", "gene_symbol": "CD19", **paging}
        return tool.run(arguments)["data"]["records"]

    return search


def test_default_cap_is_unchanged(records):
    assert _page({}) == (DEFAULT_RECORD_LIMIT, 0)
    assert len(records()) == DEFAULT_RECORD_LIMIT


def test_limit_reaches_records_past_the_cap(records):
    """total_records said 384 while only 200 were retrievable."""
    assert len(records(limit=500)) == 384


def test_offset_pages_through_the_remainder(records):
    assert [r["title"] for r in records(limit=50, offset=380)] == [
        f"Study {i}" for i in range(380, 384)
    ]


@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ({"limit": 0}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"limit": -5}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"offset": -5}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"limit": "abc"}, (DEFAULT_RECORD_LIMIT, 0)),
        ({"limit": None}, (DEFAULT_RECORD_LIMIT, 0)),
    ],
)
def test_bad_paging_values_degrade_safely(arguments, expected):
    assert _page(arguments) == expected


def test_operation_is_not_a_one_value_choice_in_the_schema():
    """A single-option enum is noise an agent has to reason about."""
    for tool in json.loads(CONFIG.read_text()):
        props = tool["parameter"]["properties"]
        assert "operation" not in props, tool["name"]
        assert tool["fields"]["operation"]
