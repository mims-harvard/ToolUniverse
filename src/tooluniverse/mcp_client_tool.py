"""
MCP Client Tool for ToolUniverse

This module provides a tool that acts as a client to connect to an existing MCP server,
supporting all MCP functionality including tools, resources, and prompts.
"""

import json
import asyncio
import copy
import hashlib
import importlib
import inspect
import re
import websockets
from contextlib import asynccontextmanager
from typing import Dict, List, Any, Optional
from urllib.parse import urljoin
import warnings
from mcp.client.session import ClientSession
from mcp.client import streamable_http as _streamable_http
from mcp.types import PaginatedRequestParams
from .base_tool import BaseTool
from .credentials import (
    get_credential,
    has_credential_context,
    is_credential_name,
)
from .tool_registry import register_tool
from .logging_config import get_logger
from .remote_connections import global_env_file
from .mcp_contract_compat import (
    classify as classify_contract_drift,
    load_reviewed_contracts,
    pinned_tool_from_reviewed,
)
import os

logger = get_logger(__name__)


# The MCP Python SDK renamed this transport: streamablehttp_client -- keyword
# arguments for headers / timeout / sse_read_timeout / httpx_client_factory --
# was deprecated in 1.x in favour of streamable_http_client, which takes one
# pre-built client and nothing else, and removed in 2.0.
#
# 1.30 ships BOTH, so the presence of the new name says nothing about which
# generation is installed. Prefer the old one wherever it still exists: that
# keeps the path this package already takes on every supported 1.x exactly as
# it is, and leaves the new path for the only case that needs it, 2.0, where
# the old name is gone. Measured, 1.30's streamable_http_client still yields a
# 3-tuple and does not accept max_sse_event_size at all.
_SDK_HAS_LEGACY_TRANSPORT = hasattr(_streamable_http, "streamablehttp_client")


def _sdk_http_utils():
    """The SDK's own httpx helper module, or None once it moves."""
    try:
        from mcp.shared import _httpx_utils

        return _httpx_utils
    except ImportError:  # pragma: no cover - private, could move in any release
        return None


# streamablehttp_client applied these itself. A bare httpx2.AsyncClient falls
# back to a flat 5 second timeout instead, shorter than almost any real tool
# call, so on the 2.0 path both halves have to be stated. Read them from the
# SDK rather than copying the numbers, so they stay the SDK's own defaults.
_DEFAULT_CONNECT_TIMEOUT = float(
    getattr(_sdk_http_utils(), "MCP_DEFAULT_TIMEOUT", 30.0)
)
_DEFAULT_SSE_READ_TIMEOUT = float(
    getattr(_sdk_http_utils(), "MCP_DEFAULT_SSE_READ_TIMEOUT", 300.0)
)


def _httpx_module():
    """The HTTP library the installed SDK itself speaks.

    Taken from the SDK's own module, not guessed from an import name. httpx
    and httpx2 types are not interchangeable and the mismatch is silent:
    httpx.Timeout(httpx2.Timeout(30, read=960)) does not raise, it nests,
    leaving .read holding a Timeout object and the real read limit never
    applied. Measured. Both libraries are installed side by side in practice
    -- anything depending on either pulls it in -- so the presence of a name
    is not evidence of which one this transport will type check against.
    """
    utils = _sdk_http_utils()
    for name in ("httpx2", "httpx"):
        module = getattr(utils, name, None)
        if module is not None:
            return module
    return importlib.import_module(
        "httpx" if _SDK_HAS_LEGACY_TRANSPORT else "httpx2"
    )  # pragma: no cover - the SDK's module is where these come from


def _http_timeout(timeout=None, sse_read_timeout=None):
    """The connect/read split, expressed for whichever library is installed."""
    return _httpx_module().Timeout(
        _DEFAULT_CONNECT_TIMEOUT if timeout is None else timeout,
        read=(
            _DEFAULT_SSE_READ_TIMEOUT if sse_read_timeout is None else sse_read_timeout
        ),
    )


def _accepted_kwargs(func):
    """Which keyword arguments this build of the transport actually takes."""
    try:
        return set(inspect.signature(func).parameters)
    except (TypeError, ValueError):  # pragma: no cover - not introspectable
        return set()


@asynccontextmanager
async def _open_streamable_http(
    endpoint, headers=None, timeout=None, sse_read_timeout=None, client_factory=None
):
    """Yield (read_stream, write_stream) from either generation of the SDK."""
    legacy = getattr(_streamable_http, "streamablehttp_client", None)
    if legacy is not None:
        kwargs = {"headers": headers or None, "httpx_client_factory": client_factory}
        if timeout is not None:
            kwargs["timeout"] = timeout
        if sse_read_timeout is not None:
            kwargs["sse_read_timeout"] = sse_read_timeout
        async with legacy(endpoint, **kwargs) as streams:
            # 1.x yields a third element, the get_session_id callback, which
            # nothing here uses and 2.0 removed.
            yield streams[0], streams[1]
        return

    modern = _streamable_http.streamable_http_client
    extra = {}
    if "max_sse_event_size" in _accepted_kwargs(modern):
        # 2.0 added a 1 MiB ceiling on a single SSE event, which is a ceiling
        # on one tool result: 1.x had none, and these tools return results
        # well past it (a MedlinePlus index is 411 KB, a structure prediction
        # far more). None restores the old behaviour, so the upgrade itself
        # adds no new way to fail. Choosing a real bound is a separate change
        # and needs a measurement of what results weigh, not a number here.
        extra["max_sse_event_size"] = None
    http_client = client_factory(
        headers=headers or None,
        timeout=_http_timeout(timeout, sse_read_timeout),
    )
    async with http_client:
        async with modern(endpoint, http_client=http_client, **extra) as streams:
            yield streams[0], streams[1]


def _use_known_output_schema(session: Any, tool_name: str, known: Optional[str]):
    """Let ``session`` check one tool's answer without listing the server's tools.

    The library checks each answer against the tool's output schema and lists every
    tool of the server when its per-session record lacks it. Sessions here live for
    one call, so that was a full listing per call. ``known`` is the server's own
    schema from an earlier listing, as JSON ("null": it declares none), or None when
    it is not known.

    The record and the check are not the same in every library version. Where either
    is missing, nothing is changed and the library lists as it always did.

    An answer that fails the known schema is checked again against a fresh listing,
    so a server that changed its schema since then is not reported as wrong, and the
    error for a wrong answer is the one the library gives on its own.
    """
    if known is None:
        return
    schemas = getattr(session, "_tool_output_schemas", None)
    if not isinstance(schemas, dict):
        return
    # Public in 2.x, private in 1.x.
    for hook in ("validate_tool_result", "_validate_tool_result"):
        check = getattr(session, hook, None)
        if inspect.iscoroutinefunction(check):
            break
    else:
        return

    async def check_known_then_listed(name, result):
        if name == tool_name and name in schemas:
            try:
                return await check(name, result)
            except RuntimeError:
                schemas.pop(name, None)
        return await check(name, result)

    schemas[tool_name] = json.loads(known)
    setattr(session, hook, check_known_then_listed)


def _unwrap_mcp_tool_result(result: Any) -> Any:
    """Return the value of a standard MCP tools/call response when unambiguous."""
    if not isinstance(result, dict):
        return result

    content = result.get("content")
    if result.get("isError"):
        error_parts = [
            str(item.get("text"))
            for item in content or []
            if isinstance(item, dict)
            and item.get("type") == "text"
            and item.get("text") is not None
        ]
        detail: Any = "\n".join(error_parts) or result.get("structuredContent")
        return {"status": "error", "error": detail or "remote MCP tool failed"}

    structured = result.get("structuredContent")
    if structured is not None:
        return structured

    if not isinstance(content, list) or len(content) != 1:
        return result
    item = content[0]
    if not isinstance(item, dict) or item.get("type") != "text":
        return result
    text = item.get("text")
    if not isinstance(text, str):
        return result
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return text


_VARIABLE = re.compile(r"\$(?:\{([^}]+)\}|([A-Za-z0-9_]+))")


def _variable_names(template: str) -> List[str]:
    """The ``$NAME`` / ``${NAME}`` variables of a template, as os.path.expandvars reads them."""
    return [braced or bare for braced, bare in _VARIABLE.findall(template)]


def _expand_with(template: str, resolve) -> str:
    """os.path.expandvars, with ``resolve`` as the source; an unknown name stays as written."""

    def value(match):
        found = resolve(match.group(1) or match.group(2))
        return match.group(0) if found is None else found

    return _VARIABLE.sub(value, template)


class BaseMCPClient:
    """
    Base MCP client with common functionality shared between MCPClientTool and MCPAutoLoaderTool.
    Provides session management, request handling, and async cleanup patterns.
    """

    def __init__(
        self,
        server_url: str,
        transport: str = "http",
        timeout: int = 30,
        headers: Optional[Dict[str, str]] = None,
        auth_env: str = "",
        http_headers_from_env: Optional[Dict[str, Any]] = None,
    ):
        self.server_url_template = server_url
        self.server_url = os.path.expandvars(server_url)
        if self._url_credentials():
            # Shown in configs and logs, so a key written into the address stays a name.
            self.server_url = _expand_with(
                server_url,
                lambda name: None if is_credential_name(name) else os.environ.get(name),
            )
        # Normalize transport for backward compatibility: treat 'stdio' as HTTP
        normalized_transport = (
            transport.lower() if isinstance(transport, str) else "http"
        )
        if normalized_transport == "stdio":
            normalized_transport = "http"
        self.transport = normalized_transport
        self.timeout = timeout
        self.http_headers_from_env = http_headers_from_env or {}
        self.session = None
        # (status, JSON body) of the last HTTP error response in the current request; see
        # _recording_client_factory.
        self._last_http_error = None
        self.header_templates = dict(headers or {})
        self.auth_env = auth_env
        self.headers = self._expand_header_templates()
        if auth_env:
            token = (get_credential(auth_env) or "").strip()
            if token:
                self.headers["Authorization"] = f"Bearer {token}"
        # What __init__ put there; a request resolves these again for its own caller.
        self._configured_headers = {
            str(name).strip() for name in self.header_templates
        } | ({"Authorization"} if auth_env else set())

        # Validate transport (accept 'stdio' via normalization above)
        supported_transports = ["http", "websocket"]
        if self.transport not in supported_transports:
            # Keep message concise to satisfy line length rules
            raise ValueError("Invalid transport")

        if not isinstance(self.http_headers_from_env, dict):
            raise ValueError("http_headers_from_env must be an object")

    def _url_credentials(self) -> List[str]:
        """Names of the keys that are written into the server address itself."""
        return [
            name
            for name in _variable_names(self.server_url_template)
            if is_credential_name(name)
        ]

    def _expand_header_templates(self) -> Dict[str, str]:
        """Headers from the config, with ``${NAME}`` filled in for the current caller.

        Inside a request scope a header whose variable the caller did not bring is left out.
        It is not filled from the process environment, whose key belongs to someone else.
        """
        headers = {}
        for name, value in self.header_templates.items():
            header_name = str(name).strip()
            template = str(value)
            if not has_credential_context():
                expanded = os.path.expandvars(template).strip()
            elif any(
                not get_credential(variable)
                for variable in _variable_names(template)
                if variable in os.environ or is_credential_name(variable)
            ):
                continue
            else:
                expanded = _expand_with(template, get_credential).strip()
            if not header_name or "\r" in header_name or "\n" in header_name:
                raise ValueError("Invalid MCP header name")
            if "\r" in expanded or "\n" in expanded:
                raise ValueError("Invalid MCP header value")
            headers[header_name] = expanded
        return headers

    def _request_headers(self) -> Dict[str, str]:
        """All headers of one request, resolved for the caller it is made for.

        An instance can be built by one caller (or at startup, with the process's own keys)
        and used by another, so nothing resolved in ``__init__`` is reused here.
        """
        headers = {
            name: value
            for name, value in self.headers.items()
            if name not in self._configured_headers
        }
        headers.update(self._expand_header_templates())
        headers.update(self._resolve_http_headers())
        return headers

    def _request_url(self) -> str:
        """The server address of one request; differs only when it contains a key."""
        names = self._url_credentials()
        if not names:
            return self.server_url
        if has_credential_context():
            missing = sorted({name for name in names if not get_credential(name)})
            if missing:
                raise ValueError(
                    f"This remote server needs {', '.join(missing)}, which was not "
                    "supplied with the request."
                )
        return _expand_with(self.server_url, get_credential)

    def _resolve_http_headers(self) -> Dict[str, str]:
        """Resolve configured HTTP headers without storing secrets in tool configs.

        `auth_env` predates `http_headers_from_env` and is kept as a config-surface
        alias for it (CLI-saved connections still write `auth_env`), routed through
        the same validation and re-read fresh on every call instead of once at
        `__init__`, so a rotated token is picked up without restarting the tool.
        An explicit `Authorization` entry in `http_headers_from_env` wins if both
        are set.

        Values come from the request's own credentials when a request scope is active, and
        from the environment otherwise. A caller who brought no key gets no header, never
        the key of whoever runs the process.
        """
        mappings = dict(self.http_headers_from_env)
        if self.auth_env:
            mappings.setdefault(
                "Authorization", {"env": self.auth_env, "prefix": "Bearer "}
            )

        headers = {}
        for header_name, header_config in mappings.items():
            if (
                not isinstance(header_name, str)
                or not header_name
                or any(char in header_name for char in "\r\n:")
            ):
                raise ValueError("Invalid HTTP header name")

            if isinstance(header_config, str):
                env_name = header_config
                prefix = ""
            elif isinstance(header_config, dict):
                env_name = header_config.get("env")
                prefix = header_config.get("prefix", "")
            else:
                raise ValueError(
                    f"Invalid environment mapping for HTTP header {header_name}"
                )

            if not isinstance(env_name, str) or not re.fullmatch(
                r"[A-Za-z_][A-Za-z0-9_]*", env_name
            ):
                raise ValueError(
                    f"Invalid environment variable for HTTP header {header_name}"
                )
            if not isinstance(prefix, str) or any(char in prefix for char in "\r\n"):
                raise ValueError(f"Invalid prefix for HTTP header {header_name}")

            value = (get_credential(env_name) or "").strip()
            if value:
                # httpx/h11 echo an illegal header value, secret included, in errors.
                if any(not " " <= char <= "~" for char in value):
                    raise ValueError(f"Invalid value for HTTP header {header_name}")
                headers[header_name] = f"{prefix}{value}"
        return headers

    # Tool name -> the output schema the server itself declared, as JSON text: small,
    # and out of reach of anyone who edits a tool config in place. Never filled from
    # a config, whose return_schema may be reviewed or written by hand.
    _server_output_schemas: Dict[str, str] = {}

    async def _close_session(self):
        """Placeholder for compatibility; HTTP client calls are scoped per request."""
        return

    def _get_mcp_endpoint(self, path: str) -> str:
        """Get the full MCP endpoint URL"""
        if self.transport == "http":
            base_url = self._request_url()
            if not base_url.rstrip("/").endswith("/mcp"):
                # Preserve the legacy generated endpoint for bare server URLs,
                # but keep an explicitly configured /mcp slash shape exact.
                base_url = base_url.rstrip("/") + "/mcp/"
            if not path:
                return base_url
            return urljoin(base_url.rstrip("/") + "/", path)
        return self._request_url()

    def _recording_client_factory(self):
        """An HTTP client factory that remembers the last error response.

        A refusal can arrive on a request the MCP library sends from a background task -- the
        relay answers an ended sharing period with 402 on the notification after initialize.
        The library logs that error and raises an empty BrokenResourceError inside an exception
        group, so the status never reaches the caller: measured, a borrower saw "unhandled
        errors in a TaskGroup (1 sub-exception)" and was told the machine was offline.
        """
        utils = _sdk_http_utils()
        create_mcp_http_client = getattr(utils, "create_mcp_http_client", None)
        if create_mcp_http_client is None:  # pragma: no cover - private module
            _httpx = _httpx_module()

            def create_mcp_http_client(headers=None, timeout=None, auth=None):
                return _httpx.AsyncClient(
                    headers=headers, timeout=timeout, auth=auth, follow_redirects=True
                )

        def factory(headers=None, timeout=None, auth=None):
            client = create_mcp_http_client(headers=headers, timeout=timeout, auth=auth)

            async def remember(response):
                if response.status_code < 400:
                    return
                body = {}
                try:
                    await response.aread()
                    parsed = response.json()
                    if isinstance(parsed, dict):
                        body = parsed
                except Exception:  # noqa: BLE001 - a non-JSON error body still has a status
                    body = {}
                self._last_http_error = (response.status_code, body)

            client.event_hooks.setdefault("response", []).append(remember)
            return client

        return factory

    async def _make_mcp_request(
        self, method: str, params: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Make an MCP JSON-RPC request, exhausting HTTP discovery list pages."""
        self._last_http_error = None
        if self.transport == "http":
            endpoint = self._get_mcp_endpoint("")
            headers = self._request_headers()
            # A tool call is often real work on someone else's machine. The library's default
            # stops reading after 5 minutes: measured, a borrowed model that took 330 seconds
            # failed at 300 with "Cancelled via cancel scope ...; reason: deadline exceeded"
            # although the platform allowed it. Everything else keeps the default, so a wedged
            # server cannot hold a load for this long.
            long_read = REMOTE_CALL_READ_TIMEOUT if method == "tools/call" else None
            async with _open_streamable_http(
                endpoint,
                headers=headers,
                timeout=self.timeout,
                sse_read_timeout=long_read,
                client_factory=self._recording_client_factory(),
            ) as (
                read_stream,
                write_stream,
            ):
                async with ClientSession(read_stream, write_stream) as session:
                    await session.initialize()

                    if method in ("tools/list", "resources/list", "prompts/list"):
                        result_key = method.split("/")[0]
                        list_page = getattr(session, f"list_{result_key}")
                        result = (await list_page()).model_dump(
                            mode="json", by_alias=True
                        )
                        if method == "tools/list":
                            # First page only: it is all the library reads when it
                            # looks a schema up, so tools on later pages are never
                            # checked, and should not start to be.
                            self._server_output_schemas = {
                                tool["name"]: json.dumps(tool.get("outputSchema"))
                                for tool in result.get("tools", [])
                                if tool.get("name")
                            }
                        # Finish pagination before callers cache the catalog or
                        # select tools to register.
                        while result.get("nextCursor") is not None:
                            page = await list_page(
                                params=PaginatedRequestParams(
                                    cursor=result["nextCursor"]
                                )
                            )
                            page = page.model_dump(mode="json", by_alias=True)
                            result[result_key].extend(page[result_key])
                            result["nextCursor"] = page.get("nextCursor")
                    elif method == "tools/call":
                        if not params or "name" not in params:
                            raise ValueError("Missing tool name for tools/call")
                        _use_known_output_schema(
                            session,
                            params["name"],
                            self._server_output_schemas.get(params["name"]),
                        )
                        result = await session.call_tool(
                            params["name"], params.get("arguments") or {}
                        )
                    elif method == "resources/read":
                        if not params or "uri" not in params:
                            raise ValueError("Missing uri for resources/read")
                        result = await session.read_resource(params["uri"])
                    elif method == "prompts/get":
                        if not params or "name" not in params:
                            raise ValueError("Missing prompt name for prompts/get")
                        result = await session.get_prompt(
                            params["name"], params.get("arguments")
                        )
                    else:
                        raise ValueError(f"Unsupported MCP method: {method}")

                    if hasattr(result, "model_dump"):
                        # by_alias is what keeps the wire spelling. SDK 1.x
                        # named the fields isError / structuredContent /
                        # inputSchema, so a plain model_dump happened to emit
                        # them; 2.0 renamed every field to snake_case and left
                        # camelCase only on the aliases. Everything downstream
                        # reads the wire spelling, and reads it with .get():
                        # _unwrap_mcp_tool_result, MCPProxyTool's
                        # _normalize_result, the inputSchema the auto loader
                        # builds its parameters from, and the pinned contract
                        # comparison in mcp_contract_compat. Without this a
                        # failed call arrives with no isError key at all and
                        # is handed back as a success.
                        return result.model_dump(mode="json", by_alias=True)
                    return result

        elif self.transport == "websocket":
            async with websockets.connect(self._request_url()) as websocket:
                request_id = "1"
                payload = {"jsonrpc": "2.0", "id": request_id, "method": method}
                if params:
                    payload["params"] = params
                await websocket.send(json.dumps(payload))
                response = await websocket.recv()
                result = json.loads(response)

                if "error" in result:
                    raise Exception(f"MCP error: {result['error']}")

                return result.get("result", {})

        else:
            raise ValueError(f"Unsupported transport: {self.transport}")

    def _run_with_cleanup(self, async_func):
        """Common async execution pattern with proper cleanup"""
        try:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
            return loop.run_until_complete(async_func())
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.gather(*pending, return_exceptions=True)
                    )
                loop.close()
            except Exception:
                pass


@register_tool("MCPClientTool")
class MCPClientTool(BaseTool, BaseMCPClient):
    """
    A tool that acts as an MCP client to connect to existing MCP servers.
    Supports both HTTP and WebSocket transports.
    """

    def __init__(self, tool_config):
        BaseTool.__init__(self, tool_config)
        BaseMCPClient.__init__(
            self,
            server_url=tool_config.get("server_url", "http://localhost:8000"),
            transport=tool_config.get("transport", "http"),
            timeout=tool_config.get("timeout", 600),
            headers=tool_config.get("headers"),
            auth_env=tool_config.get("auth_env", ""),
            http_headers_from_env=tool_config.get("http_headers_from_env"),
        )

        # Debug logging for transport configuration
        tool_name = tool_config.get("name", "Unknown")
        logger.debug(
            f"MCP Tool Init: {tool_name} -> transport={self.transport}, server={self.server_url}"
        )

        self._tools_cache = None
        self._resources_cache = None
        self._prompts_cache = None

    async def list_tools(self) -> List[Dict[str, Any]]:
        """List available tools from the MCP server"""
        if self._tools_cache is None:
            result = await self._make_mcp_request("tools/list")
            self._tools_cache = result.get("tools", [])
        return self._tools_cache

    async def call_tool(self, name: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Call a tool on the MCP server"""
        params = {"name": name, "arguments": arguments}

        result = await self._make_mcp_request("tools/call", params)
        return result

    async def list_resources(self) -> List[Dict[str, Any]]:
        """List available resources from the MCP server"""
        if self._resources_cache is None:
            try:
                result = await self._make_mcp_request("resources/list")
                self._resources_cache = result.get("resources", [])
            except Exception:
                # Some servers might not support resources
                self._resources_cache = []
        return self._resources_cache

    async def read_resource(self, uri: str) -> Dict[str, Any]:
        """Read a resource from the MCP server"""
        params = {"uri": uri}
        result = await self._make_mcp_request("resources/read", params)
        return result

    async def list_prompts(self) -> List[Dict[str, Any]]:
        """List available prompts from the MCP server"""
        if self._prompts_cache is None:
            try:
                result = await self._make_mcp_request("prompts/list")
                self._prompts_cache = result.get("prompts", [])
            except Exception:
                # Some servers might not support prompts
                self._prompts_cache = []
        return self._prompts_cache

    async def get_prompt(
        self, name: str, arguments: Optional[Dict[str, Any]] = None
    ) -> Dict[str, Any]:
        """Get a prompt from the MCP server"""
        params = {"name": name}
        if arguments:
            params["arguments"] = arguments

        result = await self._make_mcp_request("prompts/get", params)
        return result

    def run(self, arguments):
        """
        Main run method for the tool.
        Supports different operations based on the 'operation' argument.
        """
        operation = arguments.get("operation", "call_tool")

        async def _run_async():
            try:
                if operation == "list_tools":
                    return await self._run_list_tools()
                elif operation == "call_tool":
                    return await self._run_call_tool(arguments)
                elif operation == "list_resources":
                    return await self._run_list_resources()
                elif operation == "read_resource":
                    return await self._run_read_resource(arguments)
                elif operation == "list_prompts":
                    return await self._run_list_prompts()
                elif operation == "get_prompt":
                    return await self._run_get_prompt(arguments)
                else:
                    return {
                        "status": "error",
                        "error": f"Unknown operation: {operation}",
                    }
            except Exception as e:
                return {"status": "error", "error": str(e)}
            finally:
                # Always clean up session
                await self._close_session()

        return self._run_with_cleanup(_run_async)

    async def _run_list_tools(self):
        """Run list_tools operation"""
        tools = await self.list_tools()
        return {"tools": tools}

    async def _run_call_tool(self, arguments):
        """Run call_tool operation"""
        tool_name = arguments.get("tool_name")
        tool_arguments = arguments.get("tool_arguments", {})

        if not tool_name:
            return {
                "status": "error",
                "error": "tool_name is required for call_tool operation",
            }

        result = await self.call_tool(tool_name, tool_arguments)
        return result

    async def _run_list_resources(self):
        """Run list_resources operation"""
        resources = await self.list_resources()
        return {"resources": resources}

    async def _run_read_resource(self, arguments):
        """Run read_resource operation"""
        uri = arguments.get("uri")

        if not uri:
            return {
                "status": "error",
                "error": "uri is required for read_resource operation",
            }

        result = await self.read_resource(uri)
        return result

    async def _run_list_prompts(self):
        """Run list_prompts operation"""
        prompts = await self.list_prompts()
        return {"prompts": prompts}

    async def _run_get_prompt(self, arguments):
        """Run get_prompt operation"""
        prompt_name = arguments.get("prompt_name")
        prompt_arguments = arguments.get("prompt_arguments", {})

        if not prompt_name:
            return {
                "status": "error",
                "error": "prompt_name is required for get_prompt operation",
            }

        result = await self.get_prompt(prompt_name, prompt_arguments)
        return result


# The platform caps one call at 15 minutes; wait a little longer so its own answer, which says
# whether the call ran, arrives instead of a local timeout.
REMOTE_CALL_READ_TIMEOUT = 16 * 60


def describe_remote_call_failure(
    exc: BaseException,
    server_url: str,
    tool_name: str,
    auth_env: str = "",
    recorded: "tuple[int, dict] | None" = None,
) -> str:
    """Say why a call to a connected remote tool failed, in words an assistant can relay.

    The error used to be str(exc). A call that fails on the network is wrapped by anyio in an
    exception group, so an assistant whose borrowed machine had gone offline received
    "unhandled errors in a TaskGroup (1 sub-exception)" and passed it on to the scientist.

    For a machine reached through the platform's relay, the relay's own JSON body says whether
    the call may already have run. That decides the advice: retrying a call that may have
    executed would run a GPU job twice, so "try again later" is only said when the platform
    reports that it did not.
    """
    from .utils import concise_exception_message, leaf_exception

    leaf = leaf_exception(exc)
    detail = concise_exception_message(exc)
    if isinstance(leaf, TimeoutError) or "deadline exceeded" in detail.lower():
        # anyio says "Cancelled via cancel scope 7f3a...; reason: deadline exceeded".
        return (
            f"'{tool_name}' did not answer in time. It may still be running on the machine "
            f"that serves it, so wait before calling it again rather than starting it twice."
        )
    response = getattr(leaf, "response", None)
    status = getattr(response, "status_code", None)
    body = {}
    if isinstance(status, int):
        try:
            parsed = response.json()
            if isinstance(parsed, dict):
                body = parsed
        except Exception:  # noqa: BLE001 - a streamed or non-JSON body; fall back to the status
            body = {}
    elif recorded:
        # The status was lost on the way here; see BaseMCPClient._recording_client_factory.
        status, body = recorded
    if status == 401 and auth_env and has_credential_context():
        if not get_credential(auth_env):
            return (
                f"'{tool_name}' was refused (HTTP {status}): it needs {auth_env}, which was "
                f"not supplied with this request. Pass it as a request credential; the key "
                f"of the server that runs ToolUniverse is not used for other people's calls."
            )
    if "/relay/" not in (server_url or "") or not isinstance(status, int):
        return detail

    if status == 403:
        # The key was accepted; this account is no longer let in (the relay's "access
        # denied"). A new key would get the same answer.
        return (
            f"'{tool_name}' was refused (HTTP 403): the platform accepted your key but this "
            f"account no longer has access to the machine. Usually its owner stopped sharing "
            f"it or removed you -- ask them for a new share code and run `tu connect <code>`."
        )
    if status == 401:
        key = f"the key in {auth_env}" if auth_env else "your API key"
        return (
            f"'{tool_name}' was refused (HTTP {status}): the platform rejected {key}. It may "
            f"have expired or been revoked -- create a new API "
            f"key in your account and save it in {global_env_file()}."
        )
    if status == 402:
        # The relay answers 402 for two different things the owner controls.
        if "expired" in str(body.get("detail", "")).lower():
            return (
                f"'{tool_name}' was refused: the period its owner set for sharing this machine "
                f"has ended. Ask the owner to extend it."
            )
        return (
            f"'{tool_name}' was refused: the tool run limit the machine's owner set for it is "
            f"used up. Ask the owner to raise it."
        )
    if status >= 500:
        if body.get("may_have_executed"):
            return (
                f"The machine that serves '{tool_name}' stopped answering (HTTP {status}), and "
                f"the call may already have started there. Do not run it again automatically: "
                f"check with the machine's owner whether it finished."
            )
        if body.get("may_have_executed") is False:
            return (
                f"The machine that serves '{tool_name}' is not reachable right now (HTTP "
                f"{status}), and the call did not run. It is safe to try again later; the "
                f"machine belongs to someone else, so it comes back when its owner "
                f"reconnects it."
            )
        # The body could not be read, so whether the call started is unknown. Claiming it is
        # safe to retry without the platform saying so is how a job runs twice.
        return (
            f"The machine that serves '{tool_name}' is not reachable right now (HTTP "
            f"{status}). Whether the call started is unknown, so check with the machine's "
            f"owner before running it again."
        )
    return detail


@register_tool("MCPProxyTool")
class MCPProxyTool(MCPClientTool):
    """
    A proxy tool that automatically forwards tool calls to an MCP server.
    This creates individual tools for each tool available on the MCP server.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.target_tool_name = tool_config.get("target_tool_name")
        if not self.target_tool_name:
            raise ValueError("MCPProxyTool requires 'target_tool_name' in tool_config")
        self.normalize_mcp_result = tool_config.get("normalize_mcp_result", False)
        self.require_structured_content = tool_config.get(
            "require_structured_content", False
        )
        self.output_schema = tool_config.get("return_schema")
        self.contract_sha256 = tool_config.get("mcp_contract_sha256")
        self.structured_error_field = tool_config.get("mcp_structured_error_field")

    @staticmethod
    def _error_text(result: Dict[str, Any]) -> str:
        for item in result.get("content", []):
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text")
                if isinstance(text, str) and text:
                    return text
        return "Remote MCP tool reported an error"

    def _normalize_result(self, result: Dict[str, Any]) -> Dict[str, Any]:
        if result.get("isError"):
            return {"status": "error", "error": self._error_text(result)}

        structured_content = result.get("structuredContent")
        if structured_content is None:
            if self.require_structured_content:
                return {
                    "status": "error",
                    "error": (
                        f"MCP tool '{self.target_tool_name}' did not return "
                        "required structuredContent"
                    ),
                }
            return result

        structured_error = None
        if self.structured_error_field and isinstance(structured_content, dict):
            structured_error = structured_content.get(self.structured_error_field)
        if structured_error is not None:
            if isinstance(structured_error, dict):
                error_message = structured_error.get("message")
                if not error_message:
                    error_message = json.dumps(structured_error, sort_keys=True)
            else:
                error_message = str(structured_error)
            return {
                "status": "error",
                "error": error_message,
                "error_details": structured_error,
            }

        if self.output_schema:
            try:
                import jsonschema

                jsonschema.validate(structured_content, self.output_schema)
            except jsonschema.ValidationError as exc:
                return {
                    "status": "error",
                    "error": (
                        f"MCP tool '{self.target_tool_name}' returned invalid "
                        f"structuredContent: {exc.message}"
                    ),
                }

        provenance = {"protocol": "mcp", "tool": self.target_tool_name}
        if self.contract_sha256:
            provenance["contract_sha256"] = self.contract_sha256
        return {
            "status": "success",
            "data": structured_content,
            "provenance": provenance,
        }

    def run(self, arguments):
        """Forward the call directly to the target tool on the MCP server"""

        async def _run_async():
            try:
                result = await self.call_tool(self.target_tool_name, arguments)
                if self.normalize_mcp_result:
                    return self._normalize_result(result)
                return _unwrap_mcp_tool_result(result)
            except Exception as e:
                return {
                    "status": "error",
                    "error": describe_remote_call_failure(
                        e,
                        self.server_url,
                        # The name the caller used (prefixed), not the remote server's own.
                        (self.tool_config or {}).get("name") or self.target_tool_name,
                        getattr(self, "auth_env", ""),
                        recorded=getattr(self, "_last_http_error", None),
                    ),
                }
            finally:
                # Always clean up session
                await self._close_session()

        return self._run_with_cleanup(_run_async)


@register_tool("MCPServerDiscovery")
class MCPServerDiscovery:
    """
    Helper class to discover and create tool configurations for MCP servers.
    """

    @staticmethod
    async def discover_server_tools(
        server_url: str, transport: str = "http"
    ) -> List[Dict[str, Any]]:
        """
        Discover all tools available on an MCP server and return tool configurations.
        """
        # Create a temporary client to discover tools
        temp_config = {
            "server_url": server_url,
            "transport": transport,
            "name": "temp_discovery",
            "description": "Temporary tool for discovery",
        }

        client = MCPClientTool(temp_config)

        try:
            # Get available tools
            tools = await client.list_tools()

            # Create tool configurations for each discovered tool
            tool_configs = []

            for tool in tools:
                tool_name = tool.get("name", "unknown_tool")
                tool_description = tool.get(
                    "description", f"Tool {tool_name} from MCP server"
                )

                # Create a configuration for this specific tool
                config = {
                    "name": f"mcp_{tool_name}",
                    "description": tool_description,
                    "type": "MCPProxyTool",
                    "server_url": server_url,
                    "transport": transport,
                    "target_tool_name": tool_name,
                    "parameter": {
                        "type": "object",
                        "properties": tool.get("inputSchema", {}).get("properties", {}),
                        "required": tool.get("inputSchema", {}).get("required", []),
                    },
                }
                output_schema = tool.get("outputSchema")
                if isinstance(output_schema, dict):
                    config["return_schema"] = output_schema

                tool_configs.append(config)

            return tool_configs

        except Exception as e:
            logger.error(f"Error discovering tools from MCP server {server_url}: {e}")
            return []
        finally:
            await client._close_session()

    @staticmethod
    def create_mcp_tools_config(
        server_configs: List[Dict[str, str]],
    ) -> List[Dict[str, Any]]:
        """
        Create tool configurations for multiple MCP servers.

        Args:
            server_configs: List of server configurations, each containing:
                - server_url: URL of the MCP server
                - transport: 'http' or 'websocket' (optional, defaults to 'http')
                - server_name: Name prefix for tools (optional)

        Returns:
            List of tool configurations that can be loaded into ToolUniverse
        """
        all_configs = []

        for server_config in server_configs:
            server_url = server_config["server_url"]
            transport = server_config.get("transport", "http")
            server_name = server_config.get("server_name", "mcp_server")

            # Create a generic MCP client tool for this server
            client_config = {
                "name": f"{server_name}_client",
                "description": f"MCP client for server at {server_url}",
                "type": "MCPClientTool",
                "server_url": server_url,
                "transport": transport,
                "parameter": {
                    "type": "object",
                    "properties": {
                        "operation": {
                            "type": "string",
                            "enum": [
                                "list_tools",
                                "call_tool",
                                "list_resources",
                                "read_resource",
                                "list_prompts",
                                "get_prompt",
                            ],
                            "description": "The MCP operation to perform",
                        },
                        "tool_name": {
                            "type": "string",
                            "description": "Name of the tool to call (required for call_tool operation)",
                        },
                        "tool_arguments": {
                            "type": "object",
                            "description": "Arguments to pass to the tool (for call_tool operation)",
                        },
                        "uri": {
                            "type": "string",
                            "description": "Resource URI (required for read_resource operation)",
                        },
                        "prompt_name": {
                            "type": "string",
                            "description": "Name of the prompt to get (required for get_prompt operation)",
                        },
                        "prompt_arguments": {
                            "type": "object",
                            "description": "Arguments to pass to the prompt (for get_prompt operation)",
                        },
                    },
                    "required": ["operation"],
                },
            }

            all_configs.append(client_config)

        return all_configs


@register_tool("MCPAutoLoaderTool")
class MCPAutoLoaderTool(BaseTool, BaseMCPClient):
    """
    An advanced MCP tool that automatically discovers and loads all tools from an MCP server.
    It can register discovered tools as individual ToolUniverse tools for seamless usage.
    """

    def __init__(self, tool_config):
        BaseTool.__init__(self, tool_config)
        BaseMCPClient.__init__(
            self,
            server_url=tool_config.get("server_url", "http://localhost:8000"),
            transport=tool_config.get("transport", "http"),
            timeout=tool_config.get("timeout", 5),
            headers=tool_config.get("headers"),
            auth_env=tool_config.get("auth_env", ""),
            http_headers_from_env=tool_config.get("http_headers_from_env"),
        )

        # The loader's own config name keys its reviewed contracts in the
        # lockfile, so drift can be compared against what was reviewed.
        self.loader_name = tool_config.get("name", "")
        self.auto_register = tool_config.get("auto_register", True)
        self.tool_prefix = tool_config.get("tool_prefix", "mcp_")
        self.selected_tools = tool_config.get(
            "selected_tools", None
        )  # None means load all
        contracts = tool_config.get("tool_contracts", [])
        if not isinstance(contracts, list):
            raise ValueError("tool_contracts must be a list")
        self.tool_contracts = {
            contract.get("name"): contract
            for contract in contracts
            if isinstance(contract, dict) and contract.get("name")
        }
        self.strict_tool_contracts = tool_config.get("strict_tool_contracts", False)
        self.normalize_mcp_result = tool_config.get("normalize_mcp_result", False)
        self.require_structured_content = tool_config.get(
            "require_structured_content", False
        )
        self.structured_error_field = tool_config.get("mcp_structured_error_field")
        if self.strict_tool_contracts and not self.tool_contracts:
            raise ValueError("strict_tool_contracts requires reviewed tool_contracts")

        # Debug logging
        logger.debug(
            f"MCPAutoLoaderTool '{tool_config.get('name', 'Unknown')}' initialized with:"
        )
        logger.debug(f"  - server_url: {self.server_url}")
        logger.debug(f"  - transport: {self.transport}")
        logger.debug(f"  - auto_register: {self.auto_register}")
        logger.debug(f"  - tool_prefix: {self.tool_prefix}")
        logger.debug(f"  - selected_tools: {self.selected_tools}")
        logger.debug(f"  - timeout: {self.timeout}")

        self._discovered_tools = {}
        self._registered_tools = {}

    @staticmethod
    def _contract_sha256(tool_info: Dict[str, Any]) -> str:
        reviewed_contract = {
            "name": tool_info.get("name"),
            "inputSchema": tool_info.get("inputSchema"),
            "outputSchema": tool_info.get("outputSchema"),
        }
        encoded = json.dumps(
            reviewed_contract,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _verify_and_pin_contracts(
        self, remote_tools: Dict[str, Dict[str, Any]]
    ) -> Dict[str, Dict[str, Any]]:
        expected_names = self.selected_tools or list(self.tool_contracts)

        # A reviewed tool that is absent entirely still fails the whole
        # category. Every reviewed tool being present is a check on the
        # server's identity rather than on any one tool's schema: an endpoint
        # serving only a subset may be stale, rolled back, or the wrong host,
        # and these schemas are public enough that a subset can match
        # byte-for-byte. Drift in one tool is a far weaker signal, so only
        # drift is survivable below.
        missing_remote = [name for name in expected_names if name not in remote_tools]
        if missing_remote:
            raise ValueError(
                "Reviewed MCP tools missing from server: "
                + ", ".join(sorted(missing_remote))
            )

        # Verify each reviewed tool's contract independently. A single tool
        # whose upstream schema has drifted is excluded on its own rather than
        # aborting the whole category, so unaffected siblings stay usable --
        # third-party MCP servers change one tool at a time, and taking every
        # other reviewed tool offline with it is a much larger outage than the
        # drift warrants. A drifted tool is never pinned, so it produces no
        # proxy config and is not registered by this load.
        recorded_contracts = load_reviewed_contracts(self.loader_name)
        pinned_tools = {}
        rejected = {}
        tolerated = {}
        for name in expected_names:
            reviewed = self.tool_contracts.get(name)
            if reviewed is None:
                # A selected name with no reviewed contract is a local config
                # error (typically a typo), not upstream drift -- fail loudly
                # instead of quietly shrinking the category.
                raise ValueError(f"No reviewed MCP contract for tool: {name}")
            reviewed_hash = reviewed.get("contract_sha256")
            if not reviewed_hash:
                reviewed_hash = self._contract_sha256(reviewed)
            remote_hash = self._contract_sha256(remote_tools[name])
            if reviewed_hash != remote_hash:
                # The hash only says the contract moved. Ask the narrower,
                # decidable question: would the contract we reviewed still work
                # against this server? If so the tool keeps running on the
                # REVIEWED contract, so nothing the server changed reaches the
                # agent. Without a recorded schema there is nothing to compare
                # and the tool is refused, as before.
                recorded = recorded_contracts.get(name)
                # The lockfile is a record of what was reviewed, never an
                # authority of its own: trust it only while it still hashes to
                # the contract_sha256 pinned in the config. Refreshing the
                # lockfile alone -- which sync_mcp_contracts.py --update does,
                # re-recording straight from the server -- would otherwise
                # re-point the trust anchor at whatever is being served now,
                # and the comparison would be live against live.
                if recorded is not None and (
                    self._contract_sha256(recorded) != reviewed_hash
                ):
                    rejected[name] = (
                        "contract changed, and the recorded schema does not "
                        "match the pinned contract_sha256"
                    )
                    continue
                compatible, drift_reasons = classify_contract_drift(
                    recorded, remote_tools[name]
                )
                if not compatible:
                    rejected[name] = "; ".join(drift_reasons) or "contract changed"
                    continue
                tolerated[name] = True
                pinned_tool = pinned_tool_from_reviewed(recorded, remote_tools[name])
            else:
                pinned_tool = copy.deepcopy(remote_tools[name])
            for local_field in ("description", "title", "annotations"):
                if local_field in reviewed:
                    pinned_tool[local_field] = copy.deepcopy(reviewed[local_field])
            pinned_tools[name] = pinned_tool

        if tolerated:
            logger.info(
                "Upstream changed these MCP tools compatibly, so they keep "
                f"running on the reviewed schema: {', '.join(sorted(tolerated))}. "
                "The daily contract-drift check will raise the diff for review."
            )

        if rejected:
            summary = ", ".join(
                f"{name} ({reason})" for name, reason in sorted(rejected.items())
            )
            if not pinned_tools:
                raise ValueError(
                    f"No reviewed MCP tools passed contract verification: {summary}"
                )
            logger.warning(
                "Skipping reviewed MCP tools that failed contract verification: "
                f"{summary}. Re-review the upstream schema and update "
                "contract_sha256 to restore them."
            )
        return pinned_tools

    async def discover_tools(self) -> Dict[str, Any]:
        """Discover all available tools from the MCP server"""
        try:
            tools_response = await self._make_mcp_request("tools/list")
            tools = tools_response.get("tools", [])

            remote_tools = {}
            for tool in tools:
                tool_name = tool.get("name")
                if tool_name:
                    remote_tools[tool_name] = tool

            if self.strict_tool_contracts:
                self._discovered_tools = self._verify_and_pin_contracts(remote_tools)
            else:
                self._discovered_tools = remote_tools

            return self._discovered_tools
        except Exception as e:
            recorded = getattr(self, "_last_http_error", None)
            if recorded:
                status, body = recorded
                said = str(body.get("detail") or "").strip()
                # from None: this sentence is the explanation, and the exception group under
                # it would otherwise be what gets reported.
                raise RuntimeError(
                    f"Failed to discover tools: the server answered HTTP {status}"
                    + (f": {said}" if said else "")
                ) from None
            raise Exception(f"Failed to discover tools: {str(e)}") from e

    def _allowed_tool_names(self) -> Optional[List[str]]:
        """The tools this loader was reviewed to expose, or None for all of them.

        The same expression the contract check uses, so one list decides both
        what the loader offers and what it will call.
        """
        if self.selected_tools:
            return list(self.selected_tools)
        if self.tool_contracts:
            return list(self.tool_contracts)
        return None

    async def call_tool(
        self, tool_name: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Directly call an MCP tool by name, within the reviewed list.

        selected_tools used to filter generate_proxy_tool_configs() alone, so it
        decided which tools an agent could SEE and not which it could reach: a
        call_tool operation naming a tool left off the list was forwarded to the
        server unchanged. A server's write operations are kept off these lists on
        purpose, so the name is checked here, where every route to the wire
        passes.
        """
        allowed = self._allowed_tool_names()
        if allowed is not None and tool_name not in allowed:
            raise ValueError(
                f"'{tool_name}' is not one of the tools reviewed for "
                f"{self.loader_name or 'this loader'}. It offers: "
                f"{', '.join(sorted(allowed))}."
            )
        try:
            params = {"name": tool_name, "arguments": arguments}

            result = await self._make_mcp_request("tools/call", params)
            return result
        except Exception as e:
            raise Exception(f"Failed to call tool {tool_name}: {str(e)}")

    def generate_proxy_tool_configs(self) -> List[Dict[str, Any]]:
        """Generate proxy tool configurations for discovered tools"""
        configs = []

        for tool_name, tool_info in self._discovered_tools.items():
            # Skip if selected_tools is specified and this tool is not in it
            if self.selected_tools and tool_name not in self.selected_tools:
                continue

            proxy_name = f"{self.tool_prefix}{tool_name}"

            config = {
                "name": proxy_name,
                "description": tool_info.get(
                    "description", f"Auto-loaded MCP tool: {tool_name}"
                ),
                "type": "MCPProxyTool",
                "server_url": self.server_url,
                "transport": self.transport,
                "timeout": self.timeout,
                "target_tool_name": tool_name,
                "parameter": tool_info.get(
                    "inputSchema", {"type": "object", "properties": {}, "required": []}
                ),
            }
            output_schema = tool_info.get("outputSchema")
            if isinstance(output_schema, dict):
                config["return_schema"] = output_schema
            if self.http_headers_from_env:
                config["http_headers_from_env"] = copy.deepcopy(
                    self.http_headers_from_env
                )
            if self.normalize_mcp_result:
                config["normalize_mcp_result"] = True
            if self.require_structured_content:
                config["require_structured_content"] = True
            if self.structured_error_field:
                config["mcp_structured_error_field"] = self.structured_error_field
            if self.strict_tool_contracts:
                config["mcp_contract_sha256"] = self._contract_sha256(tool_info)
            if isinstance(tool_info.get("annotations"), dict):
                config["annotations"] = copy.deepcopy(tool_info["annotations"])

            if self.header_templates:
                config["headers"] = dict(self.header_templates)
            if self.auth_env:
                config["auth_env"] = self.auth_env

            configs.append(config)

        return configs

    def register_tools_in_engine(self, engine):
        """Register discovered tools using ToolUniverse public API"""
        try:
            configs = self.generate_proxy_tool_configs()

            for config in configs:
                config["type"]
                tool_name = config["name"]

                # Use public API to register tool
                engine.register_custom_tool(
                    tool_class=MCPProxyTool,
                    tool_name=tool_name,
                    tool_config=config,
                    instantiate=True,  # Immediately instantiate and cache
                )

                # Keep reference for tracking
                # Use the actual key that register_custom_tool uses
                actual_key = config.get("name", tool_name)
                proxy = engine.callable_functions[actual_key]
                self._registered_tools[tool_name] = proxy
                # Not in the config: that is shown to users and may be saved.
                target = config["target_tool_name"]
                if target in self._server_output_schemas:
                    proxy._server_output_schemas = {
                        target: self._server_output_schemas[target]
                    }

            return len(configs)
        except Exception as e:
            raise Exception(f"Failed to register tools: {str(e)}")

    async def auto_load_and_register(self, engine) -> Dict[str, Any]:
        """Automatically discover, load and register all MCP tools"""
        try:
            # Discover tools
            discovered = await self.discover_tools()

            logger.info(
                f"🔍 MCPAutoLoaderTool discovered {len(discovered)} tools from MCP server:"
            )
            for tool_name, tool_info in discovered.items():
                logger.info(
                    f"  📋 {tool_name}: {tool_info.get('description', 'No description')}"
                )

            # Register tools if auto_register is enabled
            if self.auto_register:
                registered_count = self.register_tools_in_engine(engine)

                logger.info(
                    f"✅ MCPAutoLoaderTool registered {registered_count} tools with prefix '{self.tool_prefix}':"
                )
                for registered_name in self._registered_tools.keys():
                    logger.info(f"  🔧 {registered_name}")

                return {
                    "discovered_count": len(discovered),
                    "registered_count": registered_count,
                    "tools": list(discovered.keys()),
                    "registered_tools": list(self._registered_tools.keys()),
                }
            else:
                logger.info(
                    "ℹ️  MCPAutoLoaderTool auto_register is disabled. Tools not registered automatically."
                )
                return {
                    "discovered_count": len(discovered),
                    "tools": list(discovered.keys()),
                    "configs": self.generate_proxy_tool_configs(),
                }
        except Exception as e:
            # The engine emits one concise, actionable availability message.
            # Keep the full exception chain at debug level for diagnostics instead
            # of printing a second, vague failure to ordinary SDK users.
            logger.debug("MCPAutoLoaderTool auto-load failed", exc_info=True)
            raise Exception(f"Auto-load failed: {str(e)}")

    def run(self, arguments):
        """Main run method for the auto-loader tool"""
        operation = arguments.get("operation")

        async def _run_async():
            try:
                if operation == "discover":
                    # Discover available tools
                    discovered = await self.discover_tools()
                    return {
                        "discovered_count": len(discovered),
                        "tools": list(discovered.keys()),
                        "tool_details": discovered,
                    }

                elif operation == "generate_configs":
                    # Generate proxy tool configurations
                    if not self._discovered_tools:
                        # Need to discover first
                        await self.discover_tools()

                    configs = self.generate_proxy_tool_configs()
                    return {"configs": configs, "count": len(configs)}

                elif operation == "call_tool":
                    # Directly call an MCP tool. Both refusals are returned the
                    # way MCPClientTool returns them, because a caller reads a
                    # tool's answer and does not catch its exceptions.
                    tool_name = arguments.get("tool_name")
                    tool_arguments = arguments.get("tool_arguments", {})

                    if not tool_name:
                        return {
                            "status": "error",
                            "error": "tool_name is required for call_tool operation",
                        }

                    allowed = self._allowed_tool_names()
                    if allowed is not None and tool_name not in allowed:
                        return {
                            "status": "error",
                            "error": (
                                f"'{tool_name}' is not one of the tools reviewed "
                                f"for {self.loader_name or 'this loader'}. It "
                                f"offers: {', '.join(sorted(allowed))}."
                            ),
                        }

                    result = await self.call_tool(tool_name, tool_arguments)
                    return result

                else:
                    raise ValueError(f"Unsupported operation: {operation}")
            finally:
                # Always clean up session
                await self._close_session()

        return self._run_with_cleanup(_run_async)

    def __del__(self):
        """Cleanup when object is destroyed"""
        if (
            hasattr(self, "session")
            and self.session
            and hasattr(self.session, "_connector")
        ):
            # Suppress ResourceWarnings during cleanup
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", ResourceWarning)
                try:
                    # Try to get the current loop
                    try:
                        loop = asyncio.get_running_loop()
                        # Schedule cleanup in the current loop
                        loop.create_task(self._close_session())
                    except RuntimeError:
                        # No running loop, create a new one for cleanup
                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        try:
                            loop.run_until_complete(self._close_session())
                        finally:
                            loop.close()
                except Exception:
                    # If all else fails, just set session to None
                    self.session = None
