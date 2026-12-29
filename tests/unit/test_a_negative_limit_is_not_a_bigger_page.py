"""``limit=-5`` must not return everything but the last five.

``list_tools`` and ``grep_tools`` cut their page with
``rows[offset : offset + limit]``. A negative ``limit`` is a valid Python slice
and asks for the complement: measured on origin/main, ``grep_tools(pattern="x",
limit=-5)`` answered with 284 of 289 rows and ``list_tools(mode="names",
limit=-3)`` with 2943 of 2946, both ``status: "success"``. A negative ``offset``
reported a negative ``next_offset`` that cannot be paged with.

On origin/main every test here fails: the tools answer ``status: "success"``
with a near-complete listing, and neither schema declares ``minimum``.
"""

import json
from pathlib import Path

import pytest

import tooluniverse


@pytest.fixture(scope="module")
def universe():
    universe = tooluniverse.ToolUniverse()
    universe.load_tools()
    return universe


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("grep_tools", {"pattern": "x", "limit": -5}),
        ("grep_tools", {"pattern": "x", "limit": 5, "offset": -10}),
        ("list_tools", {"mode": "names", "limit": -3}),
        ("list_tools", {"mode": "names", "offset": -3}),
    ],
)
def test_a_negative_page_is_refused_not_reinterpreted(universe, name, arguments):
    result = universe.run({"name": name, "arguments": arguments})
    assert isinstance(result, dict), result
    assert result.get("status") == "error", result
    message = result.get("error", "")
    assert "0 or greater" in message or "minimum of 0" in message, result
    # Nothing was listed: the point is that it did not answer with the catalogue.
    assert not result.get("tools"), result


@pytest.mark.parametrize(
    "tool_name, arguments",
    [
        ("grep_tools", {"pattern": "x", "limit": -5}),
        ("grep_tools", {"pattern": "x", "limit": 5, "offset": -10}),
        ("list_tools", {"mode": "names", "limit": -3}),
        ("list_tools", {"mode": "names", "offset": -3}),
    ],
)
def test_the_tool_itself_refuses_it_with_no_schema_check(
    universe, tool_name, arguments
):
    """The hosted service replaces ``_validate_parameters`` with its own, and a
    direct ``run`` skips it entirely, so the tool must refuse this on its own."""
    tool = universe._get_tool_instance(tool_name, cache=True)
    result = tool.run(arguments)
    assert isinstance(result, dict), result
    assert result.get("status") == "error", result
    assert "0 or greater" in result.get("error", ""), result
    assert not result.get("tools"), result


def test_zero_is_still_a_count_probe(universe):
    """limit=0 is a documented count probe and must keep working."""
    result = universe.run(
        {"name": "grep_tools", "arguments": {"pattern": "x", "limit": 0}}
    )
    assert result.get("status") == "success", result
    assert result.get("tools") == []
    assert result.get("total_matches", 0) > 0


def test_the_declared_schemas_refuse_the_same_value():
    """The MCP server, the CLI and the SDK all validate against this schema."""
    data = Path(tooluniverse.__file__).parent / "data" / "compact_mode_tools.json"
    configs = {tool["name"]: tool for tool in json.loads(data.read_text())}
    for name in ("list_tools", "grep_tools"):
        properties = configs[name]["parameter"]["properties"]
        for key in ("limit", "offset"):
            assert properties[key].get("minimum") == 0, (
                f"{name}.{key} declares no minimum, so a negative page is "
                "refused by the tool's own code but accepted by the schema "
                "the three entry points validate against"
            )
