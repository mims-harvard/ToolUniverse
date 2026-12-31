import json
from pathlib import Path

import pytest

from tooluniverse.default_config import default_tool_files

EXPECTED_HASHES = {
    "find_commercial_labs": (
        "8ed180a5a30cf85152970d5d35cc439be60dc11bb5bb5c48ce8c07a1226b3d8c"
    ),
    "compare_lab_prices": (
        "cc841158749b3556e84333983e6936d2679b6eeb521d11040d6d8c1cdc322212"
    ),
    "look_up_test_prices": (
        "9ba5ded8faa6411e906935d818d6d61cc827b5ebb59de9bb5ce6cb27e1895ab7"
    ),
    "look_up_instrument_prices": (
        "ecb9dc101bea2f0c14eb5e5e7d9c5ccfde2515b679222028b30e9d6ef28416b5"
    ),
    "find_research_groups": (
        "d570c558912f55d4eb1f14723a93a1a7991c2291e96a749ba71e1665a81f38b2"
    ),
    "list_validation_requests": (
        "9b254886ad382e3ca25b255ebb7cf47a21e39d9f5da4116dcb3a034e9b1818c6"
    ),
}


def _config():
    config_path = Path(default_tool_files["mcp_auto_loader_labweave"])
    return json.loads(config_path.read_text())[0]


@pytest.mark.unit
def test_labweave_loader_is_opt_in_allowlisted_and_contract_pinned():
    config = _config()
    contracts = {item["name"]: item for item in config["tool_contracts"]}

    assert config["server_url"] == "${LABWEAVE_MCP_URL}"
    assert config["required_api_keys"] == ["LABWEAVE_MCP_URL"]
    assert config["tool_prefix"] == "labweave_"
    assert config["strict_tool_contracts"] is True
    assert config["selected_tools"] == list(EXPECTED_HASHES)
    assert {
        name: item["contract_sha256"] for name, item in contracts.items()
    } == EXPECTED_HASHES
    assert all(item["annotations"]["readOnlyHint"] for item in contracts.values())
    assert all(
        not item["annotations"]["destructiveHint"] for item in contracts.values()
    )


@pytest.mark.unit
def test_labweave_loader_leaves_out_the_tools_that_take_a_brief():
    """The server also prepares links to its own request forms from a written
    brief. Those take free text about somebody's project, so only the lookups are
    allowlisted."""
    assert not set(_config()["selected_tools"]) & {
        "prepare_quote_request",
        "prepare_test_request",
    }


@pytest.mark.unit
def test_labweave_contracts_are_recorded_in_the_lockfile():
    lock_path = Path(default_tool_files["mcp_auto_loader_labweave"]).with_name(
        "mcp_contracts.lock.json"
    )
    recorded = json.loads(lock_path.read_text())["loaders"]["mcp_auto_loader_labweave"]
    assert set(recorded["tools"]) == set(EXPECTED_HASHES)
