"""The summary that merges the parts of a long output is used, not thrown away."""

import pytest

from tooluniverse.compose_scripts import output_summarizer
from tooluniverse.compose_tool import ComposeTool

pytestmark = pytest.mark.unit

PART = "summary of a part " * 10


def _summarize(merge_reply):
    class Universe:
        all_tool_dict = {"ToolOutputSummarizer": {}}

        def run_one_function(self, call):
            merging = call["arguments"]["focus_areas"] == "consolidate_and_prioritize"
            return merge_reply if merging else PART

    composer = ComposeTool.__new__(ComposeTool)
    composer.tooluniverse = Universe()
    composer._is_available = lambda name: True
    return output_summarizer.compose(
        {
            "tool_output": "real data " * 900,
            "chunk_size": 3_000,
            "max_summary_length": 300,
        },
        None,
        composer._call_tool,  # the wrapping a composed tool gets
    )["summary"]


@pytest.mark.parametrize(
    "reply", ["all in one", {"success": True, "result": "all in one"}]
)
def test_the_merged_summary_is_returned(reply):
    assert _summarize(reply) == "all in one"


@pytest.mark.parametrize(
    "reply",
    [
        None,
        "",
        {"success": True, "result": None},
        {"success": False, "error": "no credit"},
        {"status": "error", "error": "no credit"},
    ],
)
def test_the_parts_are_returned_if_merging_fails(reply):
    assert _summarize(reply) == "\n\n".join([PART] * 3)
