"""Activating a credential-gated tool uses the record kept when it was gated."""

import json
import os
from concurrent.futures import ThreadPoolExecutor

import pytest

from tooluniverse import ToolUniverse, execute_function
from tooluniverse.credentials import credential_context

pytestmark = pytest.mark.unit

LONG_NAME = "Example_get_diseases_phenotypes_by_target_ensembl_identifier_agentic"


def _tool(name, **extra):
    return {
        "name": name,
        "type": "ExampleTool",
        "description": f"Describes {name}",
        "parameter": {"type": "object", "properties": {}},
        **extra,
    }


def _universe(tmp_path, monkeypatch, files, **kwargs):
    for name in list(os.environ):
        if name.endswith("_API_KEY") or name == "VLLM_SERVER_URL":
            monkeypatch.delenv(name)
    paths = {}
    for category, tools in files.items():
        path = tmp_path / f"{category}.json"
        path.write_text(json.dumps(tools))
        paths[category] = str(path)
    tu = ToolUniverse(tool_files=paths, keep_default_tools=False, **kwargs)
    # Whatever other tests registered in this process is not part of the case.
    monkeypatch.setattr(tu, "_load_auto_discovered_configs", lambda **_: None)
    monkeypatch.setattr(tu, "_get_user_tool_files", lambda: ([], []))
    tu.load_tools()
    return tu


@pytest.fixture
def no_reading(monkeypatch):
    """Call the returned function to make any later read of a tool file fail."""

    def forbid():
        def fail(path, *args, **kwargs):
            raise AssertionError(f"read {path}")

        monkeypatch.setattr(execute_function, "read_json_list", fail)

    return forbid


def _activate(tu, name, *keys):
    with credential_context(dict.fromkeys(keys, "placeholder")):
        tu._activate_credential_tool(name)


FILES = {
    "example": [
        _tool("Gated", required_api_keys=["FIRST_API_KEY"], aliases=["OldGated"]),
        _tool("Open"),
        _tool("Both", required_api_keys=["FIRST_API_KEY", "SECOND_API_KEY"]),
        _tool("Agentic", type="AgenticTool"),
        _tool("Last"),
    ]
}


def test_activation_reads_no_file_and_keeps_the_loaded_records(
    tmp_path, monkeypatch, no_reading
):
    tu = _universe(tmp_path, monkeypatch, FILES)
    before = list(tu.all_tools)
    assert [tool["name"] for tool in before] == ["Open", "Last"]
    no_reading()

    _activate(tu, "Gated", "FIRST_API_KEY")
    _activate(tu, "Agentic", "OPENAI_API_KEY")

    assert list(tu.all_tool_dict) == ["Open", "Last", "Gated", "Agentic"]
    assert [tool["name"] for tool in tu.all_tools] == list(tu.all_tool_dict)
    assert all(now is then for now, then in zip(tu.all_tools, before))
    in_category = {id(tool) for tool in tu.tool_category_dicts["example"]}
    assert all(id(tool) in in_category for tool in tu.all_tools)
    assert tu._resolve_tool_name("OldGated") == "Gated"
    assert list(tu._excluded_api_key_tools) == ["Both"]
    assert list(tu._excluded_api_key_tool_configs) == ["Both"]
    assert tu._excluded_any_api_key_tools == {}


def test_tool_that_still_lacks_a_key_stays_gated(tmp_path, monkeypatch, no_reading):
    tu = _universe(tmp_path, monkeypatch, FILES)
    monkeypatch.setenv("SECOND_API_KEY", "process")
    tu.load_tools()
    assert tu._excluded_api_key_tools["Both"] == ["FIRST_API_KEY"]
    no_reading()

    # Inside a request the process's own SECOND_API_KEY does not count.
    _activate(tu, "Both", "FIRST_API_KEY")
    assert "Both" not in tu.all_tool_dict
    assert tu._excluded_api_key_tools["Both"] == ["SECOND_API_KEY"]

    _activate(tu, "Both", "FIRST_API_KEY", "SECOND_API_KEY")
    assert "Both" in tu.all_tool_dict


def test_the_last_definition_of_a_gated_tool_is_the_one_activated(
    tmp_path, monkeypatch, no_reading
):
    mine = _tool("Gated", required_api_keys=["FIRST_API_KEY"])
    mine["description"] = "My own version"
    tu = _universe(tmp_path, monkeypatch, {**FILES, "mine": [mine]})
    no_reading()

    _activate(tu, "Gated", "FIRST_API_KEY")

    assert tu.all_tool_dict["Gated"]["description"] == "My own version"


@pytest.mark.parametrize(
    "load",
    [
        {"exclude_tools": ["Gated"]},
        {"exclude_categories": ["example"]},
        {"exclude_tool_types": ["ExampleTool"]},
        {"include_tool_types": ["AgenticTool"]},
        {"include_tools": ["Open"]},
        {"categories": ["other"]},
    ],
)
def test_a_tool_left_out_by_the_user_is_not_activated(tmp_path, monkeypatch, load):
    files = {**FILES, "other": [_tool("Other")]}
    tu = _universe(tmp_path, monkeypatch, files)
    # Naming tools adds to what is loaded unless told otherwise.
    tu.load_tools(clear_existing=True, **load)
    before = list(tu.all_tool_dict)

    _activate(tu, "Gated", "FIRST_API_KEY")

    assert list(tu.all_tool_dict) == before
    assert "Gated" not in before


def test_simultaneous_requests_activate_a_tool_once(tmp_path, monkeypatch, no_reading):
    tu = _universe(tmp_path, monkeypatch, FILES)
    no_reading()

    def request(_):
        _activate(tu, "Gated", "FIRST_API_KEY")
        return "Gated" in tu.all_tool_dict

    with ThreadPoolExecutor(8) as pool:
        assert all(pool.map(request, range(64)))
    assert [tool["name"] for tool in tu.all_tools].count("Gated") == 1


def test_other_requests_never_see_a_partly_built_registry(tmp_path, monkeypatch):
    tu = _universe(tmp_path, monkeypatch, FILES)
    seen = []
    # Called for the alias of the tool being added, half way through the rebuild.
    monkeypatch.setattr(
        tu.name_mapper, "add_alias", lambda *_: seen.append(list(tu.all_tool_dict))
    )

    _activate(tu, "Gated", "FIRST_API_KEY")

    assert seen == [["Open", "Last"]]


def test_shortened_name_is_activated_once(tmp_path, monkeypatch, no_reading):
    files = {"example": [_tool("Open"), _tool(LONG_NAME, type="AgenticTool")]}
    tu = _universe(tmp_path, monkeypatch, files, enable_name_shortening=True)
    no_reading()

    _activate(tu, LONG_NAME, "OPENAI_API_KEY")
    _activate(tu, LONG_NAME, "OPENAI_API_KEY")

    assert len(tu.all_tools) == 2
    record = tu.all_tools[1]
    assert record["original_name"] == LONG_NAME
    assert len(record["name"]) <= tu.MAX_TOOL_NAME_LENGTH
    assert tu._resolve_tool_name(LONG_NAME) == record["name"]
