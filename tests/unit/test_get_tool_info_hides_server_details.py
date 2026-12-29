"""get_tool_info does not send the path of a file on the server, nor the name twice.

``source_file`` is the absolute path a configuration was loaded from. A hosted server showed it to
every caller, and on a personal computer it holds the user's name. The catalogue itself keeps both
fields: the category lookup and name resolution read them.
"""

import copy
import json

import pytest

from tooluniverse.execute_function import ToolUniverse
from tooluniverse.tool_discovery_tools import GetToolInfoTool

pytestmark = pytest.mark.unit

PATH = "/home/alice/site-packages/tooluniverse/data/example_tools.json"
PLAIN = {
    "name": "Example_get_entry",
    "original_name": "Example_get_entry",
    "description": "Get one entry.",
    "type": "ExampleTool",
    "category": "example",
    "source_file": PATH,
    "fields": {"endpoint": "https://example.org"},
    "mcp_annotations": {"readOnlyHint": True},
    "parameter": {
        "type": "object",
        "properties": {"id": {"type": "string"}},
        "required": ["id"],
    },
    "return_schema": {
        "type": "object",
        "properties": {"source_file": {"type": "string"}},
    },
}
SHORTENED = {
    **PLAIN,
    "name": "Example_get_long",
    "original_name": "Example_get_a_much_longer_documented_name",
}
# tool_specification() returns the loaded configuration itself for a tool without inputs.
NO_INPUTS = {**PLAIN, "name": "Example_list", "original_name": "Example_list"}
NO_INPUTS["parameter"] = {"type": "object"}
TOOLS = [PLAIN, SHORTENED, NO_INPUTS]


@pytest.fixture
def universe():
    tu = ToolUniverse()
    tu.all_tools = copy.deepcopy(TOOLS)
    tu.all_tool_dict = {tool["name"]: tool for tool in tu.all_tools}
    return tu


def _info(universe, names):
    tool = GetToolInfoTool({"name": "get_tool_info"}, tooluniverse=universe)
    return tool.run({"tool_names": names})


@pytest.mark.parametrize("config", TOOLS, ids=lambda config: config["name"])
@pytest.mark.parametrize("batch", [False, True])
def test_only_the_path_and_a_repeated_name_are_left_out(universe, config, batch):
    name = config["name"]
    answer = _info(universe, [name] if batch else name)
    tool = answer["tools"][0] if batch else answer

    left_out = {"source_file"}
    if config["original_name"] == name:
        left_out.add("original_name")
    specification = universe.tool_specification(name)
    expected = {k: v for k, v in specification.items() if k not in left_out}
    if not batch:
        # The single-name answer is the record itself, so it carries the
        # answer's own `status`; in a batch that sits on the roll-up instead.
        expected["status"] = "success"
    assert tool == expected
    assert PATH not in json.dumps(answer)


def test_the_catalogue_keeps_both_fields(universe):
    before = copy.deepcopy(universe.all_tool_dict)

    for config in TOOLS:
        _info(universe, config["name"])
    _info(universe, [config["name"] for config in TOOLS])

    assert universe.all_tool_dict == before
    for config in TOOLS:
        specification = universe.tool_specification(config["name"])
        assert specification["source_file"] == PATH
        assert specification["original_name"] == config["original_name"]


def test_a_missing_tool_is_still_reported_beside_the_found_one(universe):
    answer = _info(universe, ["Example_get_entry", "NoSuchTool_xyz"])

    assert (answer["total_requested"], answer["total_found"]) == (2, 1)
    assert answer["tools"][1] == {"name": "NoSuchTool_xyz", "error": "not found"}
