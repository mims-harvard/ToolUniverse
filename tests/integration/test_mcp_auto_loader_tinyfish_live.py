import copy
import json
import os
from pathlib import Path

import pytest

from tooluniverse.default_config import default_tool_files
from tooluniverse.mcp_client_tool import MCPAutoLoaderTool

PUBLIC_ENDPOINT = "https://agent.tinyfish.ai/mcp"


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.mcp
@pytest.mark.asyncio
@pytest.mark.skipif(
    not os.getenv("TINYFISH_API_KEY"), reason="TINYFISH_API_KEY not set"
)
async def test_tinyfish_reviewed_tools_match_live_contract_and_search():
    config_path = Path(default_tool_files["mcp_auto_loader_tinyfish"])
    config = copy.deepcopy(json.loads(config_path.read_text())[0])
    config["server_url"] = PUBLIC_ENDPOINT

    loader = MCPAutoLoaderTool(config)
    tools = await loader.discover_tools()

    assert list(tools) == config["selected_tools"]
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools.values())

    response = await loader.call_tool("search", {"query": "AlphaFold 3 paper"})
    assert not response.get("isError")
