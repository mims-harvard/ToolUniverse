"""The LLM tool finder's category filter: one pass over the catalogue, same result."""

import pytest

from tooluniverse.tool_finder_llm import ToolFinderLLM

pytestmark = pytest.mark.unit


class CountingRecord(dict):
    name_reads = 0

    def get(self, key, default=None):
        if key == "name":
            CountingRecord.name_reads += 1
        return super().get(key, default)


class FakeToolUniverse:
    def __init__(self, records):
        self.records = records
        self.all_tool_dict = {str(i): {} for i in range(100)}  # "fully loaded"

    def return_all_loaded_tools(self, copy_tools=True):
        assert copy_tools is False
        return list(self.records)


def make_finder(records, names):
    finder = ToolFinderLLM.__new__(ToolFinderLLM)
    finder.tooluniverse = FakeToolUniverse(records)
    finder._get_available_tools = lambda: [{"name": n, "description": n} for n in names]
    kept = []

    def prefilter(tools, query, max_tools):
        kept.append([t["name"] for t in tools])
        return tools

    class Model:
        def run(self, arguments):
            return {"success": True, "result": '{"selected_tools": []}'}

    finder._prefilter_tools_by_keywords = prefilter
    finder.agentic_tool = Model()
    return finder, kept


def test_filter_rules():
    records = [
        {"name": "b", "category": "one"},
        {"name": "a", "category": "one"},
        {"name": "c", "category": "two"},
        {"name": "a", "category": "two"},  # repeated name: the first record counts
        {"name": "plain"},
        {"name": "empty", "category": None},
    ]
    finder, kept = make_finder(records, ["a", "b", "c", "plain", "empty", "missing"])
    for categories in (["one"], ["two"], ["unknown"], [None], ["two", "one"]):
        finder.find_tools_llm("q", categories=categories)
    assert kept == [["a", "b"], ["c"], ["plain"], ["empty"], ["a", "b", "c"]]

    answer = finder.find_tools_llm("q", categories=["nowhere"])
    assert answer["success"] is False
    assert answer["error"] == "No tools available in categories: ['nowhere']"


def test_catalogue_is_read_once_not_once_per_tool():
    names = [f"tool_{i}" for i in range(300)]
    records = [CountingRecord(name=n, category="one") for n in names]
    finder, kept = make_finder(records, names)
    CountingRecord.name_reads = 0
    finder.find_tools_llm("q", categories=["one"])
    assert kept == [names]
    assert CountingRecord.name_reads <= 2 * len(names)
