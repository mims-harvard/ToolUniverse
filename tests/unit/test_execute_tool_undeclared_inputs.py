"""execute_tool says when an input was probably not applied.

A tool runs without the inputs its schema does not declare, so a filter under a
wrong name gave unfiltered data marked as a success.
"""

from unittest.mock import MagicMock

import pytest

from tooluniverse.base_tool import undeclared_arguments
from tooluniverse.tool_discovery_tools import ExecuteToolTool

pytestmark = pytest.mark.unit

CONFIG = {
    "name": "SomeTool",
    "parameter": {
        "type": "object",
        "properties": {"gene": {"type": "string"}, "limit": {"type": "integer"}},
    },
}


def _run(arguments, answer, config=CONFIG):
    tu = MagicMock()
    tu._resolve_tool_name = lambda name: name
    tu.all_tool_dict = {"SomeTool": config}
    tu.run_one_function.return_value = answer
    tool = ExecuteToolTool({"name": "execute_tool"}, tooluniverse=tu)
    return tool.run({"tool_name": "SomeTool", "arguments": arguments})


def test_an_undeclared_input_is_named_first():
    result = _run(
        {"gene": "TP53", "organism": "mouse"}, {"status": "success", "data": [1]}
    )
    assert list(result)[0] == "warnings"
    assert "organism" in result["warnings"][0]
    assert "gene, limit" in result["warnings"][0]
    assert result["data"] == [1]


def test_the_tools_own_warnings_are_kept():
    result = _run({"organism": "mouse"}, {"data": 1, "warnings": "stale"})
    assert result["warnings"][1:] == ["stale"]


def test_a_plain_text_answer_gets_the_warning_too():
    result = _run({"organism": "mouse"}, "some text")
    assert result["result"] == "some text"
    assert result["warnings"]


@pytest.mark.parametrize("answer", [{"status": "error", "error": "x"}, {"error": "x"}])
def test_an_error_is_left_alone(answer):
    assert _run({"organism": "mouse"}, answer) == answer


def test_declared_inputs_give_the_answer_unchanged():
    assert _run({"gene": "TP53", "limit": 1}, {"data": 1}) == {"data": 1}


@pytest.mark.parametrize(
    "config, arguments, expected",
    [
        ({"parameter": {"properties": {}}}, {"x": 1}, []),
        ({"parameter": None}, {"x": 1}, []),
        (
            {"parameter": {"properties": {"a": {}}, "additionalProperties": True}},
            {"x": 1},
            [],
        ),
        (
            {"parameter": {"properties": {"a": {}}, "additionalProperties": False}},
            {"x": 1},
            ["x"],
        ),
        ({"parameter": {"oneOf": [{"properties": {"x": {}}}]}}, {"x": 1}, []),
        ({"parameter": {"properties": {"a": {}}}}, {"x": None}, []),
        (
            {"parameter": {"properties": {"a": {}}}, "fields": {"operation": "get"}},
            {"operation": "get"},
            [],
        ),
        (
            {"parameter": {"properties": {"a": {}}}, "fields": {"operation": "get"}},
            {"operation": "other"},
            ["operation"],
        ),
    ],
)
def test_what_counts_as_undeclared(config, arguments, expected):
    assert undeclared_arguments(config, arguments) == expected
