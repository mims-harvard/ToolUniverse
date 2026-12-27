"""Exercise the Context backend through ToolUniverse and a real HTTP provider."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tooluniverse import ToolUniverse, credential_context, web_search_tool

pytestmark = pytest.mark.integration


@pytest.fixture
def context_server(monkeypatch):
    state = {"status": 200, "payload": {"results": []}, "requests": []}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            state["requests"].append(
                {
                    "path": self.path,
                    "body": json.loads(
                        self.rfile.read(int(self.headers["Content-Length"]))
                    ),
                    "authorization": self.headers.get("Authorization"),
                }
            )
            if state.get("disconnect"):
                self.close_connection = True
                return
            self.send_response(state["status"])
            self.send_header("Content-Type", "application/json")
            if state.get("redirect"):
                self.send_header("Location", "/redirect-target")
            self.end_headers()
            self.wfile.write(state.get("raw", json.dumps(state["payload"]).encode()))

        def do_GET(self):
            state["redirected"] = True
            self.send_response(200)
            self.end_headers()

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setattr(
        web_search_tool,
        "CONTEXT_SEARCH_URL",
        f"http://127.0.0.1:{server.server_port}/v1/search",
        raising=False,
    )
    monkeypatch.setenv("CONTEXT_DEV_API_KEY", "context-operator-test-key")
    monkeypatch.setattr(
        web_search_tool.WebSearchTool,
        "_search_with_ddgs",
        lambda *args, **kwargs: [
            {
                "title": "Fallback",
                "url": "https://fallback.invalid",
                "snippet": "",
                "rank": 1,
            }
        ],
    )
    tu = ToolUniverse(load_workspace=False)
    tu.load_tools(include_tools=["web_search", "web_api_documentation_search"])
    yield state, tu
    tu.close()
    server.shutdown()
    server.server_close()
    thread.join()


def call(tu, **arguments):
    return tu.run(
        {
            "name": "web_search",
            "arguments": {"query": "asyncio", "backend": "context", **arguments},
        }
    )


@pytest.mark.parametrize("limit,expected", [(0, 1), (3, 3), (80, 50)])
def test_context_native_request_and_scoped_credentials(context_server, limit, expected):
    """Native dispatch sends bounded Highlights requests with scoped Bearer auth."""
    state, tu = context_server
    state["payload"] = {
        "results": [
            {
                "url": "https://docs.python.org",
                "title": "Docs",
                "highlights": ["Relevant text"],
            }
        ]
    }
    with credential_context({"CONTEXT_DEV_API_KEY": "context-request-test-key"}):
        result = call(tu, max_results=limit)
    if limit not in range(1, 51):
        assert "error" in result
        assert not state["requests"]
        return
    assert result["data"]["backend_used"] == "context"
    assert result["data"]["attempted_backends"] == ["context"]
    assert result["data"]["results"] == [
        {
            "url": "https://docs.python.org",
            "title": "Docs",
            "snippet": "Relevant text",
            "rank": 1,
        }
    ]
    request = state["requests"][0]
    assert request["path"] == "/v1/search"
    assert request["body"] == {
        "query": "asyncio",
        "limit": expected,
        "index": {"id": "web", "highlights": {}},
    }
    assert request["authorization"] == "Bearer context-request-test-key"
    assert "patient-identifying" in result["data"]["provider_notice"]


def test_context_native_partial_hits_and_description_fallback(context_server):
    """Malformed hits do not discard healthy links or description-only results."""
    state, tu = context_server
    state["payload"] = {
        "results": [
            None,
            {},
            {"url": " "},
            {"url": 12},
            {
                "url": "https://a.invalid",
                "title": None,
                "description": "Fallback description",
                "highlights": [],
            },
            {"url": "https://b.invalid", "highlights": [None, "One", 12, "Two"]},
            {"url": "https://c.invalid", "highlights": ["x" * 5000]},
        ]
    }
    result = call(tu, max_results=2)
    assert result["data"]["results"] == [
        {
            "url": "https://a.invalid",
            "title": "",
            "snippet": "Fallback description",
            "rank": 1,
        },
        {"url": "https://b.invalid", "title": "", "snippet": "One\n\nTwo", "rank": 2},
    ]
    result = call(tu, max_results=3)
    assert len(result["data"]["results"][2]["snippet"]) <= 4000


def test_context_native_rejects_unsafe_result_urls(context_server):
    """Only ordinary web links without embedded credentials are returned."""
    state, tu = context_server
    state["payload"] = {
        "results": [
            {"url": "javascript:alert(1)"},
            {"url": "ftp://example.com/file"},
            {"url": "https://private:password@example.com"},
            {"url": "https://[broken"},
            {"url": "relative/path"},
            {"url": " https://example.com/valid "},
        ]
    }
    result = call(tu)
    assert result["data"]["results"] == [
        {"url": "https://example.com/valid", "title": "", "snippet": "", "rank": 1}
    ]


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_context_native_redirects_are_not_followed(context_server, status):
    """The authenticated fixed-endpoint request cannot follow provider redirects."""
    state, tu = context_server
    state.update(status=status, redirect=True)
    result = call(tu)
    assert f"HTTP {status}" in result["data"]["provider_errors"]["context"]
    assert len(state["requests"]) == 1
    assert not state.get("redirected")


@pytest.mark.parametrize("status", [401, 402, 403, 422, 429, 500, 503])
def test_context_native_http_errors_are_safe_and_disclosed(
    context_server, status, caplog
):
    """Provider errors retain HTTP status without copying body credentials."""
    state, tu = context_server
    marker = "context-sensitive-'quote-\\\\repr"
    state.update(status=status, payload={"error": marker, "details": repr(marker)})
    result = call(tu)
    data = result["data"]
    assert data["backend_used"] == "auto"
    assert data["attempted_backends"] == ["context", "auto"]
    assert f"HTTP {status}" in data["provider_errors"]["context"]
    assert "api.context.dev/v1/search" in data["provider_notice"]
    assert marker not in json.dumps(result) + caplog.text
    assert repr(marker) not in json.dumps(result) + caplog.text
    assert "context-sensitive" not in json.dumps(result) + caplog.text


@pytest.mark.parametrize(
    "payload", [None, [], {}, {"results": {}}, {"results": [None, {}]}]
)
def test_context_native_malformed_response_is_disclosed(context_server, payload):
    """Malformed envelopes or entirely invalid hits cannot masquerade as success."""
    state, tu = context_server
    state["payload"] = payload
    result = call(tu)
    assert result["data"]["backend_used"] == "auto"
    assert "context" in result["data"]["provider_errors"]


def test_context_native_empty_result_preserves_host_fallback(context_server):
    """A genuinely empty Context result follows the existing fallback contract."""
    state, tu = context_server
    result = call(tu)
    assert result["data"]["backend_used"] == "auto"
    assert result["data"]["attempted_backends"] == ["context", "auto"]
    assert "context" not in result["data"].get("provider_errors", {})


@pytest.mark.parametrize("status", [200, 401, 500])
def test_context_native_broken_body_keeps_safe_status(context_server, status):
    """Invalid JSON stays sanitized and does not erase a known HTTP error."""
    state, tu = context_server
    state.update(status=status, raw=b"context-private-not-json")
    result = call(tu)
    error = result["data"]["provider_errors"]["context"]
    assert "context-private-not-json" not in json.dumps(result)
    assert f"HTTP {status}" in error if status != 200 else "JSON" in error


def test_context_native_disconnect_is_sanitized(context_server):
    """A real provider disconnect becomes a safe error while fallback remains visible."""
    state, tu = context_server
    state["disconnect"] = True
    result = call(tu)
    assert (
        result["data"]["provider_errors"]["context"] == "Context Search request failed."
    )


def test_context_native_invalid_header_never_reflects_key(context_server, caplog):
    """Requests header validation must not surface raw or escaped credential text."""
    state, tu = context_server
    with credential_context({"CONTEXT_DEV_API_KEY": "context-private\nheader"}):
        result = call(tu)
    assert (
        result["data"]["provider_errors"]["context"] == "Context Search request failed."
    )
    assert "context-private" not in json.dumps(result) + caplog.text
    assert not state["requests"]


def test_context_native_query_limit_does_not_dispatch(context_server):
    """Context's documented 500-character query limit is enforced locally."""
    state, tu = context_server
    result = call(tu, query="x" * 501)
    assert "500" in result["data"]["provider_errors"]["context"]
    assert not state["requests"]


@pytest.mark.parametrize("query", ["", None, []])
def test_context_native_invalid_query_does_not_dispatch(context_server, query):
    """The existing public input-validation contract prevents malformed queries."""
    state, tu = context_server
    result = call(tu, query=query)
    assert result["status"] == "error" or "error" in result
    assert not state["requests"]


def test_context_native_numeric_query_is_written_out(context_server):
    """A number for the text parameter is written out, as ToolUniverse does
    for every text parameter since #1332, and reaches Context as text."""
    state, tu = context_server
    state["payload"] = {"results": [{"url": "https://docs.python.org", "title": "42"}]}
    result = call(tu, query=42)
    assert result["status"] == "success"
    assert [request["body"]["query"] for request in state["requests"]] == ["42"]


@pytest.mark.parametrize("controls", [{"region": "uk-en"}, {"safesearch": "off"}])
def test_context_native_unsupported_controls_do_not_dispatch(context_server, controls):
    """Unsupported non-default filters are rejected before any provider call."""
    state, tu = context_server
    result = call(tu, **controls)
    assert result["status"] == "error"
    assert not state["requests"]


def test_context_native_missing_key_and_default_isolation(context_server, monkeypatch):
    """Missing keys disclose fallback; default searches never dispatch to Context."""
    state, tu = context_server
    monkeypatch.delenv("CONTEXT_DEV_API_KEY")
    result = call(tu)
    assert "CONTEXT_DEV_API_KEY" in result["data"]["provider_errors"]["context"]
    assert not state["requests"]
    result = call(tu, backend="auto")
    assert "context" not in result["data"]["attempted_backends"]
    assert not state["requests"]


def test_context_api_documentation_native_entrypoint(context_server):
    """The second public tool forwards the enhanced query exactly once."""
    state, tu = context_server
    state["payload"] = {
        "results": [{"url": "https://docs.python.org", "description": "Docs"}]
    }
    result = tu.run(
        {
            "name": "web_api_documentation_search",
            "arguments": {"query": "asyncio", "backend": "context"},
        }
    )
    assert result["data"]["backend_used"] == "context"
    assert (
        state["requests"][0]["body"]["query"]
        == '"asyncio" API documentation official docs'
    )
