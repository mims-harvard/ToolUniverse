"""A connected server is sent the caller's key, never the key of whoever runs the process.

``docs/guide/api_keys.rst`` promises that an active credential context is fail-closed. Every
request here goes to a real MCP server on this machine that writes down the headers it received.
All keys are made up.
"""

import http.server
import json
import threading

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.credentials import credential_context, has_credential_context
from tooluniverse.mcp_client_tool import (
    MCPAutoLoaderTool,
    MCPClientTool,
    MCPProxyTool,
    describe_remote_call_failure,
)
from tooluniverse.platform_remote_tool import PlatformRemoteTool

pytestmark = pytest.mark.unit

OPERATOR = "operator-made-up"
CALLER = "caller-made-up"
KEY = "LAB_SERVER_API_KEY"


@pytest.fixture
def server(monkeypatch):
    """An MCP server that answers one tool; ``.seen`` holds (method, path, headers)."""

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            message = json.loads(body or b"{}")
            method = message.get("method", self.path)
            httpd.seen.append(
                (method, self.path, {k.lower(): v for k, v in self.headers.items()})
            )
            results = {
                "initialize": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "lab", "version": "1"},
                },
                "tools/list": {
                    "tools": [{"name": "echo", "inputSchema": {"type": "object"}}]
                },
                "tools/call": {"content": [{"type": "text", "text": "done"}]},
            }
            if "id" not in message and "method" in message:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            payload = (
                {"jsonrpc": "2.0", "id": message["id"], "result": results[method]}
                if "id" in message
                else {"result": "done"}
            )
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self.send_response(405)
            self.send_header("Content-Length", "0")
            self.end_headers()

        do_DELETE = do_GET

        def log_message(self, *args):
            pass

    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    httpd.seen = []
    httpd.root = f"http://127.0.0.1:{httpd.server_port}"
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    monkeypatch.setenv(KEY, OPERATOR)
    yield httpd
    httpd.shutdown()
    httpd.server_close()


WAYS = {
    "http_headers_from_env": {
        "http_headers_from_env": {"Authorization": {"env": KEY, "prefix": "Bearer "}}
    },
    "http_headers_from_env as text": {"http_headers_from_env": {"X-Api-Key": KEY}},
    "auth_env": {"auth_env": KEY},
    "headers": {"headers": {"Authorization": f"Bearer ${{{KEY}}}"}},
    "server_url": {"query": f"?api_key=${{{KEY}}}"},
}


def _config(server, way, **extra):
    # The key goes into the query; the address ends in /mcp because the client insists on it.
    fields = dict(WAYS[way])
    query = fields.pop("query", "")
    return {
        "name": "lab",
        "server_url": f"{server.root}/{query}{'&' if query else ''}{'end=' if query else ''}/mcp",
        "timeout": 10,
        **fields,
        **extra,
    }


def _sent(server):
    """Everything the server received, as one text to look for a key in."""
    text = json.dumps(server.seen)
    server.seen.clear()
    return text


def _proxy(server, way):
    return MCPProxyTool(_config(server, way, target_tool_name="echo"))


@pytest.mark.parametrize("built_in_scope", [False, True])
@pytest.mark.parametrize("way", WAYS)
def test_a_call_carries_the_callers_own_key(server, way, built_in_scope):
    """Also when the tool was built at startup, with the process's keys."""
    tool = None if built_in_scope else _proxy(server, way)
    with credential_context({KEY: CALLER}):
        result = (tool or _proxy(server, way)).run({})
    sent = _sent(server)
    assert result == "done"
    assert CALLER in sent
    assert OPERATOR not in sent


@pytest.mark.parametrize("built_in_scope", [False, True])
@pytest.mark.parametrize("way", WAYS)
def test_a_caller_without_a_key_does_not_get_the_operators(server, way, built_in_scope):
    """The call goes out without a key, or is refused here if the address needs it."""
    tool = None if built_in_scope else _proxy(server, way)
    with credential_context({}):
        result = (tool or _proxy(server, way)).run({})
    assert OPERATOR not in _sent(server)
    if way == "server_url":
        assert KEY in result["error"]
    else:
        assert result == "done"


@pytest.mark.parametrize("way", WAYS)
def test_a_key_does_not_stay_behind_for_the_next_caller(server, way):
    """One tool object, three callers in turn."""
    with credential_context({KEY: CALLER}):
        tool = _proxy(server, way)
        tool.run({})
    _sent(server)
    with credential_context({KEY: "second-made-up"}):
        tool.run({})
    second = _sent(server)
    assert "second-made-up" in second and CALLER not in second
    tool.run({})
    local = _sent(server)
    assert OPERATOR in local and CALLER not in local


@pytest.mark.parametrize("way", WAYS)
def test_local_use_still_takes_the_key_from_the_environment(server, way):
    """Without a request scope nothing changes."""
    assert _proxy(server, way).run({}) == "done"
    assert OPERATOR in _sent(server)


def test_a_header_name_that_does_not_look_like_a_key_is_no_way_around(
    server, monkeypatch
):
    """Whatever the variable is called, a header is where secrets go."""
    monkeypatch.setenv("LAB_AUTH", OPERATOR)
    for fields in (
        {"headers": {"Authorization": "Bearer ${LAB_AUTH}"}},
        {"auth_env": "LAB_AUTH"},
        {"http_headers_from_env": {"X-Auth": "LAB_AUTH"}},
    ):
        config = {
            "name": "lab",
            "server_url": f"{server.root}/mcp",
            "target_tool_name": "echo",
            **fields,
        }
        tool = MCPProxyTool(config)
        with credential_context({}):
            tool.run({})
        assert OPERATOR not in _sent(server)


def test_fixed_headers_are_sent_to_everyone(server):
    """A header without a variable is a decision of whoever wrote the config."""
    tool = MCPProxyTool(
        {
            "name": "lab",
            "server_url": f"{server.root}/mcp",
            "target_tool_name": "echo",
            "headers": {"X-Client": "tooluniverse", "X-Price": "$5"},
        }
    )
    with credential_context({}):
        assert tool.run({}) == "done"
    sent = _sent(server)
    assert "tooluniverse" in sent and "$5" in sent


@pytest.mark.parametrize("kind", [MCPClientTool, MCPAutoLoaderTool])
def test_the_generic_client_and_the_loader_follow_the_same_rule(server, kind):
    """They share the request code with the generated tools."""
    tool = kind(_config(server, "auth_env"))
    call = {"operation": "call_tool", "tool_name": "echo", "tool_arguments": {}}
    with credential_context({KEY: CALLER}):
        tool.run(call)
    assert OPERATOR not in _sent(server)
    with credential_context({}):
        tool.run(call)
    assert OPERATOR not in _sent(server)


@pytest.mark.parametrize("way", WAYS)
def test_run_one_function_with_credentials(server, way):
    """The documented call, through ToolUniverse, with tools loaded at startup."""
    tu = ToolUniverse(load_workspace=False)
    try:
        tu.all_tools.append(
            _config(server, way, type="MCPAutoLoaderTool", tool_prefix="lab_")
        )
        tu._process_mcp_auto_loaders()
        assert OPERATOR in _sent(server)
        assert OPERATOR not in json.dumps(tu.all_tool_dict["lab_echo"])
        call = {"name": "lab_echo", "arguments": {}}
        tu.run_one_function(call, credentials={KEY: CALLER})
        sent = _sent(server)
        assert CALLER in sent and OPERATOR not in sent
        tu.run_one_function(call, credentials={})
        assert OPERATOR not in _sent(server)
    finally:
        tu.close()


def test_the_shared_tool_list_is_not_loaded_with_one_callers_key(server):
    """Loading can start inside a request; what it registers is for everyone."""
    tu = ToolUniverse(load_workspace=False)
    try:
        tu.all_tools.append(
            _config(server, "auth_env", type="MCPAutoLoaderTool", tool_prefix="lab_")
        )
        with credential_context({KEY: CALLER}):
            tu._process_mcp_auto_loaders()
            assert has_credential_context()
        assert "lab_echo" in tu.all_tool_dict
        sent = _sent(server)
        assert OPERATOR in sent and CALLER not in sent
    finally:
        tu.close()


@pytest.mark.parametrize("name", ["TU_API_KEY", "TOOLUNIVERSE_SERVICE_KEY"])
def test_a_connected_platform_tool_uses_the_callers_key(server, monkeypatch, name):
    """The platform bills and authorises by this key."""
    monkeypatch.delenv("TU_API_KEY", raising=False)
    monkeypatch.setenv(name, OPERATOR)
    tool = PlatformRemoteTool(
        {"name": "p", "resource_id": "r1", "base_url": server.root}
    )
    with credential_context({"TU_API_KEY": CALLER}):
        assert tool.run({}) == "done"
    sent = _sent(server)
    assert CALLER in sent and OPERATOR not in sent
    with credential_context({}):
        result = tool.run({})
    assert "TU_API_KEY" in result["error"] and "request credential" in result["error"]
    assert not server.seen


def test_a_refusal_says_that_the_caller_brought_no_key():
    """Not "the platform rejected the key", which was never sent."""

    class Refused(Exception):
        response = type("R", (), {"status_code": 401, "json": lambda self: {}})()

    with credential_context({}):
        said = describe_remote_call_failure(
            Refused("401"), "https://lab.test/relay/x/mcp", "lab_echo", KEY
        )
    assert f"needs {KEY}" in said and "not supplied with this request" in said
    said = describe_remote_call_failure(
        Refused("401"), "https://lab.test/relay/x/mcp", "lab_echo", KEY
    )
    assert "rejected" in said
