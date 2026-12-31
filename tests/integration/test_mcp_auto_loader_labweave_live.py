import copy
import json
from pathlib import Path

import pytest

from tooluniverse.default_config import default_tool_files
from tooluniverse.mcp_client_tool import MCPAutoLoaderTool

PUBLIC_ENDPOINT = "https://labweave.co/api/mcp"


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.mcp
@pytest.mark.asyncio
async def test_labweave_reviewed_tools_match_live_contract_and_answer():
    config_path = Path(default_tool_files["mcp_auto_loader_labweave"])
    config = copy.deepcopy(json.loads(config_path.read_text())[0])
    config["server_url"] = PUBLIC_ENDPOINT

    loader = MCPAutoLoaderTool(config)
    tools = await loader.discover_tools()

    assert set(tools) == set(config["selected_tools"])
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools.values())

    herg = await loader.call_tool("look_up_test_prices", {"tests": ["hERG test"]})
    assert not herg.get("isError")
    assert herg["structuredContent"]["tests"][0]["prices"]

    labs = await loader.call_tool(
        "find_commercial_labs", {"service": "Electrophysiology"}
    )
    assert not labs.get("isError")
    assert labs["structuredContent"]["found"] > 0
