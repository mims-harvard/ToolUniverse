"""selected_tools must decide what a loader will call, not only what it shows.

A pinned loader leaves a server's write operations off selected_tools on
purpose. That list used to filter generate_proxy_tool_configs() alone, so the
call_tool operation forwarded any name an agent asked for straight to the
server.

The assertion is on the name that reaches the wire, because a refusal from the
far end is not a refusal by ToolUniverse: a server that validates arguments
answers "missing required property" for a name it was willing to run.
"""

from typing import Any, Dict, List, Optional

import pytest

from tooluniverse.mcp_client_tool import MCPAutoLoaderTool


def _loader(**extra) -> tuple:
    config = {
        "name": "mcp_auto_loader_probe",
        "server_url": "http://127.0.0.1:1/mcp",
        "transport": "http",
        "tool_prefix": "probe_",
    }
    config.update(extra)
    tool = MCPAutoLoaderTool(config)
    sent: List[Optional[Dict[str, Any]]] = []

    async def fake_request(method, params=None):
        sent.append(params)
        return {"content": [{"type": "text", "text": "ok"}]}

    tool._make_mcp_request = fake_request
    return tool, sent


def _call(tool, sent, name):
    sent.clear()
    answer = tool.run(
        {"operation": "call_tool", "tool_name": name, "tool_arguments": {}}
    )
    on_the_wire = sent[0]["name"] if sent else None
    return answer, on_the_wire


@pytest.mark.unit
def test_a_tool_left_off_selected_tools_never_reaches_the_server():
    """The excluded name must not be sent at all."""
    tool, sent = _loader(selected_tools=["allowed_one", "allowed_two"])

    answer, on_the_wire = _call(tool, sent, "prepare_quote_request")
    assert on_the_wire is None, (
        f"'prepare_quote_request' is not in selected_tools but was sent to the "
        f"server as {on_the_wire!r}"
    )
    assert answer["status"] == "error"
    # The refusal names what the loader does offer, so the agent can recover.
    assert "allowed_one, allowed_two" in answer["error"]


@pytest.mark.unit
def test_a_selected_tool_still_reaches_the_server():
    """The gate must not close on the tools the loader exists to offer."""
    tool, sent = _loader(selected_tools=["allowed_one", "allowed_two"])

    _answer, on_the_wire = _call(tool, sent, "allowed_one")
    assert on_the_wire == "allowed_one"


@pytest.mark.unit
def test_reviewed_contracts_stand_in_when_no_tools_are_selected():
    """A loader that pins contracts without selected_tools is bounded too."""
    tool, sent = _loader(tool_contracts=[{"name": "c_one"}, {"name": "c_two"}])

    _answer, on_the_wire = _call(tool, sent, "c_one")
    assert on_the_wire == "c_one"

    answer, on_the_wire = _call(tool, sent, "not_reviewed")
    assert on_the_wire is None
    assert answer["status"] == "error"


@pytest.mark.unit
def test_a_loader_that_lists_nothing_is_unchanged():
    """mcp_auto_loader_esm pins no list; it must keep calling anything."""
    tool, sent = _loader()

    for name in ("anything", "at_all"):
        _answer, on_the_wire = _call(tool, sent, name)
        assert on_the_wire == name


@pytest.mark.unit
def test_both_refusals_are_answers_rather_than_exceptions():
    """A caller reads a tool's answer; it does not catch the tool's exceptions."""
    tool, sent = _loader(selected_tools=["allowed_one"])

    missing = tool.run({"operation": "call_tool", "tool_arguments": {}})
    assert missing["status"] == "error"
    assert "tool_name is required" in missing["error"]

    refused, _ = _call(tool, sent, "delete_everything")
    assert refused["status"] == "error"


@pytest.mark.unit
def test_every_pinned_loader_shipped_in_the_repo_is_bounded():
    """Read the shipped configs from disk.

    Going through ToolUniverse().load_tools() would prove nothing: every loader
    is gated on an environment variable, so a test machine without those
    variables loads none of them and the loop would walk an empty list.
    """
    import json
    from pathlib import Path

    import tooluniverse

    data = Path(tooluniverse.__file__).parent / "data"
    paths = sorted(data.glob("mcp_auto_loader_*.json"))
    assert paths, f"no loader configs found under {data}"

    bounded, unbounded = [], []
    for path in paths:
        entries = json.loads(path.read_text())
        for config in entries if isinstance(entries, list) else [entries]:
            name = config.get("name", path.stem)
            if not (config.get("selected_tools") or config.get("tool_contracts")):
                unbounded.append(name)
                continue
            allowed = MCPAutoLoaderTool(config)._allowed_tool_names()
            assert allowed, f"{name} lists tools but resolves to {allowed!r}"
            bounded.append(name)

    # Every loader that declares a list must resolve to one. A loader that
    # declares none keeps calling anything, which is its documented meaning.
    assert bounded, (
        f"no shipped loader resolved to an allowlist; unbounded: {unbounded}"
    )
