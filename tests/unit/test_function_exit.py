"""A served function that calls sys.exit() fails alone.

It used to end the tool server's event loop: every other call got no answer, while
`tu serve --share` went on sharing a computer that no longer had any tools.
"""

from __future__ import annotations

import asyncio
import socket
import subprocess
import sys
import textwrap

import pytest

from tooluniverse.execute_function import ToolUniverse



class Script:
    def run(self, arguments):
        sys.exit("no input file")


class AsyncScript:
    async def run(self, arguments):
        sys.exit(3)


@pytest.mark.parametrize("tool, said", [(Script, "no input file"), (AsyncScript, "code 3")])
@pytest.mark.parametrize("from_async_code", [False, True])
def test_exit_is_an_error_of_that_call(tool, said, from_async_code):
    universe = ToolUniverse(tool_files={}, keep_default_tools=False, load_workspace=False)
    universe.register_custom_tool(
        tool_class=tool, tool_name="script_like", instantiate=True,
        tool_config={"name": "script_like", "type": "script_like", "description": "Run a script.",
                     "parameter": {"type": "object", "properties": {}}})
    call = {"name": "script_like", "arguments": {}}

    if from_async_code:
        async def run():
            return await universe.run(call)

        result = asyncio.run(run())
    else:
        result = universe.run_one_function(call)

    assert "called sys.exit()" in result["error"]
    assert said in result["error"]


SHARE = '''
import socket, sys, time, types
from types import SimpleNamespace

class RelayAgent:
    def __init__(self, *args, **kwargs): pass
    def run_forever(self): time.sleep(60)

relay = types.ModuleType("tuplatform_connect.relay")
relay.RelayAgent, relay.RelayError = RelayAgent, RuntimeError
sys.modules["tuplatform_connect"] = types.ModuleType("tuplatform_connect")
sys.modules["tuplatform_connect.relay"] = relay

from tooluniverse import cli, mcp_tool_registry as registry

def server(port):
    listener = socket.socket(); listener.bind(("127.0.0.1", port)); listener.listen()
    time.sleep(2)
    raise OSError("the server broke")

registry._start_server_for_port = server
cli._connection_key_for_share = lambda *args, **kwargs: "key"
cli._start_remote_tool_server(SimpleNamespace(files=[sys.argv[1]], port=int(sys.argv[2]), host="127.0.0.1",
    name="lab", workers=1, share=True, service="http://127.0.0.1:9", no_browser=True))
'''


def test_sharing_ends_when_the_tool_server_does(tmp_path):
    (tmp_path / "share.py").write_text(SHARE)
    (tmp_path / "my_tool.py").write_text(textwrap.dedent('''
        from tooluniverse.mcp_tool_registry import remote_tool

        @remote_tool
        def predict(sequence: str) -> dict:
            """Score one sequence."""
            return {}
    '''))
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]

    ended = subprocess.run(
        [sys.executable, str(tmp_path / "share.py"), str(tmp_path / "my_tool.py"), str(port)],
        capture_output=True, text=True, timeout=50)

    assert ended.returncode == 1
    assert "the server broke" in ended.stderr
