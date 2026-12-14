"""Strict remote tools must accept every value their input schema advertises."""

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastmcp import Client
from jsonschema import Draft202012Validator
import pytest
import pytest_asyncio

from tooluniverse import ToolUniverse
from tooluniverse import mcp_tool_registry as registry
from tooluniverse.smcp import SMCP

pytestmark = pytest.mark.unit


@pytest_asyncio.fixture
async def strict_server(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[SMCP]:
    monkeypatch.setenv("TOOLUNIVERSE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(registry, "_mcp_tool_registry", {})
    monkeypatch.setattr(registry, "_unported_tools", [])

    @registry.remote_tool
    def echo_any(value: Any) -> dict:
        return {"value": value}

    @registry.remote_tool
    def echo_bare_list(value: list) -> dict:
        return {"value": value}

    @registry.remote_tool
    def echo_any_list(value: list[Any]) -> dict:
        return {"value": value}

    @registry.remote_tool
    def echo_integer(value: int) -> dict:
        return {"value": value}

    @registry.remote_tool
    def echo_nullable_integer(value: int | None = 0) -> dict:
        return {"value": value}

    @registry.remote_tool
    def echo_string(value: str) -> dict:
        return {"value": value}

    @registry.remote_tool
    def echo_integer_list(value: list[int]) -> dict:
        return {"value": value}

    tu = ToolUniverse(tool_files={}, keep_default_tools=False, load_workspace=False)
    for info in registry.get_mcp_tool_registry().values():
        tu.register_custom_tool(
            tool_class=info["class"],
            tool_name=info["type"],
            tool_config={
                "name": info["name"],
                "type": info["type"],
                "description": info["description"],
                "parameter": info["parameter_schema"],
            },
            instantiate=True,
        )
    server = SMCP(
        tooluniverse_config=tu,
        auto_expose_tools=True,
        search_enabled=False,
        persist_oversized_results=False,
        strict_input_schemas=True,
    )
    try:
        yield server
    finally:
        await server.close()
        tu.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("value", ["text", 42, 1.5, True, None, [1, "a"], {"a": 1}])
async def test_required_any_accepts_all_json_types(
    strict_server: SMCP, value: Any
) -> None:
    """The required empty schema includes null without making the input optional."""
    async with Client(strict_server) as client:
        tool = next(
            tool for tool in await client.list_tools() if tool.name == "echo_any"
        )
        schema = tool.model_dump(by_alias=True)["inputSchema"]
        assert schema["properties"]["value"] == {}
        assert schema["required"] == ["value"]
        Draft202012Validator(schema).validate({"value": value})

        result = await client.call_tool("echo_any", {"value": value})
        assert json.loads(result.content[0].text) == {"value": value}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("arguments", "expected"), [({}, 0), ({"value": None}, None), ({"value": 7}, 7)]
)
async def test_nullable_default_applies_only_when_omitted(
    strict_server: SMCP, arguments: dict[str, Any], expected: int | None
) -> None:
    async with Client(strict_server) as client:
        result = await client.call_tool("echo_nullable_integer", arguments)
        assert json.loads(result.content[0].text) == {"value": expected}


@pytest.mark.asyncio
@pytest.mark.parametrize("tool_name", ["echo_bare_list", "echo_any_list"])
async def test_unconstrained_array_items_accept_mixed_json_values(
    strict_server: SMCP, tool_name: str
) -> None:
    """Both omitted items and empty items schemas allow heterogeneous JSON arrays."""
    value = [1, "a", 1.5, True, None, [2], {"key": "value"}]
    async with Client(strict_server) as client:
        tool = next(
            tool for tool in await client.list_tools() if tool.name == tool_name
        )
        schema = tool.model_dump(by_alias=True)["inputSchema"]
        assert schema["properties"]["value"]["type"] == "array"
        assert schema["properties"]["value"].get("items", {}) == {}
        Draft202012Validator(schema).validate({"value": value})

        result = await client.call_tool(tool_name, {"value": value})
        assert json.loads(result.content[0].text) == {"value": value}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("tool_name", "arguments"),
    [
        ("echo_any", {}),
        ("echo_integer", {"value": "1"}),
        ("echo_integer", {"value": True}),
        ("echo_integer", {"value": None}),
        ("echo_string", {"value": 1}),
        ("echo_integer_list", {"value": ["1"]}),
        ("echo_integer_list", {"value": [True]}),
        ("echo_bare_list", {"value": "not an array"}),
        ("echo_any_list", {"value": {"not": "an array"}}),
    ],
)
async def test_explicit_types_and_required_inputs_remain_strict(
    strict_server: SMCP, tool_name: str, arguments: dict[str, Any]
) -> None:
    """Unconstrained values do not loosen required fields or explicit scalar types."""
    async with Client(strict_server) as client:
        result = await client.call_tool(tool_name, arguments, raise_on_error=False)
        assert result.is_error
        assert "validation error" in result.content[0].text
