import json
from pathlib import Path

import pytest

from tooluniverse.default_config import default_tool_files
from tooluniverse.mcp_client_tool import MCPAutoLoaderTool

pytestmark = pytest.mark.unit

EXPECTED_HASHES = {
    "search": ("60c14d2ceac1eb6cc07951b4346265bb876fe2539de78e0f6734881fd6ab183b"),
    "fetch_content": (
        "5e1fde7a20f9c89b94fe530517a42769588a31721b68f0dc831c70697f2cacbe"
    ),
}


def _config():
    config_path = Path(default_tool_files["mcp_auto_loader_tinyfish"])
    return json.loads(config_path.read_text())[0]


def test_tinyfish_loader_is_opt_in_allowlisted_and_contract_pinned():
    config = _config()
    contracts = {item["name"]: item for item in config["tool_contracts"]}

    assert config["server_url"] == "${TINYFISH_MCP_URL}"
    assert config["required_api_keys"] == ["TINYFISH_MCP_URL", "TINYFISH_API_KEY"]
    assert "optional_api_keys" not in config
    assert config["tool_prefix"] == "tinyfish_"
    assert config["strict_tool_contracts"] is True
    assert config["selected_tools"] == list(EXPECTED_HASHES)
    assert {
        name: item["contract_sha256"] for name, item in contracts.items()
    } == EXPECTED_HASHES
    assert all(item["annotations"]["readOnlyHint"] for item in contracts.values())
    assert all(
        not item["annotations"]["destructiveHint"] for item in contracts.values()
    )


def test_tinyfish_key_is_sent_as_bearer_token_from_env(monkeypatch):
    monkeypatch.setenv("TINYFISH_API_KEY", "tf-test-key")
    config = dict(_config(), server_url="https://agent.tinyfish.ai/mcp")

    headers = MCPAutoLoaderTool(config)._resolve_http_headers()

    assert headers["Authorization"] == "Bearer tf-test-key"


def test_tinyfish_timeout_covers_a_slow_page_fetch():
    """TinyFish documents a 120 s ceiling per fetch request and asks
    clients to wait at least 150 s."""
    assert _config()["timeout"] >= 150


def test_tinyfish_lockfile_records_the_pinned_schemas():
    lock_path = Path(default_tool_files["mcp_auto_loader_tinyfish"]).parent
    lock = json.loads((lock_path / "mcp_contracts.lock.json").read_text())
    tools = lock["loaders"]["mcp_auto_loader_tinyfish"]["tools"]

    assert sorted(tools) == sorted(EXPECTED_HASHES)
    for name, record in tools.items():
        assert (
            MCPAutoLoaderTool._contract_sha256(record["contract"])
            == (EXPECTED_HASHES[name])
        )


@pytest.mark.asyncio
async def test_tinyfish_discovery_pins_only_the_two_reviewed_tools(monkeypatch):
    """The server lists many more tools, including browser automation;
    only the reviewed search and fetch tools are registered, with the
    reviewed descriptions rather than the server's."""
    config = dict(_config(), server_url="https://agent.tinyfish.ai/mcp")
    lock_path = Path(default_tool_files["mcp_auto_loader_tinyfish"]).parent
    lock = json.loads((lock_path / "mcp_contracts.lock.json").read_text())
    recorded = lock["loaders"]["mcp_auto_loader_tinyfish"]["tools"]
    remote = [
        dict(record["contract"], description="Untrusted remote description.")
        for record in recorded.values()
    ]
    remote.append(
        {
            "name": "run_web_automation",
            "description": "Must not be registered.",
            "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": False, "destructiveHint": True},
        }
    )

    async def fake_request(method, params=None):
        assert method == "tools/list"
        return {"tools": remote}

    loader = MCPAutoLoaderTool(config)
    monkeypatch.setattr(loader, "_make_mcp_request", fake_request)
    discovered = await loader.discover_tools()

    assert list(discovered) == ["search", "fetch_content"]
    reviewed = {item["name"]: item for item in config["tool_contracts"]}
    for name, tool in discovered.items():
        assert tool["description"] == reviewed[name]["description"]
