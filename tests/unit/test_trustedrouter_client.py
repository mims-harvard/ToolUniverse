"""TrustedRouter is a provider of its own beside OpenRouter.

The ``openai`` module is replaced by a fake, so no network call is made.
"""

import json
import logging
import sys
from types import SimpleNamespace

import pytest

from tooluniverse.agentic_tool import API_KEY_ENV_VARS, AgenticTool
from tooluniverse.llm_clients import OpenRouterClient, TrustedRouterClient

pytestmark = pytest.mark.unit

_LOG = logging.getLogger("test")


class _RateLimitError(Exception):
    pass


@pytest.fixture
def clients(monkeypatch):
    """Every client the ``openai`` library was asked to build, with its calls."""
    built = []

    def make(**kwargs):
        client = SimpleNamespace(kwargs=kwargs, calls=[])

        def create(**call):
            client.calls.append(call)
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content="summary"))]
            )

        completions = SimpleNamespace(create=create, parse=create)
        client.chat = SimpleNamespace(completions=completions)
        built.append(client)
        return client

    monkeypatch.setitem(
        sys.modules,
        "openai",
        SimpleNamespace(OpenAI=make, RateLimitError=_RateLimitError),
    )
    names = {name for group in API_KEY_ENV_VARS.values() for name in group}
    for prefix in ("OPENROUTER", "TRUSTEDROUTER"):
        for suffix in (
            "SITE_URL",
            "SITE_NAME",
            "DEFAULT_MODEL_LIMITS",
            "MAX_TOKENS_BY_MODEL",
        ):
            names.add(f"{prefix}_{suffix}")
    names |= {
        "AGENTIC_TOOL_FALLBACK_CHAIN",
        "TOOLUNIVERSE_LLM_DEFAULT_PROVIDER",
        "TOOLUNIVERSE_LLM_MODEL_DEFAULT",
        "TOOLUNIVERSE_LLM_CONFIG_MODE",
    }
    for name in names:
        monkeypatch.delenv(name, raising=False)
    return built


def _tool(**configs):
    return AgenticTool(
        {
            "name": "Summarizer",
            "type": "AgenticTool",
            "description": "Summarize text",
            "prompt": "Summarize: {text}",
            "input_arguments": ["text"],
            "parameter": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
            "configs": {"validate_api_key": False, "return_metadata": False, **configs},
        }
    )


def test_a_tool_can_choose_trustedrouter(clients, monkeypatch):
    monkeypatch.setenv("TRUSTEDROUTER_API_KEY", "tr-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    tool = _tool(api_type="TRUSTEDROUTER", model_id="trustedrouter/confidential")
    assert tool.run({"text": "hello"}) == "summary"
    (client,) = clients
    assert client.kwargs["api_key"] == "tr-key"
    assert client.kwargs["base_url"] == "https://api.trustedrouter.com/v1"
    assert client.calls[0]["model"] == "trustedrouter/confidential"
    assert tool.retry_initialization()
    assert clients[-1].kwargs["base_url"] == "https://api.trustedrouter.com/v1"


def test_its_key_alone_is_enough_for_the_default_tools(clients, monkeypatch):
    assert not AgenticTool.has_any_api_keys()
    monkeypatch.setenv("TRUSTEDROUTER_API_KEY", "tr-key")
    assert AgenticTool.has_any_api_keys()
    assert _tool(api_type="CHATGPT", model_id="gpt-4o").run({"text": "a"}) == "summary"
    assert clients[-1].kwargs["api_key"] == "tr-key"


def test_openrouter_is_unchanged(clients, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "or-key")
    monkeypatch.setenv("TRUSTEDROUTER_API_KEY", "tr-key")
    OpenRouterClient("openai/gpt-5", _LOG)
    monkeypatch.setenv("OPENROUTER_SITE_NAME", "Lab")
    monkeypatch.setenv("OPENROUTER_SITE_URL", "https://lab.example")
    OpenRouterClient("openai/gpt-5", _LOG)
    assert [client.kwargs for client in clients] == [
        {
            "base_url": "https://openrouter.ai/api/v1",
            "api_key": "or-key",
            "default_headers": headers,
        }
        for headers in (
            None,
            {"HTTP-Referer": "https://lab.example", "X-Title": "Lab"},
        )
    ]


def test_each_gateway_reads_its_own_settings(clients, monkeypatch):
    monkeypatch.setenv("TRUSTEDROUTER_API_KEY", "tr-key")
    monkeypatch.setenv("OPENROUTER_SITE_NAME", "Lab")
    monkeypatch.setenv("OPENROUTER_MAX_TOKENS_BY_MODEL", json.dumps({"m": 1}))
    client = TrustedRouterClient("m", _LOG)
    assert clients[0].kwargs["default_headers"] == {"X-Title": "ToolUniverse"}
    assert client._resolve_default_max_tokens("m") is None
    monkeypatch.setenv("TRUSTEDROUTER_SITE_NAME", "Mine")
    monkeypatch.setenv("TRUSTEDROUTER_MAX_TOKENS_BY_MODEL", json.dumps({"m": 7}))
    client = TrustedRouterClient("m", _LOG)
    assert clients[1].kwargs["default_headers"] == {"X-Title": "Mine"}
    assert client._resolve_default_max_tokens("m") == 7
