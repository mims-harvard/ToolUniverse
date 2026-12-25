"""Starting the MCP server must not derive or load the same thing twice.

A tool lists its own input schema (test_smcp_lists_own_input_schemas.py), so
FastMCP need not derive one from the function's signature. Everything else about
the tool has to stay what FastMCP makes of the function, whichever version is
installed, so these tests compare with exactly that.
"""

import asyncio
import json

import pytest
from fastmcp import Client
from fastmcp.tools import FunctionTool

from tooluniverse import ToolUniverse, mcp_schema_adapter
from tooluniverse.smcp import SMCP

pytestmark = pytest.mark.unit


def _config(name, properties, required=(), **fields):
    return {
        "name": name,
        "type": "Any",
        "description": f"{name} does it.\n\nArgs:\n    a: from the docstring\n",
        "parameter": {
            "type": "object",
            "properties": properties,
            "required": list(required),
        },
        **fields,
    }


_STR = {"type": "string", "description": "s"}
SHAPES = [
    _config("no_parameters", {}),
    _config("no_properties", None),
    _config(
        "simple",
        {
            "b": {"type": "integer", "default": 3},
            "a": _STR,
            "c": {"type": "number"},
            "d": {"type": "boolean", "description": "multi\n  line é"},
        },
        ["a"],
    ),
    _config(
        "type_lists",
        {
            "a": {"type": ["string", "null"]},
            "b": {"type": ["integer", "string"]},
            "c": {"type": ["string", "integer"]},
            "d": {"type": ["array", "string", "null"], "items": {"type": "string"}},
        },
        ["a", "b"],
    ),
    _config(
        "nested",
        {
            "o": {
                "type": "object",
                "properties": {
                    "z": {"type": "string", "required": True, "enum": ["b", "a"]},
                    "title": {"type": "object", "default": {"z": 1, "a": 2}},
                    "a": {"type": "array", "items": {"type": "number"}},
                },
            },
            "l": {"type": "array", "items": {"type": "integer"}, "maxItems": 2},
        },
        ["o"],
    ),
    _config(
        "one_of",
        {
            "a": {"oneOf": [_STR, {"type": "array", "items": {"type": "string"}}]},
            "b": {"oneOf": [{"type": "array", "items": {"type": "number"}}, _STR]},
        },
    ),
    _config(
        "titles",
        {
            "a": {
                "oneOf": [
                    {"type": "object", "title": "T", "properties": {"title": _STR}},
                    {"type": "null"},
                ]
            },
        },
    ),
    _config(
        "names",
        {
            name: _STR
            for name in ("from", "a-b", "title", "properties", "default", "required")
        },
        ["title"],
    ),
    _config("no_text", {"a": {"type": "string", "description": None}}, ["a"]),
]


def _server(configs=(), **options):
    server = SMCP(
        name="start",
        tooluniverse_config={},
        auto_expose_tools=False,
        search_enabled=False,
        **options,
    )
    for config in configs:
        server._create_mcp_tool_from_tooluniverse(config)
    return server


def _derived_by_fastmcp(tool):
    return FunctionTool.from_function(
        tool.fn,
        description=tool.description,
        annotations=tool.annotations,
        task=False,
    )


def _assert_same_as_fastmcp(tools, but=()):
    for tool in tools:
        expected = _derived_by_fastmcp(tool)
        assert list(tool.parameters["properties"]) == list(
            expected.parameters["properties"]
        ), tool.name
        for field in set(type(expected).model_fields) - set(but):
            assert getattr(tool, field) == getattr(expected, field), (tool.name, field)


@pytest.fixture
def from_function_calls(monkeypatch):
    """The names of the tools FastMCP is asked to derive."""
    calls = []
    original = FunctionTool.from_function.__func__

    def counting(cls, fn, **kwargs):
        calls.append(fn.__name__)
        return original(cls, fn, **kwargs)

    monkeypatch.setattr(FunctionTool, "from_function", classmethod(counting))
    return calls


def test_every_shape_is_registered_as_by_fastmcp():
    server = _server(SHAPES)
    tools = asyncio.run(server.get_tools())
    assert list(tools) == [config["name"] for config in SHAPES]
    _assert_same_as_fastmcp(tools.values(), but=["parameters"])


def test_shipped_tools_are_registered_as_by_fastmcp():
    tu = ToolUniverse()
    tu.load_tools()
    server = _server(tu.all_tools[::25])
    tools = asyncio.run(server.get_tools())
    assert len(tools) > 80
    _assert_same_as_fastmcp(tools.values(), but=["parameters"])


def test_fastmcp_is_not_asked_to_derive_schemas(from_function_calls):
    configs = [
        _config(
            f"tool_{i}",
            {
                "a": {"type": "string", "description": f"a{i}"},
                "b": {"type": "array", "items": {"type": "string", "enum": [str(i)]}},
            },
            ["a"],
        )
        for i in range(30)
    ]
    server = _server(configs)
    tools = asyncio.run(server.get_tools())
    assert len(tools) == 30
    assert not [name for name in from_function_calls if name.startswith("tool_")]
    assert len(from_function_calls) <= 1
    assert tools["tool_7"].parameters["properties"]["b"]["items"]["enum"] == ["7"]


def test_listed_tools_share_no_part_of_their_schemas():
    configs = [_config("one", {"a": _STR}), _config("two", {"a": _STR})]
    server = _server(configs)
    tools = asyncio.run(server.get_tools())
    two = json.dumps(tools["two"].parameters)
    tools["one"].parameters["properties"]["a"]["type"].clear()
    tools["one"].parameters["properties"]["b"] = {}
    # The hosted service edits loaded configs in place.
    configs[1]["parameter"]["properties"]["a"] = {"type": "integer"}
    assert json.dumps(tools["two"].parameters) == two
    assert _STR == {"type": "string", "description": "s"}


@pytest.mark.parametrize("missing", ["_tool_without_parameters", "_function_tool"])
def test_another_fastmcp_falls_back_to_its_own_derivation(
    missing, monkeypatch, from_function_calls
):
    def unavailable(*args, **kwargs):
        raise TypeError("changed in this version")

    monkeypatch.setattr(mcp_schema_adapter, missing, unavailable)
    server = _server(SHAPES)
    tools = asyncio.run(server.get_tools())
    assert list(tools) == [config["name"] for config in SHAPES]
    assert {config["name"] for config in SHAPES} <= set(from_function_calls)
    _assert_same_as_fastmcp(tools.values())


def test_a_server_with_its_own_tool_method_still_sees_every_tool():
    seen = []

    class Watching(SMCP):
        def tool(self, *args, **kwargs):
            seen.append(kwargs["description"])
            return super().tool(*args, **kwargs)

    server = Watching(
        name="own",
        tooluniverse_config={},
        auto_expose_tools=False,
        search_enabled=False,
    )
    server._create_mcp_tool_from_tooluniverse(SHAPES[0])
    assert seen == [SHAPES[0]["description"]]


def _answers(server, *calls):
    """(refused, text) of each call, through a real client."""

    async def ask():
        async with Client(server) as client:
            return [
                await client.call_tool(name, arguments, raise_on_error=False)
                for name, arguments in calls
            ]

    return [(r.is_error, r.content[0].text) for r in asyncio.run(ask())]


def test_calls_are_still_checked_against_the_signature(monkeypatch):
    server = _server(SHAPES)
    monkeypatch.setattr(
        server.tooluniverse, "run_one_function", lambda call, **_: call["arguments"]
    )
    good, names, missing, unknown, wrong = _answers(
        server,
        ("simple", {"a": "x", "b": 5, "c": None}),
        ("names", {"title": "t", "from_": "f", "a_b": "g"}),
        ("simple", {}),
        ("simple", {"a": "x", "zz": 1}),
        ("simple", {"a": ["x"]}),
    )
    assert (good[0], json.loads(good[1])) == (False, {"a": "x", "b": 5})
    assert json.loads(names[1]) == {"title": "t", "from": "f", "a-b": "g"}
    assert missing[0] and "Missing required argument" in missing[1]
    assert unknown[0] and "Unexpected keyword argument" in unknown[1]
    assert wrong[0] and "valid string" in wrong[1]


def test_what_a_host_replaces_after_the_start_is_used(monkeypatch):
    """The hosted service puts its own rules in place once the server is built.

    A registered tool that kept the function it found at registration, or that
    could not be changed, would pass every other test and switch those rules off.
    """
    from mcp.types import ToolAnnotations

    config = _config("list_tools", {"a": _STR})
    server = _server([config])
    tu = server.tooluniverse
    tu.all_tools.append(config)
    tu.all_tool_dict["list_tools"] = config

    checked = []

    def refuse(name, arguments, *args, **kwargs):
        checked.append((name, dict(arguments)))
        raise RuntimeError("refused by the host's rules")

    monkeypatch.setattr(tu, "_validate_parameters", refuse)
    ((_, text),) = _answers(server, ("list_tools", {"a": "x"}))
    assert checked == [("list_tools", {"a": "x"})]
    assert "refused by the host's rules" in text

    monkeypatch.setattr(tu, "run_one_function", lambda call, **_: {"host": call})
    ((_, text),) = _answers(server, ("list_tools", {"a": "y"}))
    assert json.loads(text) == {"host": {"name": "list_tools", "arguments": {"a": "y"}}}

    ran = []
    run = FunctionTool.run

    async def host_run(self, arguments):
        ran.append(self.name)
        return await run(self, arguments)

    monkeypatch.setattr(FunctionTool, "run", host_run)
    _answers(server, ("list_tools", {}))
    assert ran == ["list_tools"]

    (tool,) = [
        component
        for component in server.local_provider._components.values()
        if getattr(component, "name", None) == "list_tools"
    ]
    tool.annotations = ToolAnnotations(title="Host title", readOnlyHint=True)
    tool.title = "Host title"
    tool.description = "Host description"
    tool.parameters = {**tool.parameters, "properties": {"a": {"type": "string"}}}
    tool.output_schema = {"type": "object", "properties": {"n": {"type": "integer"}}}

    async def listed():
        async with Client(server) as client:
            return await client.list_tools()

    (seen,) = asyncio.run(listed())
    seen = seen.model_dump(mode="json", by_alias=True)
    assert seen["title"] == seen["annotations"]["title"] == "Host title"
    assert seen["annotations"]["readOnlyHint"] is True
    assert seen["description"] == "Host description"
    assert seen["inputSchema"]["properties"] == {"a": {"type": "string"}}
    assert seen["outputSchema"] == tool.output_schema


def test_a_replaced_search_answers_find_tools(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    server = SMCP(name="x", compact_mode=True, tool_categories=["compact_mode"])

    async def host_search(query, *args, **kwargs):
        return f"host: {query} {args}"

    monkeypatch.setattr(server, "_perform_tool_search", host_search)
    ((refused, text),) = _answers(server, ("find_tools", {"query": "q", "limit": "3"}))
    assert (refused, text) == (False, "host: q (None, 3, True, 'auto')")


def _load_counts(monkeypatch, **options):
    calls = []
    original = ToolUniverse.load_tools

    def counting(self, *args, **kwargs):
        calls.append(kwargs.get("tool_type"))
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ToolUniverse, "load_tools", counting)
    return SMCP(name="compact", compact_mode=True, **options), calls


def test_compact_mode_loads_the_catalogue_once(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    server, calls = _load_counts(monkeypatch)
    assert calls == [None]
    assert set(asyncio.run(server.get_tools())) == {
        "list_tools",
        "grep_tools",
        "get_tool_info",
        "execute_tool",
        "find_tools",
    }


def test_compact_mode_adds_the_categories_that_were_not_selected(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    server, calls = _load_counts(
        monkeypatch, tool_categories=["uniprot", "tool_finder"]
    )
    assert calls == [["uniprot", "tool_finder"], ["compact_mode"]]
    assert "execute_tool" in server.tooluniverse.all_tool_dict


def test_compact_mode_keeps_its_own_tools_over_others_of_the_same_name(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    own = tmp_path / "own.json"
    own.write_text(json.dumps([_config("execute_tool", {})]))
    server, calls = _load_counts(monkeypatch, tool_config_files={"own": str(own)})
    assert calls == [None, ["compact_mode"]]
    assert server.tooluniverse.all_tool_dict["execute_tool"]["type"] != "Any"


def test_compact_mode_asks_remote_servers_again_as_before(tmp_path, monkeypatch):
    """A server that did not answer the first time has two more chances."""
    monkeypatch.chdir(tmp_path)
    asked = []
    monkeypatch.setattr(
        ToolUniverse,
        "_process_mcp_auto_loaders",
        lambda self, *args, **kwargs: asked.append(True),
    )
    own = tmp_path / "lab.json"
    own.write_text(json.dumps([_config("lab", {}) | {"type": "MCPAutoLoaderTool"}]))
    _load_counts(monkeypatch, tool_config_files={"lab": str(own)})
    assert len(asked) == 3
