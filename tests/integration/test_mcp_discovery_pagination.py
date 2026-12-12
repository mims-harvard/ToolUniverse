"""Discovery must exhaust a real MCP server's pages before caching or registering."""

import asyncio
import socket

import pytest
import pytest_asyncio
import uvicorn
from fastmcp import FastMCP
from fastmcp.server.middleware import Middleware

from tooluniverse.execute_function import ToolUniverse
from tooluniverse.mcp_client_tool import MCPAutoLoaderTool, MCPClientTool

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


@pytest_asyncio.fixture
async def paged_server():
    """Serve the real MCP protocol on loopback, without external services."""
    mcp = FastMCP("Paginated discovery", list_page_size=1)
    app = mcp.http_app(path="/mcp", stateless_http=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(128)
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", lifespan="on"))
        task = asyncio.create_task(server.serve(sockets=[sock]))

        async def wait_for_start():
            while not server.started:
                if task.done():
                    await task
                await asyncio.sleep(0.01)

        try:
            await asyncio.wait_for(wait_for_start(), timeout=10)
            yield (
                mcp,
                {
                    "name": "paged",
                    "server_url": f"http://127.0.0.1:{sock.getsockname()[1]}/mcp",
                },
            )
        finally:
            server.should_exit = True
            await asyncio.wait_for(task, timeout=10)


def populate_server(server, count):
    """Register identical-size catalogs for each paginated MCP discovery API."""
    names = ["alpha", "beta", "gamma"][:count]
    for name in names:

        async def echo(value: str) -> str:
            return value

        async def resource() -> str:
            return "resource body"

        async def prompt(topic: str) -> str:
            return f"Explain {topic}"

        server.tool(echo, name=name)
        server.resource(f"data:///{name}")(resource)
        server.prompt(prompt, name=name)
    return names


@pytest.mark.parametrize("count", [0, 1, 3])
@pytest.mark.parametrize(
    ("method", "key"),
    [("list_tools", "name"), ("list_resources", "uri"), ("list_prompts", "name")],
)
async def test_discovery_reads_all_pages_before_caching(
    paged_server, count, method, key
):
    """Empty, single-page and multi-page catalogs have the same public shape."""
    server, config = paged_server
    names = populate_server(server, count)
    expected = [f"data:///{name}" for name in names] if key == "uri" else names
    client = MCPClientTool(config)

    result = await getattr(client, method)()

    assert [item[key] for item in result] == expected
    assert await getattr(client, method)() is result


async def test_autoloader_registers_and_calls_a_selected_later_page_tool(paged_server):
    """An explicit selection on the third page remains available to the agent."""
    server, config = paged_server
    populate_server(server, 3)
    loader = MCPAutoLoaderTool(
        {**config, "selected_tools": ["gamma"], "normalize_mcp_result": True}
    )
    engine = ToolUniverse(tool_files={}, keep_default_tools=False)
    try:
        result = await loader.auto_load_and_register(engine)

        assert result["discovered_count"] == 3
        assert result["registered_tools"] == ["mcp_gamma"]
        called = await engine.tools.mcp_gamma(value="third page")
        assert called == {
            "status": "success",
            "data": {"result": "third page"},
            "provenance": {"protocol": "mcp", "tool": "gamma"},
        }
    finally:
        engine.close()


async def test_later_page_failure_does_not_cache_a_partial_tool_catalog(paged_server):
    """A retry after a transient page failure must perform discovery again."""
    server, config = paged_server
    names = populate_server(server, 3)

    class FailOnePage(Middleware):
        requests = 0

        async def on_list_tools(self, context, call_next):
            self.requests += 1
            if self.requests == 2:
                raise RuntimeError("page unavailable")
            return await call_next(context)

    failure = FailOnePage()
    server.add_middleware(failure)
    client = MCPClientTool(config)

    with pytest.raises(Exception):
        await client.list_tools()
    assert failure.requests == 2
    assert [tool["name"] for tool in await client.list_tools()] == names
