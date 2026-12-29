"""An input the tool does not declare must be named, whichever way it is called.

Measured over the three entry points with ``grep_tools {"pattern": "x",
"bogus": 1}``: the MCP server refused it ("Unexpected keyword argument"), the
CLI (which goes through ``execute_tool``) answered with a warning naming it,
and the Python SDK answered with all 289 rows and said nothing at all -- a
filter accepted and never applied, which is how a caller ends up quoting an
unfiltered answer as a filtered one.

On origin/main ``test_the_sdk_names_it_too`` fails: the answer has no
``warnings`` key.
"""

import pytest

import tooluniverse
from tooluniverse.base_tool import with_undeclared_warning


@pytest.fixture(scope="module")
def universe():
    universe = tooluniverse.ToolUniverse()
    universe.load_tools()
    return universe


def test_the_sdk_names_it_too(universe):
    result = universe.run(
        {"name": "grep_tools", "arguments": {"pattern": "x", "bogus": 1}}
    )
    warnings = result.get("warnings")
    assert warnings, result
    assert any("bogus" in warning for warning in warnings), warnings
    # The answer itself still came back.
    assert result.get("total_matches", 0) > 0


def test_the_cli_path_says_it_once_not_twice(universe):
    """`execute_tool` adds the same sentence; it must not appear twice."""
    result = universe.run(
        {
            "name": "execute_tool",
            "arguments": {
                "tool_name": "grep_tools",
                "arguments": {"pattern": "x", "bogus": 1},
            },
        }
    )
    warnings = [w for w in (result.get("warnings") or []) if "bogus" in w]
    assert len(warnings) == 1, result.get("warnings")


def test_a_declared_input_is_not_warned_about(universe):
    result = universe.run(
        {"name": "grep_tools", "arguments": {"pattern": "x", "limit": 3}}
    )
    assert result.get("warnings") is None, result


def test_a_failed_answer_is_left_alone():
    failure = {"status": "error", "error": "the service did not answer"}
    config = {"name": "t", "parameter": {"properties": {"a": {"type": "string"}}}}
    assert with_undeclared_warning(config, {"b": 1}, failure) == failure


def test_the_same_warning_is_not_added_twice():
    config = {"name": "t", "parameter": {"properties": {"a": {"type": "string"}}}}
    once = with_undeclared_warning(config, {"b": 1}, {"rows": []})
    twice = with_undeclared_warning(config, {"b": 1}, once)
    assert twice == once
    assert len(twice["warnings"]) == 1
