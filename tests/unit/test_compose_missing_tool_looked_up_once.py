"""
A composition that keeps calling a tool that cannot be loaded looks for it once.

Looking for a tool reads every tool file and reloads the tool's category. Without
an LLM key ToolGraphComposer did that about a hundred times in one run, for the
same two agents. The answers must stay as they were: the same text for every call,
the same ``missing_tools``, a fresh attempt in the next run, and a tool that became
available in the meantime is used.

Offline: the universe is a stub with two tool files.
"""

import json
from concurrent.futures import ThreadPoolExecutor

import pytest

from tooluniverse import execute_function
from tooluniverse.compose_tool import ComposeTool

pytestmark = pytest.mark.unit

NOT_FOUND = "Invalid function call: Function name {} not found in loaded tools."


class Universe:
    """Knows KeyGated from its files, but can load it only once ``key`` is set."""

    def __init__(self, folder):
        self.callable_functions = {}
        self.all_tool_dict = {}
        self.tool_files = {}
        self.compositions = {}
        self.loads = []
        self.key = False
        for category, name in (("agents", "KeyGated"), ("other", "Other")):
            path = folder / f"{category}.json"
            path.write_text(json.dumps([{"name": name}]))
            self.tool_files[category] = str(path)

    def load_tools(self, tool_type=None, clear_existing=None):
        self.loads.append(tool_type)
        if self.key:
            self.all_tool_dict["KeyGated"] = {}

    def run_one_function(self, call):
        if call["name"] in self.compositions:
            return self.compositions[call["name"]].run(call["arguments"])
        if call["name"] == "Loader":
            self.all_tool_dict["KeyGated"] = {}
        return {"ran": call["name"]}

    def compose(self, name, code):
        tool = ComposeTool(
            {"name": name, "type": "ComposeTool", "composition_code": code},
            tooluniverse=self,
        )
        self.compositions[name] = tool
        self.all_tool_dict[name] = {}
        return tool


@pytest.fixture
def universe(tmp_path):
    return Universe(tmp_path)


@pytest.fixture
def reads(monkeypatch):
    seen = []
    original = execute_function.read_json_list

    def counting(path, *args, **kwargs):
        seen.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(execute_function, "read_json_list", counting)
    return seen


LOOP = (
    "tool = 'KeyGated'\nresult = {'answers': [call_tool(tool, {}) for _ in range(5)]}"
)


def test_repeated_calls_read_the_catalogue_once(universe, reads, capsys):
    result = universe.compose("Loop", LOOP).run({})

    assert result == {
        "answers": [NOT_FOUND.format("KeyGated")] * 5,
        "missing_tools": ["KeyGated"],
        "status": "success",
    }
    assert len(reads) == len(universe.tool_files)
    assert universe.loads == [["agents"]]
    # Each call still says that it failed.
    assert capsys.readouterr().out.count("Failed to load tools: KeyGated") == 5


def test_a_tool_the_check_before_the_run_missed_is_not_looked_up_again(universe, reads):
    code = "result = {'answer': call_tool('NoSuchTool', {})}"

    result = universe.compose("Literal", code).run({})

    assert result == {
        "answer": NOT_FOUND.format("NoSuchTool"),
        "missing_tools": ["NoSuchTool"],
        "status": "success",
    }
    assert len(reads) == len(universe.tool_files)


def test_each_missing_name_gets_its_own_attempt(universe, reads):
    code = (
        "result = {'answers': [call_tool(n, {}) for n in ['NoSuchTool', 'KeyGated']]}"
    )

    result = universe.compose("Two", code).run({})

    assert result["missing_tools"] == ["KeyGated", "NoSuchTool"]
    assert len(reads) == 2 * len(universe.tool_files)


def test_the_next_run_tries_again(universe):
    tool = universe.compose("Loop", LOOP)
    assert tool.run({})["missing_tools"] == ["KeyGated"]

    universe.key = True

    assert tool.run({}) == {"answers": [{"ran": "KeyGated"}] * 5, "status": "success"}


def test_a_tool_loaded_later_in_the_same_run_is_used(universe):
    code = (
        "tool, loader = 'KeyGated', 'Loader'\n"
        "tooluniverse.all_tool_dict[loader] = {}\n"
        "first = call_tool(tool, {})\n"
        "call_tool(loader, {})\n"
        "result = {'answers': [first, call_tool(tool, {})]}"
    )

    result = universe.compose("Late", code).run({})

    assert result["answers"] == [NOT_FOUND.format("KeyGated"), {"ran": "KeyGated"}]


def test_a_nested_composition_keeps_its_own_record(universe, reads):
    universe.compose("Inner", LOOP)
    outer = universe.compose(
        "Outer",
        "tool, inner = 'KeyGated', 'Inner'\n"
        "first = call_tool(tool, {})\n"
        "nested = call_tool(inner, {})\n"
        "result = {'first': first, 'nested': nested, 'last': call_tool(tool, {})}",
    )

    text = NOT_FOUND.format("KeyGated")
    assert outer.run({}) == {
        "first": text,
        "nested": {
            "answers": [text] * 5,
            "missing_tools": ["KeyGated"],
            "status": "success",
        },
        "last": text,
        "missing_tools": ["KeyGated"],
        "status": "success",
    }
    # Once for the outer run, once for the inner one.
    assert len(reads) == 2 * len(universe.tool_files)


def test_threads_inside_one_run_all_get_the_answer(universe, reads):
    tool = universe.compose("Loop", LOOP)
    assert tool._call_tool("KeyGated", {}) == NOT_FOUND.format("KeyGated")
    reads.clear()

    with ThreadPoolExecutor(8) as pool:
        answers = list(pool.map(lambda _: tool._call_tool("KeyGated", {}), range(40)))

    assert answers == [NOT_FOUND.format("KeyGated")] * 40
    assert tool._missing_during_run == {"KeyGated"}
    assert reads == []
