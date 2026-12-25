import json
from pathlib import Path

import pytest

from tooluniverse.default_config import default_tool_files

EXPECTED_TOOLS = {
    "analyze_spr_kinetics",
    "analyze_bli_kinetics",
    "analyze_itc_titration",
    "solve_nmr_structure",
    "predict_nmr_spectrum",
    "create_editable_chemistry_artifact",
}

EXPECTED_CONTRACT_HASHES = {
    "analyze_spr_kinetics": (
        "8c3eef4cbe257210e40df3d40a5040e64e0004b7e5ea1e95737a0a228da7418d"
    ),
    "analyze_bli_kinetics": (
        "ed001936ee5646502aac2734e60dcaf08aab45b6e4d1228cbb6bc17b9cc4e6f2"
    ),
    "analyze_itc_titration": (
        "6fa47d837143a3fd816c2a3a2e9ca373e535e3bf4cb4a262fa8b07b16cf79ad8"
    ),
    "solve_nmr_structure": (
        "daf6f91ef2cbdc7dd608e1f7e3757752dcf8806ef10aab51c6224e05178ad27a"
    ),
    "predict_nmr_spectrum": (
        "db34cf2979052fcae4f6a7486afb3e3e72a6733b564122b74b1db3c7361b2ee3"
    ),
    "create_editable_chemistry_artifact": (
        "492b086667ee94cb6a9095396968807c58b495fe526a3f1ffde58272f10f7a71"
    ),
}


@pytest.mark.unit
def test_mymol_loader_is_opt_in_allowlisted_and_contract_pinned():
    """Verify MyMol MCPAutoLoaderTool is opt-in, allowlisted, read-only, and contract-pinned."""
    config_path = Path(default_tool_files["mcp_auto_loader_mymol"])
    config = json.loads(config_path.read_text())[0]

    assert config["server_url"] == "${MYMOL_MCP_URL}"
    assert config["required_api_keys"] == ["MYMOL_MCP_URL"]
    assert config["tool_prefix"] == "mymol_"
    assert config["transport"] == "http"
    assert config["timeout"] == 60
    assert set(config["selected_tools"]) == EXPECTED_TOOLS
    assert len(config["selected_tools"]) == len(EXPECTED_TOOLS)
    assert config["strict_tool_contracts"] is True
    assert "authentication" in config["api_key_info"]["MYMOL_MCP_URL"]["without"]

    contracts = {contract["name"]: contract for contract in config["tool_contracts"]}
    assert set(contracts) == EXPECTED_TOOLS
    assert {
        name: contract["contract_sha256"] for name, contract in contracts.items()
    } == EXPECTED_CONTRACT_HASHES
    assert all(
        contract["annotations"]["readOnlyHint"] for contract in contracts.values()
    )
    assert all(
        not contract["annotations"]["destructiveHint"]
        for contract in contracts.values()
    )


@pytest.mark.unit
def test_mymol_loader_is_present_in_contract_lockfile():
    """Verify every pinned MyMol tool contract is present in mcp_contracts.lock.json."""
    lock_path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "data"
        / "mcp_contracts.lock.json"
    )
    lock = json.loads(lock_path.read_text())
    tools = lock["loaders"]["mcp_auto_loader_mymol"]["tools"]
    assert set(tools) == EXPECTED_TOOLS
