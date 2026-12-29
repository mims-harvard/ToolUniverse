#!/usr/bin/env python3
"""
Unit tests for WebSearchTool failure and fallback behavior.
"""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse import credential_context, web_search_tool
from tooluniverse.mcp_client_tool import BaseMCPClient
from tooluniverse.web_search_tool import (
    WebAPIDocumentationSearchTool,
    WebSearchTool,
)


def _new_tool():
    return WebSearchTool({"name": "web_search", "parameter": {"type": "object"}})


def _new_api_docs_tool():
    return WebAPIDocumentationSearchTool(
        {
            "name": "web_api_documentation_search",
            "parameter": {"type": "object"},
        }
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    ("server_url", "expected_endpoint"),
    [
        ("https://search.parallel.ai/mcp", "https://search.parallel.ai/mcp"),
        ("https://example.com/mcp/", "https://example.com/mcp/"),
        ("https://example.com", "https://example.com/mcp/"),
    ],
)
def test_mcp_endpoint_preserves_configured_slash_shape(server_url, expected_endpoint):
    client = BaseMCPClient(server_url)

    assert client._get_mcp_endpoint("") == expected_endpoint


@pytest.mark.unit
def test_web_search_success_includes_backend_metadata(monkeypatch):
    tool = _new_tool()

    def fake_search(*args, **kwargs):
        return [
            {
                "title": "Result A",
                "url": "https://example.org",
                "snippet": "snippet",
                "rank": 1,
            }
        ]

    monkeypatch.setattr(tool, "_search_with_ddgs", fake_search)
    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["status"] == "success"
    assert result["data"]["total_results"] == 1
    assert result["data"]["backend_used"] in result["data"]["attempted_backends"]


@pytest.mark.unit
def test_web_search_returns_clean_empty_results_on_backend_failure(monkeypatch):
    tool = _new_tool()

    def always_fail(*args, **kwargs):
        raise RuntimeError("simulated search failure")

    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["status"] == "success"
    assert result["data"]["total_results"] == 0
    assert result["data"]["results"] == []
    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert "auto" in result["data"]["provider_errors"]
    assert "simulated search failure" in result["data"]["provider_errors"]["auto"]


@pytest.mark.unit
def test_web_search_empty_result_without_provider_error(monkeypatch):
    tool = _new_tool()

    monkeypatch.setattr(tool, "_search_with_ddgs", lambda **kwargs: [])
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", lambda **kwargs: [])
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", lambda **kwargs: [])

    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["status"] == "success"
    assert result["data"]["backend_used"] == "empty"
    assert result["data"]["total_results"] == 0
    assert (
        "provider_errors" not in result["data"] or not result["data"]["provider_errors"]
    )


@pytest.mark.unit
def test_web_search_falls_back_to_http_provider(monkeypatch):
    tool = _new_tool()

    def ddgs_fail(*args, **kwargs):
        raise RuntimeError("ddgs failed")

    def duck_success(*args, **kwargs):
        return [
            {
                "title": "Fallback Result",
                "url": "https://fallback.example",
                "snippet": "from fallback",
                "rank": 1,
            }
        ]

    monkeypatch.setattr(tool, "_search_with_ddgs", ddgs_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", duck_success)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", lambda **kwargs: [])

    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["status"] == "success"
    assert result["data"]["total_results"] == 1
    assert result["data"]["backend_used"] == "duckduckgo_html"
    assert "provider_errors" in result["data"]
    assert "auto" in result["data"]["provider_errors"]


@pytest.mark.unit
def test_duckduckgo_redirect_preserves_percent_encoded_destination_query(monkeypatch):
    """parse_qs decodes uddg once; a second decode changes the destination."""
    tool = _new_tool()

    class FakeResponse:
        text = (
            '<a class="result__a" '
            'href="/l/?uddg=https%3A%2F%2Fexample.org%2Fsearch%3Fq%3Da%252Bb">'
            "Result</a>"
        )

        def raise_for_status(self):
            return None

    monkeypatch.setattr(
        web_search_tool.requests, "get", lambda *args, **kwargs: FakeResponse()
    )

    results = tool._search_with_duckduckgo_html("query", max_results=1)

    assert results[0]["url"] == "https://example.org/search?q=a%2Bb"


@pytest.mark.unit
def test_parallel_search_uses_mcp_and_normalizes_structured_results(monkeypatch):
    calls = {}

    class FakeMCPClient:
        def __init__(self, server_url, transport, timeout):
            calls["init"] = {
                "server_url": server_url,
                "transport": transport,
                "timeout": timeout,
            }

        async def _make_mcp_request(self, method, params):
            calls["request"] = {"method": method, "params": params}
            return {
                "isError": False,
                "structuredContent": {
                    "results": [
                        {
                            "title": "First result",
                            "url": "https://example.com/first",
                            "excerpts": ["First excerpt.", "Second excerpt."],
                        },
                        {
                            "title": None,
                            "url": "https://example.com/second",
                            "excerpts": ["Unused because of max_results."],
                        },
                    ]
                },
            }

        def _run_with_cleanup(self, async_func):
            import asyncio

            return asyncio.run(async_func())

    monkeypatch.setattr(web_search_tool, "BaseMCPClient", FakeMCPClient)

    results = _new_tool()._search_with_parallel("test query", max_results=1)

    assert calls["init"] == {
        "server_url": "https://search.parallel.ai/mcp",
        "transport": "http",
        "timeout": 30,
    }
    assert calls["request"] == {
        "method": "tools/call",
        "params": {
            "name": "web_search",
            "arguments": {
                "objective": "test query",
                "search_queries": ["test query"],
            },
        },
    }
    assert results == [
        {
            "title": "First result",
            "url": "https://example.com/first",
            "snippet": "First excerpt.\n\nSecond excerpt.",
            "rank": 1,
        }
    ]


@pytest.mark.unit
@pytest.mark.parametrize(
    "response",
    [
        {"isError": True},
        {"isError": False},
        {"isError": False, "structuredContent": {"results": {}}},
    ],
)
def test_parallel_search_rejects_error_or_malformed_mcp_responses(
    monkeypatch, response
):
    class FakeMCPClient:
        def __init__(self, *args, **kwargs):
            pass

        async def _make_mcp_request(self, method, params):
            return response

        def _run_with_cleanup(self, async_func):
            import asyncio

            return asyncio.run(async_func())

    monkeypatch.setattr(web_search_tool, "BaseMCPClient", FakeMCPClient)

    with pytest.raises(RuntimeError):
        _new_tool()._search_with_parallel("test query", max_results=2)


@pytest.mark.unit
def test_parallel_search_skips_malformed_items_and_reassigns_ranks(monkeypatch):
    class FakeMCPClient:
        def __init__(self, *args, **kwargs):
            pass

        async def _make_mcp_request(self, method, params):
            return {
                "isError": False,
                "structured_content": {
                    "results": [
                        None,
                        {},
                        {"url": ""},
                        {
                            "title": None,
                            "url": "https://example.com/valid",
                            "excerpts": ["Valid excerpt.", 7],
                        },
                        {
                            "title": 12,
                            "url": "https://example.com/second",
                            "excerpts": "not a list",
                        },
                    ]
                },
            }

        def _run_with_cleanup(self, async_func):
            import asyncio

            return asyncio.run(async_func())

    monkeypatch.setattr(web_search_tool, "BaseMCPClient", FakeMCPClient)

    results = _new_tool()._search_with_parallel("test query", max_results=2)

    assert results == [
        {
            "title": "",
            "url": "https://example.com/valid",
            "snippet": "Valid excerpt.",
            "rank": 1,
        },
        {
            "title": "",
            "url": "https://example.com/second",
            "snippet": "",
            "rank": 2,
        },
    ]


@pytest.mark.unit
def test_parallel_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_parallel",
        lambda **kwargs: [
            {
                "title": "Parallel result",
                "url": "https://example.com",
                "snippet": "excerpt",
                "rank": 1,
            }
        ],
    )

    result = tool.run(
        {
            "query": "test query",
            "backend": "parallel",
            "region": "us-en",
            "safesearch": "moderate",
        }
    )

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "parallel"
    assert result["data"]["attempted_backends"] == ["parallel"]
    assert "search.parallel.ai/mcp" in result["data"]["provider_notice"]
    assert "patient-identifying" in result["data"]["provider_notice"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("control", "value"),
    [("region", "cn-zh"), ("safesearch", "off")],
)
def test_parallel_backend_rejects_unsupported_controls(monkeypatch, control, value):
    tool = _new_tool()

    def unexpected_parallel_call(**kwargs):
        raise AssertionError("Unsupported controls must fail before transmission")

    monkeypatch.setattr(tool, "_search_with_parallel", unexpected_parallel_call)

    result = tool.run(
        {"query": "sensitive query", "backend": "parallel", control: value}
    )

    assert result["status"] == "error"
    assert control in result["error"]
    assert "does not support" in result["error"]


@pytest.mark.unit
def test_parallel_backend_failure_falls_back_to_auto(monkeypatch):
    tool = _new_tool()

    def parallel_fail(**kwargs):
        raise RuntimeError("parallel failed")

    monkeypatch.setattr(tool, "_search_with_parallel", parallel_fail)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Fallback result",
                "url": "https://fallback.example",
                "snippet": "from DDGS",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "test query", "backend": "parallel"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "auto"
    assert result["data"]["attempted_backends"] == ["parallel", "auto"]
    assert result["data"]["provider_errors"]["parallel"] == "parallel failed"
    assert "search.parallel.ai/mcp" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_parallel_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_parallel", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    result = tool.run({"query": "test query", "backend": "parallel"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert result["data"]["attempted_backends"][0] == "parallel"
    assert "search.parallel.ai/mcp" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_auto_backend_does_not_call_parallel(monkeypatch):
    tool = _new_tool()

    def unexpected_parallel_call(**kwargs):
        raise AssertionError("Parallel must remain opt-in")

    monkeypatch.setattr(tool, "_search_with_parallel", unexpected_parallel_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Default result",
                "url": "https://default.example",
                "snippet": "from default chain",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "duckduckgo"
    assert "parallel" not in result["data"]["attempted_backends"]
    assert "provider_notice" not in result["data"]


@pytest.mark.unit
def test_api_documentation_search_enhances_query_once_without_mutating_input(
    monkeypatch,
):
    tool = _new_api_docs_tool()
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return (
            [
                {
                    "title": "FastMCP Client",
                    "url": "https://gofastmcp.com/clients/client",
                    "snippet": "Client documentation",
                    "rank": 1,
                }
            ],
            "parallel",
            ["parallel"],
            None,
            {},
        )

    monkeypatch.setattr(tool, "_search_with_fallback", fake_search)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)
    arguments = {
        "query": "FastMCP Client",
        "focus": "api_docs",
        "backend": "parallel",
        "max_results": 4,
    }
    original_arguments = dict(arguments)

    result = tool.run(arguments)

    expected_query = '"FastMCP Client" API documentation official docs'
    assert captured["query"] == expected_query
    assert result["status"] == "success"
    assert result["data"]["query"] == expected_query
    assert result["data"]["enhanced_query"] == expected_query
    assert result["data"]["search_type"] == "api_documentation"
    assert result["data"]["focus"] == "api_docs"
    assert arguments == original_arguments


# --------------------------------------------------------------------------- #
# SerpBase backend
# --------------------------------------------------------------------------- #

# Fixture shape from SerpBase's own documented example response
# (https://serpbase.dev/docs), verified live against the real endpoint's
# auth-error shape (200 OK + "error" field, not a 401) but not against a
# real successful response -- no API key was available to confirm this.
_SERPBASE_DOCUMENTED_RESPONSE = {
    "status": 1000,
    "request_id": "test-request-id",
    "elapsed_ms": 120,
    "credits_charged": 1,
    "search_type": "search",
    "query": "python asyncio",
    "page": 1,
    "organic": [
        {
            "rank": 1,
            "title": "asyncio — Asynchronous I/O",
            "link": "https://docs.python.org/3/library/asyncio.html",
            "snippet": "asyncio is a library to write concurrent code.",
        }
    ],
}


class _FakeSerpBaseResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


@pytest.mark.unit
def test_serpbase_search_requires_api_key(monkeypatch):
    monkeypatch.delenv("SERPBASE_API_KEY", raising=False)
    tool = _new_tool()

    with pytest.raises(RuntimeError, match="SERPBASE_API_KEY"):
        tool._search_with_serpbase(query="test", max_results=5)


@pytest.mark.unit
def test_serpbase_search_parses_documented_response_shape(monkeypatch):
    monkeypatch.setenv("SERPBASE_API_KEY", "test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        return _FakeSerpBaseResponse(_SERPBASE_DOCUMENTED_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_serpbase(
        query="python asyncio", max_results=5, region="us-en"
    )

    assert captured["url"] == "https://api.serpbase.dev/google/search"
    assert captured["json"] == {"q": "python asyncio", "gl": "us", "hl": "en"}
    assert captured["headers"] == {"X-API-Key": "test-key"}
    assert results == [
        {
            "title": "asyncio — Asynchronous I/O",
            "url": "https://docs.python.org/3/library/asyncio.html",
            "snippet": "asyncio is a library to write concurrent code.",
            "rank": 1,
        }
    ]


@pytest.mark.unit
def test_serpbase_search_splits_region_into_gl_and_hl(monkeypatch):
    monkeypatch.setenv("SERPBASE_API_KEY", "test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeSerpBaseResponse({"organic": []})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_serpbase(query="x", max_results=1, region="cn-zh")

    assert captured["json"]["gl"] == "cn"
    assert captured["json"]["hl"] == "zh"


@pytest.mark.unit
def test_serpbase_search_raises_on_error_field_even_with_200(monkeypatch):
    """SerpBase returns HTTP 200 even for auth failures, with the failure in
    the JSON body's `error` field -- confirmed live against the real API."""
    monkeypatch.setenv("SERPBASE_API_KEY", "wrong-key")

    def fake_post(*args, **kwargs):
        return _FakeSerpBaseResponse({"error": "unauthorized", "status": 1001})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError, match="unauthorized"):
        _new_tool()._search_with_serpbase(query="x", max_results=1)


@pytest.mark.unit
def test_serpbase_search_raises_on_missing_organic_key(monkeypatch):
    monkeypatch.setenv("SERPBASE_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return _FakeSerpBaseResponse({"status": 1000, "query": "x"})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError, match="organic"):
        _new_tool()._search_with_serpbase(query="x", max_results=1)


@pytest.mark.unit
def test_serpbase_search_skips_malformed_items_and_falls_back_to_url_field(
    monkeypatch,
):
    monkeypatch.setenv("SERPBASE_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return _FakeSerpBaseResponse(
            {
                "organic": [
                    "not a dict",
                    {"title": "No link at all"},
                    {"title": "Uses url not link", "url": "https://example.com/u"},
                    {"title": "Real result", "link": "https://example.com/real"},
                ]
            }
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_serpbase(query="x", max_results=10)

    assert [r["url"] for r in results] == [
        "https://example.com/u",
        "https://example.com/real",
    ]
    assert [r["rank"] for r in results] == [1, 2]


@pytest.mark.unit
def test_serpbase_search_truncates_to_max_results(monkeypatch):
    monkeypatch.setenv("SERPBASE_API_KEY", "test-key")

    def fake_post(*args, **kwargs):
        return _FakeSerpBaseResponse(
            {
                "organic": [
                    {"title": f"Result {i}", "link": f"https://example.com/{i}"}
                    for i in range(10)
                ]
            }
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_serpbase(query="x", max_results=3)

    assert len(results) == 3


@pytest.mark.unit
def test_serpbase_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_serpbase",
        lambda **kwargs: [
            {
                "title": "SerpBase result",
                "url": "https://example.com",
                "snippet": "excerpt",
                "rank": 1,
            }
        ],
    )

    result = tool.run(
        {
            "query": "test query",
            "backend": "serpbase",
            "region": "us-en",
            "safesearch": "moderate",
        }
    )

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "serpbase"
    assert result["data"]["attempted_backends"] == ["serpbase"]
    assert "api.serpbase.dev" in result["data"]["provider_notice"]
    assert "patient-identifying" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_serpbase_backend_rejects_unsupported_safesearch_control(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Unsupported controls must fail before transmission")

    monkeypatch.setattr(tool, "_search_with_serpbase", unexpected_call)

    result = tool.run(
        {"query": "sensitive query", "backend": "serpbase", "safesearch": "off"}
    )

    assert result["status"] == "error"
    assert "safesearch" in result["error"]
    assert "does not support" in result["error"]


@pytest.mark.unit
def test_serpbase_backend_accepts_non_default_region(monkeypatch):
    """Unlike Parallel, SerpBase supports region -- only safesearch is rejected."""
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_serpbase",
        lambda **kwargs: [
            {"title": "R", "url": "https://example.com", "snippet": "", "rank": 1}
        ],
    )

    result = tool.run({"query": "test query", "backend": "serpbase", "region": "cn-zh"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "serpbase"


@pytest.mark.unit
def test_serpbase_backend_failure_falls_back_to_auto(monkeypatch):
    tool = _new_tool()

    def serpbase_fail(**kwargs):
        raise RuntimeError("serpbase failed")

    monkeypatch.setattr(tool, "_search_with_serpbase", serpbase_fail)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Fallback result",
                "url": "https://fallback.example",
                "snippet": "from DDGS",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "test query", "backend": "serpbase"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "auto"
    assert result["data"]["attempted_backends"] == ["serpbase", "auto"]
    assert result["data"]["provider_errors"]["serpbase"] == "serpbase failed"
    assert "api.serpbase.dev" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_serpbase_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_serpbase", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    result = tool.run({"query": "test query", "backend": "serpbase"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert result["data"]["attempted_backends"][0] == "serpbase"
    assert "api.serpbase.dev" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_auto_backend_does_not_call_serpbase(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("SerpBase must remain opt-in")

    monkeypatch.setattr(tool, "_search_with_serpbase", unexpected_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Default result",
                "url": "https://default.example",
                "snippet": "from default chain",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "duckduckgo"
    assert "serpbase" not in result["data"]["attempted_backends"]
    assert "provider_notice" not in result["data"]


# Fixture shape from a live keyless call to https://api.firecrawl.dev/v2/search
# on 2026-09-21 (success envelope, `data.web` items, `creditsUsed`, `id`).
# The `id` below is a placeholder, not a real request id.
_FIRECRAWL_LIVE_RESPONSE = {
    "success": True,
    "data": {
        "web": [
            {
                "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
                "title": "Event Loop — Python 3 documentation",
                "description": "The event loop is the core of every asyncio application.",
                "position": 1,
            }
        ]
    },
    "creditsUsed": 2,
    "id": "00000000-0000-7000-8000-000000000000",
}


class _FakeFirecrawlResponse:
    def __init__(self, payload, status_code=200, reason=""):
        self._payload = payload
        self.status_code = status_code
        self.reason = reason

    def json(self):
        return self._payload


@pytest.mark.unit
def test_firecrawl_search_works_without_api_key(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _FakeFirecrawlResponse(_FIRECRAWL_LIVE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_firecrawl(
        query="python asyncio event loop", max_results=5
    )

    assert captured["url"] == "https://api.firecrawl.dev/v2/search"
    assert captured["json"] == {
        "query": "python asyncio event loop",
        "limit": 5,
        "sources": ["web"],
        "country": "US",
        "highlights": False,
        "safe": True,
    }
    assert captured["headers"] == {}
    assert captured["timeout"] == 30
    assert results == [
        {
            "title": "Event Loop — Python 3 documentation",
            "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
            "snippet": "The event loop is the core of every asyncio application.",
            "rank": 1,
        }
    ]


@pytest.mark.unit
def test_firecrawl_search_sends_bearer_header_when_key_is_set(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeFirecrawlResponse(_FIRECRAWL_LIVE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_firecrawl(query="x", max_results=1)

    assert captured["headers"] == {"Authorization": "Bearer fc-test-key"}


@pytest.mark.unit
def test_firecrawl_search_strips_whitespace_from_api_key(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "  fc-test-key\n")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeFirecrawlResponse(_FIRECRAWL_LIVE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_firecrawl(query="x", max_results=1)

    assert captured["headers"]["Authorization"] == "Bearer fc-test-key"


@pytest.mark.unit
def test_firecrawl_search_prefers_the_request_scoped_key(monkeypatch):
    """A hosted process serves each request with that request's own key."""
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-operator-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeFirecrawlResponse(_FIRECRAWL_LIVE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    tool = _new_tool()

    with credential_context({"FIRECRAWL_API_KEY": "fc-request-key"}):
        tool._search_with_firecrawl(query="x", max_results=1)

    assert captured["headers"] == {"Authorization": "Bearer fc-request-key"}


@pytest.mark.unit
def test_firecrawl_search_in_a_scope_without_the_key_stays_keyless(monkeypatch):
    """Fail closed: a request that carries no Firecrawl key must not spend the
    operator's environment key. Keyless is the documented tier, so the search
    still runs, just without the Authorization header."""
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-operator-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeFirecrawlResponse(_FIRECRAWL_LIVE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    tool = _new_tool()

    with credential_context({"SOME_OTHER_KEY": "unrelated"}):
        results = tool._search_with_firecrawl(query="x", max_results=1)

    assert captured["headers"] == {}
    assert len(results) == 1


@pytest.mark.unit
@pytest.mark.parametrize(
    ("region", "expected_country"),
    [
        ("us-en", "US"),
        ("uk-en", "GB"),
        ("de-de", "DE"),
        ("cn-zh", "CN"),
        ("fr-fr", "FR"),
        ("ja-jp", "JP"),
        ("", "US"),
    ],
)
def test_firecrawl_search_maps_region_country_half_to_iso_code(
    monkeypatch, region, expected_country
):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeFirecrawlResponse({"success": True, "data": {"web": []}})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_firecrawl(query="x", max_results=1, region=region)

    assert captured["json"]["country"] == expected_country
    # The language half has no Firecrawl equivalent and must not leak through.
    assert "location" not in captured["json"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("safesearch", "expected_safe"),
    [("on", True), ("moderate", True), ("off", None)],
)
def test_firecrawl_search_maps_safesearch_to_two_state_filter(
    monkeypatch, safesearch, expected_safe
):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeFirecrawlResponse({"success": True, "data": {"web": []}})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_firecrawl(query="x", max_results=1, safesearch=safesearch)

    assert captured["json"].get("safe") == expected_safe


@pytest.mark.unit
def test_firecrawl_search_rate_limit_keyless_points_at_ip_cap(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {"success": False, "error": "Rate limit exceeded"}, status_code=429
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError) as excinfo:
        _new_tool()._search_with_firecrawl(query="x", max_results=1)

    message = str(excinfo.value)
    assert "429" in message
    assert "Rate limit exceeded" in message
    assert "per IP" in message
    assert "FIRECRAWL_API_KEY" in message


@pytest.mark.unit
def test_firecrawl_search_surfaces_402_out_of_credits(monkeypatch):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {"success": False, "error": "Payment Required: Insufficient credits"},
            status_code=402,
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError) as excinfo:
        _new_tool()._search_with_firecrawl(query="x", max_results=1)

    message = str(excinfo.value)
    assert "402" in message
    assert "Insufficient credits" in message
    assert "unset FIRECRAWL_API_KEY" not in message


@pytest.mark.unit
def test_firecrawl_search_rate_limit_with_key_does_not_blame_keyless_cap(
    monkeypatch,
):
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-test-key")

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {"success": False, "error": "Rate limit exceeded"}, status_code=429
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError) as excinfo:
        _new_tool()._search_with_firecrawl(query="x", max_results=1)

    message = str(excinfo.value)
    assert "429" in message
    assert "per IP" not in message
    assert "set FIRECRAWL_API_KEY" not in message


@pytest.mark.unit
def test_firecrawl_search_raises_on_http_error_status(monkeypatch):
    """Firecrawl reports auth failures via the status code (401 + success:false),
    confirmed live on 2026-09-21. The body's error text must survive into the
    RuntimeError so provider_errors shows the real reason."""
    monkeypatch.setenv("FIRECRAWL_API_KEY", "fc-wrong")

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {"success": False, "error": "Unauthorized: Invalid token"},
            status_code=401,
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError, match="401.*Unauthorized: Invalid token"):
        _new_tool()._search_with_firecrawl(query="x", max_results=1)


@pytest.mark.unit
def test_firecrawl_search_surfaces_validation_details_on_400(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {
                "success": False,
                "error": "Invalid request body",
                "details": [{"code": "unrecognized_keys", "keys": ["foo"]}],
            },
            status_code=400,
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(
        RuntimeError, match="400.*Invalid request body.*unrecognized_keys"
    ):
        _new_tool()._search_with_firecrawl(query="x", max_results=1)


@pytest.mark.unit
def test_firecrawl_search_raises_on_non_json_error_body(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)

    class _HtmlErrorResponse(_FakeFirecrawlResponse):
        def json(self):
            raise ValueError("not json")

    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _HtmlErrorResponse(None, status_code=502, reason="Bad Gateway"),
    )

    with pytest.raises(RuntimeError, match="502.*Bad Gateway"):
        _new_tool()._search_with_firecrawl(query="x", max_results=1)


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [
        {"success": False, "error": "something went wrong"},
        {"success": True},
        {"success": True, "data": {"web": {}}},
        {"success": True, "data": []},
        "not a dict",
    ],
)
def test_firecrawl_search_rejects_error_or_malformed_bodies(monkeypatch, payload):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(payload)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    with pytest.raises(RuntimeError):
        _new_tool()._search_with_firecrawl(query="x", max_results=1)


@pytest.mark.unit
def test_firecrawl_search_skips_malformed_items_and_reassigns_ranks(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {
                "success": True,
                "data": {
                    "web": [
                        None,
                        {},
                        {"url": ""},
                        {"title": None, "url": "https://example.com/a", "position": 7},
                        {"title": 12, "url": "https://example.com/b", "description": 3},
                    ]
                },
            }
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_firecrawl(query="x", max_results=10)

    assert results == [
        {"title": "", "url": "https://example.com/a", "snippet": "", "rank": 1},
        {"title": "", "url": "https://example.com/b", "snippet": "", "rank": 2},
    ]


@pytest.mark.unit
def test_firecrawl_search_truncates_to_max_results(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)

    def fake_post(*args, **kwargs):
        return _FakeFirecrawlResponse(
            {
                "success": True,
                "data": {
                    "web": [
                        {"title": f"R{i}", "url": f"https://example.com/{i}"}
                        for i in range(10)
                    ]
                },
            }
        )

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_firecrawl(query="x", max_results=3)

    assert len(results) == 3


@pytest.mark.unit
def test_firecrawl_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_firecrawl",
        lambda **kwargs: [
            {
                "title": "Firecrawl result",
                "url": "https://example.com",
                "snippet": "excerpt",
                "rank": 1,
            }
        ],
    )

    result = tool.run(
        {
            "query": "test query",
            "backend": "firecrawl",
            "region": "us-en",
            "safesearch": "moderate",
        }
    )

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "firecrawl"
    assert result["data"]["attempted_backends"] == ["firecrawl"]
    assert "api.firecrawl.dev" in result["data"]["provider_notice"]
    assert "patient-identifying" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_firecrawl_backend_receives_clamped_max_results(monkeypatch):
    tool = _new_tool()
    captured = {}

    def fake_firecrawl(**kwargs):
        captured.update(kwargs)
        return [{"title": "R", "url": "https://example.com", "snippet": "", "rank": 1}]

    monkeypatch.setattr(tool, "_search_with_firecrawl", fake_firecrawl)

    result = tool.run(
        {"query": "test query", "backend": "firecrawl", "max_results": 80}
    )

    assert result["status"] == "success"
    assert captured["max_results"] == 50


@pytest.mark.unit
def test_firecrawl_backend_accepts_non_default_region_and_safesearch(monkeypatch):
    """Unlike Parallel and SerpBase, Firecrawl takes both controls, so neither
    is rejected up front; they are forwarded to the provider method."""
    tool = _new_tool()
    captured = {}

    def fake_firecrawl(**kwargs):
        captured.update(kwargs)
        return [{"title": "R", "url": "https://example.com", "snippet": "", "rank": 1}]

    monkeypatch.setattr(tool, "_search_with_firecrawl", fake_firecrawl)

    result = tool.run(
        {
            "query": "test query",
            "backend": "firecrawl",
            "region": "uk-en",
            "safesearch": "on",
        }
    )

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "firecrawl"
    assert captured["region"] == "uk-en"
    assert captured["safesearch"] == "on"


@pytest.mark.unit
def test_firecrawl_run_forwards_controls_to_request_body(monkeypatch):
    """End-to-end through run(): only requests.post is faked, so the clamp,
    region mapping, and safesearch handling are exercised together."""
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeFirecrawlResponse(_FIRECRAWL_LIVE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    result = _new_tool().run(
        {
            "query": "x",
            "backend": "firecrawl",
            "region": "uk-en",
            "safesearch": "off",
            "max_results": 80,
        }
    )

    body = captured["json"]
    assert body["country"] == "GB"
    assert body["limit"] == 50
    assert "safe" not in body
    assert body["highlights"] is False
    assert body["sources"] == ["web"]
    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "firecrawl"


@pytest.mark.unit
def test_firecrawl_run_empty_results_fall_back_without_provider_error(monkeypatch):
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    tool = _new_tool()

    def fake_post(url, *, json=None, headers=None, timeout=None):
        assert url == "https://api.firecrawl.dev/v2/search"
        return _FakeFirecrawlResponse({"success": True, "data": {"web": []}})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Fallback result",
                "url": "https://fallback.example",
                "snippet": "from DDGS",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "x", "backend": "firecrawl"})

    data = result["data"]
    assert result["status"] == "success"
    assert data["attempted_backends"][0] == "firecrawl"
    assert data["backend_used"] != "firecrawl"
    assert "firecrawl" not in data.get("provider_errors", {})
    assert data["provider_notice"] == web_search_tool.FIRECRAWL_PROVIDER_NOTICE


@pytest.mark.unit
def test_firecrawl_backend_failure_falls_back_to_auto(monkeypatch):
    tool = _new_tool()

    def firecrawl_fail(**kwargs):
        raise RuntimeError("firecrawl failed")

    monkeypatch.setattr(tool, "_search_with_firecrawl", firecrawl_fail)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Fallback result",
                "url": "https://fallback.example",
                "snippet": "from DDGS",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "test query", "backend": "firecrawl"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "auto"
    assert result["data"]["attempted_backends"] == ["firecrawl", "auto"]
    assert result["data"]["provider_errors"]["firecrawl"] == "firecrawl failed"
    assert "api.firecrawl.dev" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_firecrawl_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_firecrawl", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    result = tool.run({"query": "test query", "backend": "firecrawl"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert result["data"]["attempted_backends"][0] == "firecrawl"
    assert "api.firecrawl.dev" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_auto_backend_does_not_call_firecrawl(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Firecrawl must remain opt-in")

    monkeypatch.setattr(tool, "_search_with_firecrawl", unexpected_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {
                "title": "Default result",
                "url": "https://default.example",
                "snippet": "from default chain",
                "rank": 1,
            }
        ],
    )

    result = tool.run({"query": "test query", "backend": "auto"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "duckduckgo"
    assert "firecrawl" not in result["data"]["attempted_backends"]
    assert "provider_notice" not in result["data"]


@pytest.mark.unit
def test_api_documentation_search_forwards_firecrawl_backend(monkeypatch):
    tool = _new_api_docs_tool()
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return (
            [
                {
                    "title": "FastMCP Client",
                    "url": "https://gofastmcp.com/clients/client",
                    "snippet": "Client documentation",
                    "rank": 1,
                }
            ],
            "firecrawl",
            ["firecrawl"],
            None,
            {},
        )

    monkeypatch.setattr(tool, "_search_with_fallback", fake_search)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run(
        {"query": "FastMCP Client", "focus": "api_docs", "backend": "firecrawl"}
    )

    assert captured["backend"] == "firecrawl"
    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "firecrawl"
    assert "api.firecrawl.dev" in result["data"]["provider_notice"]


@pytest.mark.integration
@pytest.mark.network
def test_firecrawl_backend_live_keyless_call(monkeypatch):
    """Opt-in live check against the real endpoint (excluded by default via the
    `network` marker). Always runs keyless so a developer's real key is never
    spent by this test; the authenticated path is covered by unit tests.

    Skips whenever Firecrawl did not serve the search, whatever the reason:
    the keyless per-IP cap (429), an exhausted account (402), a blocked or
    shared runner IP, or a provider outage. The backend falls back to DDGS in
    all of those cases, which is correct behaviour and not something this test
    should report as a failure."""
    monkeypatch.delenv("FIRECRAWL_API_KEY", raising=False)
    tool = _new_tool()

    result = tool.run(
        {"query": "python asyncio event loop", "backend": "firecrawl", "max_results": 3}
    )

    data = result["data"]
    if data["backend_used"] != "firecrawl":
        reason = data.get("provider_errors", {}).get(
            "firecrawl", "no provider error reported"
        )
        pytest.skip(f"Firecrawl did not serve this search: {reason}")

    assert result["status"] == "success"
    assert 1 <= data["total_results"] <= 3
    first = data["results"][0]
    assert first["url"].startswith("http")
    assert first["rank"] == 1
    assert "api.firecrawl.dev" in data["provider_notice"]


class _FakeOutcrawlResponse:
    def __init__(self, payload, status_code=200, reason=""):
        self._payload = payload
        self.status_code = status_code
        self.reason = reason

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


_OUTCRAWL_RESPONSE = {
    "hits": [
        {
            "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
            "title": "Event Loop",
            "snippet": "The event loop is the core of every asyncio application.",
            "rank": 1,
        }
    ],
    "usage": {"credits": "0.5"},
}


# --- Keenable -------------------------------------------------------------


class _FakeKeenableResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise web_search_tool.requests.HTTPError(f"HTTP {self.status_code}")


_KEENABLE_RESPONSE = {
    "results": [
        {
            "title": "asyncio — Python docs",
            "url": "https://docs.python.org/3/library/asyncio.html",
            "description": "Asynchronous I/O.",
            "snippet": "long page excerpt",
        },
        {"title": "No URL", "description": "dropped"},
        {
            "title": "Snippet only",
            "url": "https://example.com/a",
            "snippet": "x" * 2000,
        },
    ]
}


@pytest.mark.unit
def test_outcrawl_search_requires_api_key(monkeypatch):
    monkeypatch.delenv("OUTCRAWL_API_KEY", raising=False)

    def unexpected_post(*args, **kwargs):
        raise AssertionError("no request without a key")

    monkeypatch.setattr(web_search_tool.requests, "post", unexpected_post)

    with pytest.raises(RuntimeError, match="OUTCRAWL_API_KEY"):
        _new_tool()._search_with_outcrawl(query="x", max_results=1)


@pytest.mark.unit
def test_outcrawl_search_sends_documented_request_and_parses_hits(monkeypatch):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "  oc-test-key\n")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _FakeOutcrawlResponse(_OUTCRAWL_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_outcrawl(
        query="python asyncio event loop", max_results=5
    )

    assert captured["url"] == "https://api.outcrawl.ai/v1/search"
    assert captured["json"] == {"query": "python asyncio event loop", "limit": 5}
    assert captured["headers"]["Authorization"] == "Bearer oc-test-key"
    assert captured["headers"]["User-Agent"] == "ToolUniverse/1.0"
    assert captured["timeout"] == 30
    assert results == [
        {
            "title": "Event Loop",
            "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
            "snippet": "The event loop is the core of every asyncio application.",
            "rank": 1,
        }
    ]


@pytest.mark.unit
def test_outcrawl_search_caps_limit_at_twenty(monkeypatch):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeOutcrawlResponse({"hits": []})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_outcrawl(query="x", max_results=50)

    assert captured["json"]["limit"] == 20


@pytest.mark.unit
def test_outcrawl_search_prefers_the_request_scoped_key(monkeypatch):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-operator-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeOutcrawlResponse(_OUTCRAWL_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    tool = _new_tool()

    with credential_context({"OUTCRAWL_API_KEY": "oc-request-key"}):
        tool._search_with_outcrawl(query="x", max_results=1)

    assert captured["headers"]["Authorization"] == "Bearer oc-request-key"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status_code", "payload", "pattern"),
    [
        (401, {"message": "invalid key"}, "HTTP 401"),
        (
            402,
            {"message": "credits exhausted"},
            "out of credits.*402.*credits exhausted",
        ),
        (429, {"error": {"message": "slow down"}}, "rate limit.*429.*slow down"),
        (500, {"message": "upstream failed"}, "500.*upstream failed"),
        (502, ValueError("not json"), "502.*Bad Gateway"),
    ],
)
def test_outcrawl_search_surfaces_http_errors(
    monkeypatch, status_code, payload, pattern
):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-test-key")
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeOutcrawlResponse(
            payload, status_code=status_code, reason="Bad Gateway"
        ),
    )

    with pytest.raises(RuntimeError, match=pattern):
        _new_tool()._search_with_outcrawl(query="x", max_results=1)


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [{}, {"hits": {}}, {"hits": "nope"}, "not a dict", ValueError("not json")],
)
def test_outcrawl_search_rejects_malformed_bodies(monkeypatch, payload):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-test-key")
    monkeypatch.setattr(
        web_search_tool.requests, "post", lambda *a, **k: _FakeOutcrawlResponse(payload)
    )

    with pytest.raises(RuntimeError):
        _new_tool()._search_with_outcrawl(query="x", max_results=1)


@pytest.mark.unit
def test_outcrawl_search_skips_malformed_items_and_truncates(monkeypatch):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-test-key")
    hits = [
        None,
        {},
        {"url": ""},
        {"title": None, "url": "https://example.com/a", "rank": 7},
        {"title": 12, "url": "https://example.com/b", "snippet": 3},
        {"title": "C", "url": "https://example.com/c", "snippet": "c"},
    ]
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeOutcrawlResponse({"hits": hits}),
    )

    results = _new_tool()._search_with_outcrawl(query="x", max_results=2)

    assert results == [
        {"title": "", "url": "https://example.com/a", "snippet": "", "rank": 1},
        {"title": "", "url": "https://example.com/b", "snippet": "", "rank": 2},
    ]


@pytest.mark.unit
def test_outcrawl_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_outcrawl",
        lambda **kwargs: [
            {"title": "R", "url": "https://example.com", "snippet": "s", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "outcrawl"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "outcrawl"
    assert result["data"]["attempted_backends"] == ["outcrawl"]
    assert "api.outcrawl.ai" in result["data"]["provider_notice"]
    assert "patient-identifying" in result["data"]["provider_notice"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("controls", "named"),
    [
        ({"region": "uk-en"}, "region"),
        ({"safesearch": "off"}, "safesearch"),
        ({"region": "de-de", "safesearch": "on"}, "region, safesearch"),
    ],
)
def test_outcrawl_backend_rejects_unsupported_controls(monkeypatch, controls, named):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Outcrawl must not be called with unsupported controls")

    monkeypatch.setattr(tool, "_search_with_outcrawl", unexpected_call)

    result = tool.run({"query": "test query", "backend": "outcrawl", **controls})

    assert result["status"] == "error"
    assert (
        f"The Outcrawl backend does not support non-default ToolUniverse controls: {named}."
        in result["error"]
    )


@pytest.mark.unit
def test_outcrawl_run_sends_clamped_limit(monkeypatch):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeOutcrawlResponse(_OUTCRAWL_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = _new_tool().run({"query": "x", "backend": "outcrawl", "max_results": 80})

    assert captured["json"] == {"query": "x", "limit": 20}
    assert result["data"]["backend_used"] == "outcrawl"


@pytest.mark.unit
def test_outcrawl_backend_without_key_falls_back_to_auto(monkeypatch):
    monkeypatch.delenv("OUTCRAWL_API_KEY", raising=False)
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "outcrawl"})

    data = result["data"]
    assert result["status"] == "success"
    assert data["backend_used"] == "auto"
    assert data["attempted_backends"] == ["outcrawl", "auto"]
    assert "OUTCRAWL_API_KEY" in data["provider_errors"]["outcrawl"]
    assert data["provider_notice"] == web_search_tool.OUTCRAWL_PROVIDER_NOTICE


@pytest.mark.unit
def test_outcrawl_empty_results_fall_back_without_provider_error(monkeypatch):
    monkeypatch.setenv("OUTCRAWL_API_KEY", "oc-test-key")
    tool = _new_tool()
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeOutcrawlResponse({"hits": []}),
    )
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "x", "backend": "outcrawl"})

    data = result["data"]
    assert data["attempted_backends"][0] == "outcrawl"
    assert data["backend_used"] != "outcrawl"
    assert "outcrawl" not in data.get("provider_errors", {})


@pytest.mark.unit
def test_outcrawl_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_outcrawl", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    result = tool.run({"query": "test query", "backend": "outcrawl"})

    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert "api.outcrawl.ai" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_auto_backend_does_not_call_outcrawl(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Outcrawl must remain opt-in")

    monkeypatch.setattr(tool, "_search_with_outcrawl", unexpected_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "D", "url": "https://default.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "auto"})

    assert "outcrawl" not in result["data"]["attempted_backends"]
    assert "provider_notice" not in result["data"]


@pytest.mark.unit
def test_api_documentation_search_forwards_outcrawl_backend(monkeypatch):
    tool = _new_api_docs_tool()
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return (
            [{"title": "D", "url": "https://docs.example", "snippet": "", "rank": 1}],
            "outcrawl",
            ["outcrawl"],
            None,
            {},
        )

    monkeypatch.setattr(tool, "_search_with_fallback", fake_search)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "FastMCP Client", "backend": "outcrawl"})

    assert captured["backend"] == "outcrawl"
    assert result["data"]["backend_used"] == "outcrawl"
    assert "api.outcrawl.ai" in result["data"]["provider_notice"]


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.require_api_keys
def test_outcrawl_backend_live_call():
    """Opt-in live check against the real endpoint (excluded by default via the
    `network` and `require_api_keys` markers). Skips without OUTCRAWL_API_KEY,
    and whenever Outcrawl did not serve the search (the backend then falls back
    to DDGS, which is correct behavior)."""
    import os

    if not os.environ.get("OUTCRAWL_API_KEY"):
        pytest.skip("OUTCRAWL_API_KEY is not set")

    result = _new_tool().run(
        {"query": "python asyncio event loop", "backend": "outcrawl", "max_results": 3}
    )

    data = result["data"]
    if data["backend_used"] != "outcrawl":
        reason = data.get("provider_errors", {}).get(
            "outcrawl", "no provider error reported"
        )
        pytest.skip(f"Outcrawl did not serve this search: {reason}")

    assert result["status"] == "success"
    assert 1 <= data["total_results"] <= 3
    first = data["results"][0]
    assert first["url"].startswith("http")
    assert first["rank"] == 1
    assert "api.outcrawl.ai" in data["provider_notice"]


# --- Sofya ----------------------------------------------------------------


class _FakeSofyaResponse:
    def __init__(self, payload, status_code=200, reason=""):
        self._payload = payload
        self.status_code = status_code
        self.reason = reason

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


_SOFYA_RESPONSE = {
    "query": "python asyncio event loop",
    "answer": None,
    "results": [
        {
            "title": "Event Loop",
            "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
            "content": "The event loop is the core of every asyncio application.",
            "description": "The event loop is the core of every asyncio application.",
            "fetched": False,
            "published_date": None,
        }
    ],
    "search_depth": "snippets",
    "credits_used": 1,
    "credits_remaining": 1234,
}


@pytest.mark.unit
def test_sofya_search_requires_api_key(monkeypatch):
    monkeypatch.delenv("SOFYA_API_KEY", raising=False)

    def unexpected_post(*args, **kwargs):
        raise AssertionError("no request without a key")

    monkeypatch.setattr(web_search_tool.requests, "post", unexpected_post)

    with pytest.raises(RuntimeError, match="SOFYA_API_KEY"):
        _new_tool()._search_with_sofya(query="x", max_results=1)


@pytest.mark.unit
def test_sofya_search_sends_documented_request_and_parses_results(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "  sofya-test-key\n")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _FakeSofyaResponse(_SOFYA_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_sofya(
        query="python asyncio event loop", max_results=5
    )

    assert captured["url"] == "https://sofya.co/v1/search"
    assert captured["json"] == {
        "query": "python asyncio event loop",
        "max_results": 5,
        "search_depth": "snippets",
    }
    assert captured["headers"]["Authorization"] == "Bearer sofya-test-key"
    assert captured["headers"]["User-Agent"] == "ToolUniverse/1.0"
    assert captured["timeout"] == 30
    assert results == [
        {
            "title": "Event Loop",
            "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
            "snippet": "The event loop is the core of every asyncio application.",
            "rank": 1,
        }
    ]


@pytest.mark.unit
def test_sofya_search_caps_max_results_at_twenty(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeSofyaResponse({"results": []})

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_sofya(query="x", max_results=50)

    assert captured["json"]["max_results"] == 20


@pytest.mark.unit
def test_sofya_search_prefers_the_request_scoped_key(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-operator-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeSofyaResponse(_SOFYA_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    tool = _new_tool()

    with credential_context({"SOFYA_API_KEY": "sofya-request-key"}):
        tool._search_with_sofya(query="x", max_results=1)

    assert captured["headers"]["Authorization"] == "Bearer sofya-request-key"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status_code", "payload", "pattern"),
    [
        (401, {"error": "unauthorized", "detail": "invalid key"}, "HTTP 401"),
        (
            402,
            {"error": "insufficient_credits", "detail": "credits exhausted"},
            "out of credits.*402.*credits exhausted",
        ),
        (
            402,
            {"error": "key_cap_reached", "detail": "key limit reached"},
            "spending limit.*402.*key limit reached",
        ),
        (
            422,
            {"error": "validation_error", "detail": "max_results too large"},
            "422.*max_results too large",
        ),
        (
            429,
            {"error": "rate_limited", "detail": "slow down"},
            "rate limit.*429.*slow down",
        ),
        (503, {"error": "search_unavailable"}, "503.*search_unavailable"),
        (504, {"error": "timeout", "detail": "timed out"}, "504.*timed out"),
        (502, ValueError("not json"), "502.*Bad Gateway"),
    ],
)
def test_sofya_search_surfaces_http_errors(monkeypatch, status_code, payload, pattern):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeSofyaResponse(
            payload, status_code=status_code, reason="Bad Gateway"
        ),
    )

    with pytest.raises(RuntimeError, match=pattern):
        _new_tool()._search_with_sofya(query="x", max_results=1)


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [{}, {"results": {}}, {"results": "nope"}, "not a dict", ValueError("not json")],
)
def test_sofya_search_rejects_malformed_bodies(monkeypatch, payload):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    monkeypatch.setattr(
        web_search_tool.requests, "post", lambda *a, **k: _FakeSofyaResponse(payload)
    )

    with pytest.raises(RuntimeError):
        _new_tool()._search_with_sofya(query="x", max_results=1)


@pytest.mark.unit
def test_sofya_search_uses_description_then_content_as_snippet(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    raw_results = [
        {
            "title": "A",
            "url": "https://example.com/a",
            "description": "d",
            "content": "c",
        },
        {
            "title": "B",
            "url": "https://example.com/b",
            "description": None,
            "content": "c",
        },
        {
            "title": "C",
            "url": "https://example.com/c",
            "description": "",
            "content": "c",
        },
        {"title": "D", "url": "https://example.com/d"},
    ]
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeSofyaResponse({"results": raw_results}),
    )

    results = _new_tool()._search_with_sofya(query="x", max_results=10)

    assert [r["snippet"] for r in results] == ["d", "c", "c", ""]
    assert [r["rank"] for r in results] == [1, 2, 3, 4]


@pytest.mark.unit
def test_sofya_search_skips_malformed_items_and_truncates(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    raw_results = [
        None,
        {},
        {"url": ""},
        {"title": None, "url": "https://example.com/a"},
        {"title": 12, "url": "https://example.com/b", "description": 3, "content": 4},
        {"title": "C", "url": "https://example.com/c", "description": "c"},
    ]
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeSofyaResponse({"results": raw_results}),
    )

    results = _new_tool()._search_with_sofya(query="x", max_results=2)

    assert results == [
        {"title": "", "url": "https://example.com/a", "snippet": "", "rank": 1},
        {"title": "", "url": "https://example.com/b", "snippet": "", "rank": 2},
    ]


@pytest.mark.unit
def test_sofya_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_sofya",
        lambda **kwargs: [
            {"title": "R", "url": "https://example.com", "snippet": "s", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "sofya"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "sofya"
    assert result["data"]["attempted_backends"] == ["sofya"]
    assert "sofya.co/v1/search" in result["data"]["provider_notice"]
    assert "patient-identifying" in result["data"]["provider_notice"]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("controls", "named"),
    [
        ({"region": "uk-en"}, "region"),
        ({"safesearch": "off"}, "safesearch"),
        ({"region": "de-de", "safesearch": "on"}, "region, safesearch"),
    ],
)
def test_sofya_backend_rejects_unsupported_controls(monkeypatch, controls, named):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Sofya must not be called with unsupported controls")

    monkeypatch.setattr(tool, "_search_with_sofya", unexpected_call)

    result = tool.run({"query": "test query", "backend": "sofya", **controls})

    assert result["status"] == "error"
    assert (
        f"The Sofya backend does not support non-default ToolUniverse controls: {named}."
        in result["error"]
    )


@pytest.mark.unit
def test_sofya_run_sends_clamped_max_results(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured["json"] = json
        return _FakeSofyaResponse(_SOFYA_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = _new_tool().run({"query": "x", "backend": "sofya", "max_results": 80})

    assert captured["json"] == {
        "query": "x",
        "max_results": 20,
        "search_depth": "snippets",
    }
    assert result["data"]["backend_used"] == "sofya"


@pytest.mark.unit
def test_sofya_backend_without_key_falls_back_to_auto(monkeypatch):
    monkeypatch.delenv("SOFYA_API_KEY", raising=False)
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "sofya"})

    data = result["data"]
    assert result["status"] == "success"
    assert data["backend_used"] == "auto"
    assert data["attempted_backends"] == ["sofya", "auto"]
    assert "SOFYA_API_KEY" in data["provider_errors"]["sofya"]
    assert data["provider_notice"] == web_search_tool.SOFYA_PROVIDER_NOTICE


@pytest.mark.unit
def test_sofya_empty_results_fall_back_without_provider_error(monkeypatch):
    monkeypatch.setenv("SOFYA_API_KEY", "sofya-test-key")
    tool = _new_tool()
    monkeypatch.setattr(
        web_search_tool.requests,
        "post",
        lambda *a, **k: _FakeSofyaResponse({"results": []}),
    )
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "x", "backend": "sofya"})

    data = result["data"]
    assert data["attempted_backends"][0] == "sofya"
    assert data["backend_used"] != "sofya"
    assert "sofya" not in data.get("provider_errors", {})


@pytest.mark.unit
def test_sofya_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_sofya", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    result = tool.run({"query": "test query", "backend": "sofya"})

    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert "sofya.co/v1/search" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_auto_backend_does_not_call_sofya(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Sofya must remain opt-in")

    monkeypatch.setattr(tool, "_search_with_sofya", unexpected_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "D", "url": "https://default.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "auto"})

    assert "sofya" not in result["data"]["attempted_backends"]
    assert "provider_notice" not in result["data"]


@pytest.mark.unit
def test_api_documentation_search_forwards_sofya_backend(monkeypatch):
    tool = _new_api_docs_tool()
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return (
            [{"title": "D", "url": "https://docs.example", "snippet": "", "rank": 1}],
            "sofya",
            ["sofya"],
            None,
            {},
        )

    monkeypatch.setattr(tool, "_search_with_fallback", fake_search)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "FastMCP Client", "backend": "sofya"})

    assert captured["backend"] == "sofya"
    assert result["data"]["backend_used"] == "sofya"
    assert "sofya.co/v1/search" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_sofya_backend_is_declared_in_both_tool_schemas():
    import json as json_module

    config_path = (
        Path(web_search_tool.__file__).parent / "data" / "web_search_tools.json"
    )
    configs = json_module.loads(config_path.read_text(encoding="utf-8"))
    by_name = {config["name"]: config for config in configs}

    for name in ("web_search", "web_api_documentation_search"):
        enum = by_name[name]["parameter"]["properties"]["backend"]["enum"]
        assert enum[enum.index("outcrawl") + 1] == "sofya"
    assert "SOFYA_API_KEY" in by_name["web_search"]["optional_api_keys"]
    assert "SOFYA_API_KEY" in by_name["web_search"]["api_key_info"]


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.require_api_keys
def test_sofya_backend_live_call():
    """Opt-in live check against the real endpoint (excluded by default via the
    `network` and `require_api_keys` markers). Skips without SOFYA_API_KEY,
    and whenever Sofya did not serve the search (the backend then falls back
    to DDGS, which is correct behavior)."""
    import os

    if not os.environ.get("SOFYA_API_KEY"):
        pytest.skip("SOFYA_API_KEY is not set")

    result = _new_tool().run(
        {"query": "python asyncio event loop", "backend": "sofya", "max_results": 3}
    )

    data = result["data"]
    if data["backend_used"] != "sofya":
        reason = data.get("provider_errors", {}).get(
            "sofya", "no provider error reported"
        )
        pytest.skip(f"Sofya did not serve this search: {reason}")

    assert result["status"] == "success"
    assert 1 <= data["total_results"] <= 3
    first = data["results"][0]
    assert first["url"].startswith("http")
    assert first["rank"] == 1
    assert "sofya.co/v1/search" in data["provider_notice"]


@pytest.mark.unit
def test_keenable_search_uses_public_endpoint_without_key(monkeypatch):
    monkeypatch.delenv("KEENABLE_API_KEY", raising=False)
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured.update(url=url, json=json, headers=headers, timeout=timeout)
        return _FakeKeenableResponse(_KEENABLE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    results = _new_tool()._search_with_keenable(query="python asyncio", max_results=5)

    assert captured["url"] == "https://api.keenable.ai/v1/search/public"
    assert captured["json"] == {"query": "python asyncio", "max_results": 5}
    assert captured["headers"] == {"X-Keenable-Title": "ToolUniverse"}
    assert captured["timeout"] == 30
    assert [r["url"] for r in results] == [
        "https://docs.python.org/3/library/asyncio.html",
        "https://example.com/a",
    ]
    assert results[0]["snippet"] == "Asynchronous I/O."
    assert len(results[1]["snippet"]) == 500
    assert [r["rank"] for r in results] == [1, 2]


@pytest.mark.unit
def test_keenable_search_uses_keyed_endpoint_when_key_is_set(monkeypatch):
    monkeypatch.setenv("KEENABLE_API_KEY", "  kn-test-key\n")
    captured = {}

    def fake_post(url, *, json=None, headers=None, timeout=None):
        captured.update(url=url, headers=headers)
        return _FakeKeenableResponse(_KEENABLE_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)

    _new_tool()._search_with_keenable(query="x", max_results=1)

    assert captured["url"] == "https://api.keenable.ai/v1/search"
    assert captured["headers"] == {
        "X-Keenable-Title": "ToolUniverse",
        "X-API-Key": "kn-test-key",
    }


@pytest.mark.unit
def test_keenable_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_keenable",
        lambda **kwargs: [
            {"title": "K", "url": "https://example.com", "snippet": "s", "rank": 1}
        ],
    )

    result = tool.run({"query": "test query", "backend": "keenable"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "keenable"
    assert result["data"]["attempted_backends"] == ["keenable"]
    assert "api.keenable.ai" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_keenable_backend_rejects_unsupported_controls(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("Unsupported controls must fail before transmission")

    monkeypatch.setattr(tool, "_search_with_keenable", unexpected_call)

    result = tool.run({"query": "q", "backend": "keenable", "region": "cn-zh"})

    assert result["status"] == "error"
    assert "does not support" in result["error"]


@pytest.mark.unit
def test_auto_backend_does_not_call_keenable(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("auto must not call Keenable")

    monkeypatch.setattr(tool, "_search_with_keenable", unexpected_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "d", "url": "https://d.example", "snippet": "", "rank": 1}
        ],
    )

    result = tool.run({"query": "q"})

    assert result["data"]["backend_used"] != "keenable"


# --- SpecStream -----------------------------------------------------------


class _FakeSpecStreamResponse:
    def __init__(self, payload, status_code=200, reason="", headers=None):
        self._payload = payload
        self.status_code = status_code
        self.reason = reason
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


_SPECSTREAM_RESPONSE = {
    "data": {
        "request_id": "req_1",
        "query": "python asyncio event loop",
        "kind": "fact",
        "columns": [],
        "answer": None,
        "rows": [],
        "sources": [
            {
                "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
                "title": "Event Loop",
                "site": "docs.python.org",
                "snippet": "The event loop is the core of every asyncio application.",
                "cited": False,
                "published": None,
            }
        ],
        "handoff": None,
        "took_ms": 900,
        "price_usd": 0.005,
    }
}


@pytest.mark.unit
def test_specstream_search_requires_api_key(monkeypatch):
    monkeypatch.delenv("SPECSTREAM_API_KEY", raising=False)

    def unexpected_get(*args, **kwargs):
        raise AssertionError("no request without a key")

    monkeypatch.setattr(web_search_tool.requests, "get", unexpected_get)

    with pytest.raises(RuntimeError, match="SPECSTREAM_API_KEY"):
        _new_tool()._search_with_specstream(query="x", max_results=1)


@pytest.mark.unit
def test_specstream_search_sends_documented_request_and_parses_sources(monkeypatch):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "  ss-test-key\n")
    captured = {}

    def fake_get(url, *, params=None, headers=None, timeout=None):
        captured["url"] = url
        captured["params"] = params
        captured["headers"] = headers
        captured["timeout"] = timeout
        return _FakeSpecStreamResponse(_SPECSTREAM_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "get", fake_get)

    results = _new_tool()._search_with_specstream(
        query="python asyncio event loop", max_results=5
    )

    assert captured["url"] == "https://api.specstream.ai/v1/web-search"
    assert captured["params"] == {
        "q": "python asyncio event loop",
        "num": 5,
        "speed": "fast",
        "country": "US",
        "safe": "moderate",
    }
    assert captured["headers"]["Authorization"] == "Bearer ss-test-key"
    assert captured["headers"]["User-Agent"] == "ToolUniverse/1.0"
    assert captured["timeout"] == 30
    assert results == [
        {
            "title": "Event Loop",
            "url": "https://docs.python.org/3/library/asyncio-eventloop.html",
            "snippet": "The event loop is the core of every asyncio application.",
            "rank": 1,
        }
    ]


@pytest.mark.unit
@pytest.mark.parametrize(
    ("region", "safesearch", "country", "safe"),
    [
        ("uk-en", "on", "GB", "strict"),
        ("ja-jp", "off", "JP", "off"),
        ("de-de", "moderate", "DE", "moderate"),
    ],
)
def test_specstream_search_maps_region_and_safesearch(
    monkeypatch, region, safesearch, country, safe
):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    captured = {}

    def fake_get(url, *, params=None, headers=None, timeout=None):
        captured["params"] = params
        return _FakeSpecStreamResponse(_SPECSTREAM_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "get", fake_get)

    _new_tool()._search_with_specstream(
        query="x", max_results=3, region=region, safesearch=safesearch
    )

    assert captured["params"]["country"] == country
    assert captured["params"]["safe"] == safe


@pytest.mark.unit
@pytest.mark.parametrize(("max_results", "num"), [(0, 1), (100, 100), (500, 100)])
def test_specstream_search_bounds_num(monkeypatch, max_results, num):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    captured = {}

    def fake_get(url, *, params=None, headers=None, timeout=None):
        captured["params"] = params
        return _FakeSpecStreamResponse(_SPECSTREAM_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "get", fake_get)

    _new_tool()._search_with_specstream(query="x", max_results=max_results)

    assert captured["params"]["num"] == num


@pytest.mark.unit
def test_specstream_search_prefers_the_request_scoped_key(monkeypatch):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-operator-key")
    captured = {}

    def fake_get(url, *, params=None, headers=None, timeout=None):
        captured["headers"] = headers
        return _FakeSpecStreamResponse(_SPECSTREAM_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "get", fake_get)
    tool = _new_tool()

    with credential_context({"SPECSTREAM_API_KEY": "ss-request-key"}):
        tool._search_with_specstream(query="x", max_results=1)

    assert captured["headers"]["Authorization"] == "Bearer ss-request-key"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status_code", "payload", "headers", "pattern"),
    [
        (
            401,
            {"error": {"code": "invalid_token", "message": "Unknown key"}},
            None,
            "HTTP 401",
        ),
        (
            402,
            {"error": {"code": "insufficient_balance", "message": "Add balance"}},
            None,
            "402.*Add balance",
        ),
        (
            503,
            {"error": {"code": "capacity", "message": "busy"}},
            {"Retry-After": "7"},
            "503.*Retry after 7 seconds",
        ),
        (
            422,
            {"error": {"code": "bad_request", "message": "q is empty"}},
            None,
            "422.*q is empty",
        ),
        (502, ValueError("not json"), None, "502.*Bad Gateway"),
    ],
)
def test_specstream_search_surfaces_http_errors(
    monkeypatch, status_code, payload, headers, pattern
):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    monkeypatch.setattr(
        web_search_tool.requests,
        "get",
        lambda *a, **k: _FakeSpecStreamResponse(
            payload, status_code=status_code, reason="Bad Gateway", headers=headers
        ),
    )

    with pytest.raises(RuntimeError, match=pattern):
        _new_tool()._search_with_specstream(query="x", max_results=1)


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"data": {}},
        {"data": {"sources": "nope"}},
        {"data": []},
        "not a dict",
        ValueError("not json"),
    ],
)
def test_specstream_search_rejects_malformed_bodies(monkeypatch, payload):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    monkeypatch.setattr(
        web_search_tool.requests,
        "get",
        lambda *a, **k: _FakeSpecStreamResponse(payload),
    )

    with pytest.raises(RuntimeError):
        _new_tool()._search_with_specstream(query="x", max_results=1)


@pytest.mark.unit
def test_specstream_search_skips_malformed_items_and_truncates(monkeypatch):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    sources = [
        None,
        {},
        {"url": ""},
        {"title": None, "url": "https://example.com/a"},
        {"title": 12, "url": "https://example.com/b", "snippet": 3},
        {"title": "C", "url": "https://example.com/c", "snippet": "c"},
    ]
    monkeypatch.setattr(
        web_search_tool.requests,
        "get",
        lambda *a, **k: _FakeSpecStreamResponse({"data": {"sources": sources}}),
    )

    results = _new_tool()._search_with_specstream(query="x", max_results=2)

    assert results == [
        {"title": "", "url": "https://example.com/a", "snippet": "", "rank": 1},
        {"title": "", "url": "https://example.com/b", "snippet": "", "rank": 2},
    ]


@pytest.mark.unit
def test_specstream_backend_reports_success(monkeypatch):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_specstream",
        lambda **kwargs: [
            {"title": "R", "url": "https://example.com", "snippet": "s", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "specstream"})

    assert result["status"] == "success"
    assert result["data"]["backend_used"] == "specstream"
    assert result["data"]["attempted_backends"] == ["specstream"]
    assert "api.specstream.ai" in result["data"]["provider_notice"]
    assert "patient-identifying" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_specstream_run_forwards_controls_and_clamped_limit(monkeypatch):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    captured = {}

    def fake_get(url, *, params=None, headers=None, timeout=None):
        captured["params"] = params
        return _FakeSpecStreamResponse(_SPECSTREAM_RESPONSE)

    monkeypatch.setattr(web_search_tool.requests, "get", fake_get)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = _new_tool().run(
        {
            "query": "x",
            "backend": "specstream",
            "max_results": 80,
            "region": "fr-fr",
            "safesearch": "off",
        }
    )

    assert captured["params"] == {
        "q": "x",
        "num": 50,
        "speed": "fast",
        "country": "FR",
        "safe": "off",
    }
    assert result["data"]["backend_used"] == "specstream"


@pytest.mark.unit
def test_specstream_backend_without_key_falls_back_to_auto(monkeypatch):
    monkeypatch.delenv("SPECSTREAM_API_KEY", raising=False)
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "specstream"})

    data = result["data"]
    assert result["status"] == "success"
    assert data["backend_used"] == "auto"
    assert data["attempted_backends"] == ["specstream", "auto"]
    assert "SPECSTREAM_API_KEY" in data["provider_errors"]["specstream"]
    assert data["provider_notice"] == web_search_tool.SPECSTREAM_PROVIDER_NOTICE


@pytest.mark.unit
def test_specstream_empty_results_fall_back_without_provider_error(monkeypatch):
    monkeypatch.setenv("SPECSTREAM_API_KEY", "ss-test-key")
    tool = _new_tool()
    monkeypatch.setattr(
        web_search_tool.requests,
        "get",
        lambda *a, **k: _FakeSpecStreamResponse({"data": {"sources": []}}),
    )
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "x", "backend": "specstream"})

    data = result["data"]
    assert data["attempted_backends"][0] == "specstream"
    assert data["backend_used"] != "specstream"
    assert "specstream" not in data.get("provider_errors", {})


@pytest.mark.unit
def test_specstream_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_specstream", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    result = tool.run({"query": "test query", "backend": "specstream"})

    assert result["data"]["backend_used"] == "none"
    assert result["data"]["all_providers_failed"] is True
    assert "api.specstream.ai" in result["data"]["provider_notice"]


@pytest.mark.unit
def test_auto_backend_does_not_call_specstream(monkeypatch):
    tool = _new_tool()

    def unexpected_call(**kwargs):
        raise AssertionError("SpecStream must remain opt-in")

    monkeypatch.setattr(tool, "_search_with_specstream", unexpected_call)
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "D", "url": "https://default.example", "snippet": "", "rank": 1}
        ],
    )
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "test query", "backend": "auto"})

    assert "specstream" not in result["data"]["attempted_backends"]
    assert "provider_notice" not in result["data"]


@pytest.mark.unit
def test_api_documentation_search_forwards_specstream_backend(monkeypatch):
    tool = _new_api_docs_tool()
    captured = {}

    def fake_search(**kwargs):
        captured.update(kwargs)
        return (
            [{"title": "D", "url": "https://docs.example", "snippet": "", "rank": 1}],
            "specstream",
            ["specstream"],
            None,
            {},
        )

    monkeypatch.setattr(tool, "_search_with_fallback", fake_search)
    monkeypatch.setattr(web_search_tool.time, "sleep", lambda _: None)

    result = tool.run({"query": "FastMCP Client", "backend": "specstream"})

    assert captured["backend"] == "specstream"
    assert result["data"]["backend_used"] == "specstream"
    assert "api.specstream.ai" in result["data"]["provider_notice"]


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.require_api_keys
def test_specstream_backend_live_call():
    """Opt-in live check against the real endpoint (excluded by default via the
    `network` and `require_api_keys` markers). Skips without SPECSTREAM_API_KEY,
    and whenever SpecStream did not serve the search (the backend then falls
    back to DDGS, which is correct behavior)."""
    import os

    if not os.environ.get("SPECSTREAM_API_KEY"):
        pytest.skip("SPECSTREAM_API_KEY is not set")

    result = _new_tool().run(
        {
            "query": "python asyncio event loop",
            "backend": "specstream",
            "max_results": 3,
        }
    )

    data = result["data"]
    if data["backend_used"] != "specstream":
        reason = data.get("provider_errors", {}).get(
            "specstream", "no provider error reported"
        )
        pytest.skip(f"SpecStream did not serve this search: {reason}")

    assert result["status"] == "success"
    assert 1 <= data["total_results"] <= 3
    first = data["results"][0]
    assert first["url"].startswith("http")
    assert first["rank"] == 1
    assert "api.specstream.ai" in data["provider_notice"]


# --- SearchApi ------------------------------------------------------------


class _FakeSearchApiResponse:
    def __init__(self, payload, status_code=200, reason=""):
        self._payload = payload
        self.status_code = status_code
        self.reason = reason

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


_SEARCHAPI_REDIRECT = "https://www.google.com/goto?url=opaque"


def _load_web_search_config():
    path = Path(web_search_tool.__file__).parent / "data" / "web_search_tools.json"
    return json.loads(path.read_text(encoding="utf-8"))


def _searchapi_row(index, *, token=None, **extra):
    row = {
        "position": index,
        "title": f"Title {index}",
        "link": f"https://example.com/{index}",
        "domain": "example.com",
        "snippet": f"Snippet {index}",
        **extra,
    }
    if token:
        row.update(link=_SEARCHAPI_REDIRECT, link_token=token)
    return row


@pytest.fixture
def searchapi(monkeypatch):
    """Fake SearchApi: set ``search`` and ``resolve``, then read the calls."""

    class Fake:
        search = _FakeSearchApiResponse({"organic_results": [_searchapi_row(1)]})
        resolve = []
        gets = []
        posts = []
        sleeps = []
        now = 0.0

    fake = Fake()
    fake.gets, fake.posts, fake.sleeps = [], [], []

    def fake_get(url, **kwargs):
        fake.gets.append((url, kwargs))
        return fake.search

    def fake_post(url, **kwargs):
        fake.posts.append((url, kwargs))
        reply = fake.resolve[len(fake.posts) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def fake_sleep(seconds):
        fake.sleeps.append(seconds)
        fake.now += seconds

    monkeypatch.setenv("SEARCHAPI_API_KEY", "sa-test-key")
    monkeypatch.delenv("SEARCHAPI_RESOLVE_LINKS", raising=False)
    monkeypatch.setattr(web_search_tool.requests, "get", fake_get)
    monkeypatch.setattr(web_search_tool.requests, "post", fake_post)
    monkeypatch.setattr(web_search_tool.time, "sleep", fake_sleep)
    monkeypatch.setattr(web_search_tool.time, "monotonic", lambda: fake.now)
    return fake


@pytest.mark.unit
@pytest.mark.parametrize(
    ("key", "pattern"),
    [(None, "is not set"), ("  ", "is not set"), ("sa-\nkey", "not valid in an HTTP")],
)
def test_searchapi_search_rejects_unusable_keys(monkeypatch, searchapi, key, pattern):
    if key is None:
        monkeypatch.delenv("SEARCHAPI_API_KEY")
    else:
        monkeypatch.setenv("SEARCHAPI_API_KEY", key)

    with pytest.raises(RuntimeError, match=f"SEARCHAPI_API_KEY.*{pattern}") as excinfo:
        _new_tool()._search_with_searchapi(query="x", max_results=1)

    assert "sa-" not in str(excinfo.value)
    assert searchapi.gets == []


@pytest.mark.unit
def test_searchapi_search_sends_documented_request_and_parses_results(
    monkeypatch, searchapi
):
    monkeypatch.setenv("SEARCHAPI_API_KEY", "  sa-test-key\n")

    results = _new_tool()._search_with_searchapi(query="crispr", max_results=5)

    ((url, kwargs),) = searchapi.gets
    assert url == "https://www.searchapi.io/api/v1/search"
    assert kwargs["params"] == {
        "engine": "google",
        "q": "crispr",
        "gl": "us",
        "hl": "en",
        "safe": "blur",
    }
    assert kwargs["headers"]["Authorization"] == "Bearer sa-test-key"
    assert kwargs["headers"]["User-Agent"] == "ToolUniverse/1.0"
    assert kwargs["timeout"] == 30
    assert kwargs["allow_redirects"] is False
    assert results == [
        {
            "title": "Title 1",
            "url": "https://example.com/1",
            "snippet": "Snippet 1",
            "rank": 1,
        }
    ]
    assert searchapi.posts == []


@pytest.mark.unit
@pytest.mark.parametrize(
    ("region", "gl", "hl"),
    [
        ("us-en", "us", "en"),
        ("cn-zh", "cn", "zh-cn"),
        ("uk-en", "uk", "en"),
        ("de-de", "de", "de"),
        ("fr-fr", "fr", "fr"),
        ("ja-jp", "jp", "ja"),
    ],
)
def test_searchapi_search_maps_region(searchapi, region, gl, hl):
    _new_tool()._search_with_searchapi(query="x", max_results=1, region=region)

    params = searchapi.gets[0][1]["params"]
    assert (params["gl"], params["hl"]) == (gl, hl)


@pytest.mark.unit
def test_searchapi_region_map_covers_the_declared_enum():
    config = next(t for t in _load_web_search_config() if t["name"] == "web_search")
    declared = config["parameter"]["properties"]["region"]["enum"]

    assert set(web_search_tool._SEARCHAPI_REGIONS) == set(declared)


@pytest.mark.unit
@pytest.mark.parametrize(
    ("safesearch", "safe"), [("on", "active"), ("moderate", "blur"), ("off", "off")]
)
def test_searchapi_search_maps_safesearch(searchapi, safesearch, safe):
    _new_tool()._search_with_searchapi(query="x", max_results=1, safesearch=safesearch)

    assert searchapi.gets[0][1]["params"]["safe"] == safe


@pytest.mark.unit
def test_searchapi_search_prefers_the_request_scoped_key(searchapi):
    tool = _new_tool()

    with credential_context({"SEARCHAPI_API_KEY": "sa-request-key"}):
        tool._search_with_searchapi(query="x", max_results=1)

    headers = searchapi.gets[0][1]["headers"]
    assert headers["Authorization"] == "Bearer sa-request-key"


@pytest.mark.unit
@pytest.mark.parametrize(
    ("status_code", "payload", "pattern"),
    [
        (401, {"error": "Invalid API key."}, "rejected SEARCHAPI_API_KEY.*401"),
        (429, {"error": "slow down"}, "rate limit.*429.*slow down"),
        (400, {"error": "Unsupported value"}, "400.*Unsupported value"),
        (302, ValueError("not json"), "302.*Reason"),
        (502, ValueError("not json"), "502.*Reason"),
        (200, {"error": "Something else went wrong."}, "Something else went wrong"),
        (200, {}, "did not include organic_results"),
        (200, {"organic_results": {}}, "did not include organic_results"),
        (200, {"organic_results": [None, {"title": "t"}]}, "no usable link"),
        (200, ["not a dict"], "not a JSON object"),
        (200, ValueError("not json"), "not a JSON object"),
    ],
)
def test_searchapi_search_surfaces_failures(searchapi, status_code, payload, pattern):
    searchapi.search = _FakeSearchApiResponse(payload, status_code, "Reason")

    with pytest.raises(RuntimeError, match=pattern):
        _new_tool()._search_with_searchapi(query="x", max_results=1)


@pytest.mark.unit
@pytest.mark.parametrize(
    "payload",
    [
        {"error": "Google didn't return any results."},
        {"organic_results": []},
        {"search_metadata": {"status": "Success"}, "ai_overview": {}},
    ],
)
def test_searchapi_empty_results_fall_back_without_provider_error(
    monkeypatch, searchapi, payload
):
    searchapi.search = _FakeSearchApiResponse(payload)
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )

    data = tool.run({"query": "x", "backend": "searchapi"})["data"]

    assert data["attempted_backends"] == ["searchapi", "auto"]
    assert data["backend_used"] == "auto"
    assert "searchapi" not in data.get("provider_errors", {})


@pytest.mark.unit
def test_searchapi_search_skips_malformed_items_and_truncates(searchapi):
    searchapi.search = _FakeSearchApiResponse(
        {
            "organic_results": [
                None,
                {"link": ""},
                {"link": "https://example.com/a", "title": None, "snippet": 3},
                _searchapi_row(2),
                _searchapi_row(3, token="beyond-the-limit"),
            ]
        }
    )

    results = _new_tool()._search_with_searchapi(query="x", max_results=2)

    assert [(r["title"], r["url"], r["snippet"], r["rank"]) for r in results] == [
        ("", "https://example.com/a", "", 1),
        ("Title 2", "https://example.com/2", "Snippet 2", 2),
    ]
    assert searchapi.posts == []


def _set_redirect_rows(searchapi):
    """Rows 1 and 3 are redirects, row 2 is a direct link."""
    searchapi.search = _FakeSearchApiResponse(
        {
            "organic_results": [
                _searchapi_row(1, token="t1", domain="one.example"),
                _searchapi_row(2),
                _searchapi_row(3, token="t3", domain=None),
            ]
        }
    )


def _search_and_resolve(monkeypatch, searchapi, *replies):
    monkeypatch.setenv("SEARCHAPI_RESOLVE_LINKS", "true")
    _set_redirect_rows(searchapi)
    searchapi.resolve = [
        reply if not isinstance(reply, tuple) else _resolve_reply(*reply)
        for reply in replies
    ]
    return _new_tool()._search_with_searchapi(query="x", max_results=10)


def _resolve_reply(results, retry_after=None):
    return _FakeSearchApiResponse({"results": results, "retry_after": retry_after})


def _assert_kept_as_redirect(result, title):
    assert result["url"] == _SEARCHAPI_REDIRECT
    assert result["url_is_redirect"] is True
    assert result["title"] == title


@pytest.mark.unit
def test_searchapi_resolves_all_redirects_in_one_call(monkeypatch, searchapi):
    results = _search_and_resolve(
        monkeypatch,
        searchapi,
        (
            [
                {"id": "2", "link": "https://three.example/page"},
                {"id": "0", "link": "https://one.example/page"},
            ],
        ),
    )

    ((url, kwargs),) = searchapi.posts
    assert url == "https://www.searchapi.io/api/v1/search"
    assert kwargs["params"] == {"engine": "google_resolve"}
    assert kwargs["json"] == {
        "results": [{"link_token": "t1", "id": "0"}, {"link_token": "t3", "id": "2"}]
    }
    assert kwargs["headers"]["Authorization"] == "Bearer sa-test-key"
    assert kwargs["allow_redirects"] is False
    assert [r["url"] for r in results] == [
        "https://one.example/page",
        "https://example.com/2",
        "https://three.example/page",
    ]
    assert [r["title"] for r in results] == ["Title 1", "Title 2", "Title 3"]
    assert not any("url_is_redirect" in r for r in results)


@pytest.mark.unit
def test_searchapi_sends_unready_tokens_again_after_retry_after(monkeypatch, searchapi):
    results = _search_and_resolve(
        monkeypatch,
        searchapi,
        (
            [
                {"id": "0", "link": "https://one.example/page"},
                {"id": "2", "link_token": "t3"},
            ],
            4,
        ),
        ([{"id": "2", "link": "https://three.example/page"}],),
    )

    assert searchapi.sleeps == [4]
    assert searchapi.posts[1][1]["json"] == {
        "results": [{"link_token": "t3", "id": "2"}]
    }
    assert results[2]["url"] == "https://three.example/page"


@pytest.mark.unit
def test_searchapi_does_not_resend_a_token_with_an_error(monkeypatch, searchapi):
    results = _search_and_resolve(
        monkeypatch,
        searchapi,
        (
            [
                {"id": "0", "link_token": "t1", "error": "cannot resolve"},
                {"id": "2", "link": "https://three.example/page"},
            ],
            4,
        ),
    )

    assert len(searchapi.posts) == 1
    _assert_kept_as_redirect(results[0], "Title 1 (one.example)")
    assert "url_is_redirect" not in results[2]


@pytest.mark.unit
def test_searchapi_stops_after_two_rounds_without_progress(monkeypatch, searchapi):
    waiting = [{"id": "0", "link_token": "t1"}, {"id": "2", "link_token": "t3"}]

    results = _search_and_resolve(monkeypatch, searchapi, (waiting, 1), (waiting, 1))

    assert len(searchapi.posts) == 2
    _assert_kept_as_redirect(results[0], "Title 1 (one.example)")
    _assert_kept_as_redirect(results[2], "Title 3")


@pytest.mark.unit
def test_searchapi_does_not_wait_past_the_total_budget(monkeypatch, searchapi):
    waiting = [{"id": "0", "link_token": "t1"}, {"id": "2", "link_token": "t3"}]

    results = _search_and_resolve(monkeypatch, searchapi, (waiting, 600))

    assert len(searchapi.posts) == 1
    assert searchapi.sleeps == []
    assert searchapi.posts[0][1]["timeout"] == 55
    assert results[0]["url_is_redirect"] is True


@pytest.mark.unit
@pytest.mark.parametrize(
    "reply",
    [
        web_search_tool.requests.Timeout("simulated"),
        _FakeSearchApiResponse({"error": "boom"}, status_code=500),
        _FakeSearchApiResponse(ValueError("not json")),
        _FakeSearchApiResponse({"results": "nope"}),
        _FakeSearchApiResponse({"results": [None, {"id": "9", "link": "https://x"}]}),
        _FakeSearchApiResponse(
            {
                "results": [
                    {"id": "0", "link": "javascript:alert(1)"},
                    {"id": "2", "link": None},
                ]
            }
        ),
    ],
)
def test_searchapi_resolve_failure_keeps_the_search(monkeypatch, searchapi, reply):
    results = _search_and_resolve(monkeypatch, searchapi, reply, reply)

    assert len(results) == 3
    _assert_kept_as_redirect(results[0], "Title 1 (one.example)")
    assert results[1]["url"] == "https://example.com/2"


@pytest.mark.unit
@pytest.mark.parametrize("switch", [None, "", "false"])
def test_searchapi_keeps_and_marks_redirects_by_default(monkeypatch, searchapi, switch):
    if switch is not None:
        monkeypatch.setenv("SEARCHAPI_RESOLVE_LINKS", switch)
    _set_redirect_rows(searchapi)

    results = _new_tool()._search_with_searchapi(query="x", max_results=10)

    assert searchapi.posts == []
    _assert_kept_as_redirect(results[0], "Title 1 (one.example)")
    assert "url_is_redirect" not in results[1]
    _assert_kept_as_redirect(results[2], "Title 3")


@pytest.mark.unit
def test_searchapi_run_forwards_controls(searchapi):
    result = _new_tool().run(
        {
            "query": "x",
            "backend": "searchapi",
            "region": "ja-jp",
            "safesearch": "off",
        }
    )

    assert searchapi.gets[0][1]["params"] == {
        "engine": "google",
        "q": "x",
        "gl": "jp",
        "hl": "ja",
        "safe": "off",
    }
    data = result["data"]
    assert result["status"] == "success"
    assert data["backend_used"] == "searchapi"
    assert data["attempted_backends"] == ["searchapi"]
    assert "www.searchapi.io" in data["provider_notice"]
    assert "patient-identifying" in data["provider_notice"]


@pytest.mark.unit
def test_searchapi_backend_without_key_falls_back_to_auto(monkeypatch, searchapi):
    monkeypatch.delenv("SEARCHAPI_API_KEY")
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "F", "url": "https://fallback.example", "snippet": "", "rank": 1}
        ],
    )

    data = tool.run({"query": "x", "backend": "searchapi"})["data"]

    assert data["backend_used"] == "auto"
    assert data["attempted_backends"] == ["searchapi", "auto"]
    assert "SEARCHAPI_API_KEY" in data["provider_errors"]["searchapi"]
    assert data["provider_notice"] == web_search_tool.SEARCHAPI_PROVIDER_NOTICE


@pytest.mark.unit
def test_searchapi_all_provider_failure_keeps_disclosure(monkeypatch):
    tool = _new_tool()

    def always_fail(**kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(tool, "_search_with_searchapi", always_fail)
    monkeypatch.setattr(tool, "_search_with_ddgs", always_fail)
    monkeypatch.setattr(tool, "_search_with_duckduckgo_html", always_fail)
    monkeypatch.setattr(tool, "_search_with_wikipedia_api", always_fail)

    data = tool.run({"query": "x", "backend": "searchapi"})["data"]

    assert data["backend_used"] == "none"
    assert data["all_providers_failed"] is True
    assert data["provider_notice"] == web_search_tool.SEARCHAPI_PROVIDER_NOTICE


@pytest.mark.unit
def test_auto_backend_does_not_call_searchapi(monkeypatch, searchapi):
    tool = _new_tool()
    monkeypatch.setattr(
        tool,
        "_search_with_ddgs",
        lambda **kwargs: [
            {"title": "D", "url": "https://default.example", "snippet": "", "rank": 1}
        ],
    )

    data = tool.run({"query": "x", "backend": "auto"})["data"]

    assert searchapi.gets == []
    assert "searchapi" not in data["attempted_backends"]
    assert "provider_notice" not in data


@pytest.mark.unit
def test_api_documentation_search_forwards_searchapi_backend(searchapi):
    data = _new_api_docs_tool().run({"query": "FastMCP", "backend": "searchapi"})[
        "data"
    ]

    assert len(searchapi.gets) == 1
    assert data["backend_used"] == "searchapi"
    assert "www.searchapi.io" in data["provider_notice"]


@pytest.mark.unit
def test_web_search_config_declares_searchapi():
    configs = {t["name"]: t for t in _load_web_search_config()}

    for name in ("web_search", "web_api_documentation_search"):
        backend = configs[name]["parameter"]["properties"]["backend"]
        assert "searchapi" in backend["enum"]
        assert "https://www.searchapi.io/api/v1/search" in backend["description"]
    assert "SEARCHAPI_API_KEY" in configs["web_search"]["optional_api_keys"]
    assert "SEARCHAPI_API_KEY" in configs["web_search"]["api_key_info"]


@pytest.mark.integration
@pytest.mark.network
@pytest.mark.require_api_keys
def test_searchapi_backend_live_call():
    """Opt-in live check against the real endpoint (excluded by default via the
    `network` and `require_api_keys` markers). Skips without SEARCHAPI_API_KEY."""
    import os

    if not os.environ.get("SEARCHAPI_API_KEY"):
        pytest.skip("SEARCHAPI_API_KEY is not set")

    result = _new_tool().run(
        {
            "query": "python asyncio event loop",
            "backend": "searchapi",
            "max_results": 3,
        }
    )

    data = result["data"]
    assert result["status"] == "success"
    assert data["backend_used"] == "searchapi", data.get("provider_errors")
    assert 1 <= data["total_results"] <= 3
    assert data["results"][0]["url"].startswith("http")
    assert data["results"][0]["rank"] == 1
    assert "www.searchapi.io" in data["provider_notice"]
