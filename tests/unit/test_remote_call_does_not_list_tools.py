"""A call to a remote MCP tool must not download the server's whole tool list.

The MCP library checks each answer against the tool's output schema and, when its
session does not hold that schema, lists every tool of the server first. ToolUniverse
opens a session per call, so every call paid for a listing although loading the server
had already returned the schema.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
import types

import pytest

from tooluniverse import mcp_client_tool as mct

GOOD = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
OTHER = {"type": "object", "required": ["text"]}


class Engine:
    """The part of ToolUniverse that a loader uses to register its tools."""

    def __init__(self):
        self.callable_functions = {}

    def register_custom_tool(self, tool_class, tool_name, tool_config, instantiate):
        self.callable_functions[tool_name] = tool_class(tool_config)


@pytest.fixture(scope="module")
def server():
    """A local MCP server whose schemas and answers a test can change."""
    uvicorn = pytest.importorskip("uvicorn")
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse, Response
    from starlette.routing import Route

    state = types.SimpleNamespace(
        methods=[], schemas={}, answers={}, second_page=[], url=None
    )

    def tool(name):
        entry = {"name": name, "inputSchema": {"type": "object"}}
        if state.schemas[name] is not None:
            entry["outputSchema"] = state.schemas[name]
        return entry

    async def rpc(request):
        if request.method != "POST":
            return Response(status_code=405)
        message = await request.json()
        method, params = message.get("method"), message.get("params") or {}
        state.methods.append(method)
        if "id" not in message:
            return Response(status_code=202)
        if method == "initialize":
            result = {
                "protocolVersion": params["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "local", "version": "1"},
            }
        elif method == "tools/list":
            if params.get("cursor"):
                result = {"tools": [tool(n) for n in state.second_page]}
            else:
                first = [n for n in state.schemas if n not in state.second_page]
                result = {"tools": [tool(n) for n in first]}
                if state.second_page:
                    result["nextCursor"] = "2"
        else:
            answer = state.answers[params["name"]]
            result = {"content": [{"type": "text", "text": json.dumps(answer)}]}
            if answer is not None:
                result["structuredContent"] = answer
        return JSONResponse({"jsonrpc": "2.0", "id": message["id"], "result": result})

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    app = Starlette(routes=[Route("/mcp", rpc, methods=["GET", "POST", "DELETE"])])
    running = uvicorn.Server(uvicorn.Config(app, log_level="error"))
    thread = threading.Thread(target=running.run, args=([sock],), daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not running.started and time.time() < deadline:
        time.sleep(0.02)
    assert running.started
    state.url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
    yield state
    running.should_exit = True
    thread.join(10)


@pytest.fixture(autouse=True)
def fresh(server):
    server.schemas = {"typed": GOOD, "plain": None}
    server.answers = {"typed": {"n": 1}, "plain": {"any": "thing"}}
    server.second_page = []
    server.methods.clear()


def load(server, **extra):
    loader = mct.MCPAutoLoaderTool(
        {"name": "l", "server_url": server.url, "tool_prefix": "", **extra}
    )
    engine = Engine()
    asyncio.run(loader.auto_load_and_register(engine))
    server.methods.clear()
    return engine.callable_functions


def unloaded(server, name, **extra):
    return mct.MCPProxyTool(
        {"name": name, "server_url": server.url, "target_tool_name": name, **extra}
    )


@pytest.mark.parametrize("name", ["typed", "plain"])
def test_a_loaded_tool_is_called_without_listing(server, name):
    tool = load(server)[name]
    answer = tool.run({})
    assert server.methods.count("tools/call") == 1
    assert "tools/list" not in server.methods
    assert answer == unloaded(server, name).run({})


def test_the_generic_client_does_not_list_again(server):
    client = mct.MCPClientTool({"name": "c", "server_url": server.url})
    client.run({"operation": "list_tools"})
    server.methods.clear()
    client.run({"operation": "call_tool", "tool_name": "typed"})
    assert "tools/call" in server.methods
    assert "tools/list" not in server.methods


def test_a_schema_from_a_config_is_not_taken_for_the_servers(server):
    tool = unloaded(server, "typed", return_schema=OTHER)
    assert tool.run({}) == {"n": 1}
    assert "tools/list" in server.methods


@pytest.mark.parametrize("wrong", [{"n": "text"}, {}, None])
def test_a_wrong_answer_gives_the_same_error(server, wrong):
    tool = load(server)["typed"]
    server.answers["typed"] = wrong
    answer = tool.run({})
    assert answer["status"] == "error"
    assert answer == unloaded(server, "typed").run({})
    assert server.methods.count("tools/call") == 2  # one for each tool


def test_a_schema_changed_after_loading_does_not_fail_a_good_answer(server):
    tool = load(server)["typed"]
    server.schemas["typed"], server.answers["typed"] = OTHER, {"text": "new"}
    assert tool.run({}) == {"text": "new"}
    assert server.methods.count("tools/call") == 1


def test_a_tool_on_a_later_page_is_still_not_checked(server):
    server.second_page = ["typed"]
    server.answers["typed"] = {"n": "text"}
    tool = load(server)["typed"]
    assert tool.run({}) == unloaded(server, "typed").run({}) == {"n": "text"}


def test_the_config_is_left_as_it_was(server):
    config = load(server)["typed"].tool_config
    assert config["return_schema"] == GOOD
    assert not [key for key in config if "server_output" in key]


def test_an_unknown_library_version_is_left_alone():
    async def check(name, result):
        pass

    no_record = types.SimpleNamespace(validate_tool_result=check)
    other_record = types.SimpleNamespace(
        _tool_output_schemas=(), validate_tool_result=check
    )
    no_check = types.SimpleNamespace(_tool_output_schemas={})
    for session in (no_record, other_record, no_check):
        before = dict(vars(session))
        mct._use_known_output_schema(session, "typed", "null")
        assert vars(session) == before
    assert no_check._tool_output_schemas == {}
