import copy
import json
from pathlib import Path

import pytest

from tooluniverse.default_config import default_tool_files
from tooluniverse.mcp_client_tool import MCPAutoLoaderTool

PUBLIC_ENDPOINT = "https://chemillusion.com/mcp/marketplace/mcp"


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.mcp
@pytest.mark.asyncio
async def test_mymol_reviewed_tools_match_live_contract_and_sample_calls():
    """Verify live MyMol MCP contracts and sample NMR + SPR calls."""
    config_path = Path(default_tool_files["mcp_auto_loader_mymol"])
    config = copy.deepcopy(json.loads(config_path.read_text())[0])
    config["server_url"] = PUBLIC_ENDPOINT

    loader = MCPAutoLoaderTool(config)
    tools = await loader.discover_tools()

    assert set(tools) == set(config["selected_tools"])
    assert all(tool["annotations"]["readOnlyHint"] for tool in tools.values())

    # 1. Deterministic 1H NMR candidate ranking (ethyl acetate vs isomers)
    nmr_response = await loader.call_tool(
        "solve_nmr_structure",
        {
            "peaks": [
                {"center_ppm": 4.12, "integration": 2.0, "multiplicity": "q"},
                {"center_ppm": 2.05, "integration": 3.0, "multiplicity": "s"},
                {"center_ppm": 1.26, "integration": 3.0, "multiplicity": "t"},
            ],
            "candidates": ["CCOC(C)=O", "CCC(=O)OC", "CCCC(=O)O"],
            "formula": "C4H8O2",
        },
    )
    assert not nmr_response.get("isError")
    assert "structuredContent" in nmr_response

    # 2. Shipped Biacore T200 SPR Affinity Screen sample (CC BY 4.0)
    spr_response = await loader.call_tool(
        "analyze_spr_kinetics",
        {"sample": "t200_usp5", "item": "UBT12570"},
    )
    assert not spr_response.get("isError")
    assert "structuredContent" in spr_response
