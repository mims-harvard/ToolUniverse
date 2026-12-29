"""
Scientific Model Context Protocol (SMCP) - Enhanced MCP Server with ToolUniverse Integration

SMCP is a sophisticated MCP (Model Context Protocol) server that bridges the gap between
AI agents and scientific tools. It seamlessly integrates ToolUniverse's extensive
collection of 350+ scientific tools with the MCP protocol, enabling AI systems to
access scientific databases, perform complex analyses, and execute scientific workflows.

The SMCP module provides a complete solution for exposing scientific computational
resources through the standardized MCP protocol, making it easy for AI agents to
discover, understand, and execute scientific tools in a unified manner.

Usage Patterns
--------------

Quick Start:

.. code-block:: python

    # High-performance server with custom configuration
    server = SMCP(
        name="Production Scientific API",
        tool_categories=["uniprot", "ChEMBL", "opentarget", "hpa"],
        max_workers=20,
        search_enabled=True
    )
    server.run_simple(
        transport="http",
        host="127.0.0.1",
        port=7000
    )

Client Integration:
.. code-block:: python

    # Using MCP client to discover and use tools
    import json

    # Discover protein analysis tools
    response = await client.call_tool("find_tools", {
        "query": "protein structure analysis",
        "limit": 5
    })

    # Use discovered tool
    result = await client.call_tool("UniProt_get_entry_by_accession", {
        "arguments": json.dumps({"accession": "P05067"})
    })

Architecture
------------

┌─────────────────┐    ┌──────────────────┐    ┌─────────────────┐
│   MCP Client    │◄──►│      SMCP        │◄──►│  ToolUniverse   │
│  (AI Agent)     │    │     Server       │    │   (350+ Tools)  │
└─────────────────┘    └──────────────────┘    └─────────────────┘
                              │
                              ▼
                       ┌──────────────────┐
                       │  Scientific      │
                       │  Databases &     │
                       │  Services        │
                       └──────────────────┘

The SMCP server acts as an intelligent middleware layer that:

1. Receives MCP requests from AI agents/clients
2. Translates requests to ToolUniverse tool calls
3. Executes tools against scientific databases/services
4. Returns formatted results via MCP protocol
5. Provides intelligent tool discovery and recommendation

Integration Points
------------------

MCP Protocol Layer:

    - Standard MCP methods (tools/list, tools/call, etc.)
    - Custom scientific methods (tools/find, tools/search)
    - Transport-agnostic communication (stdio, HTTP, SSE)
    - Proper error codes and JSON-RPC 2.0 compliance

ToolUniverse Integration:

    - Dynamic tool loading and configuration
    - Schema transformation and validation
    - Execution wrapper with error handling
    - Category-based tool organization

AI Agent Interface:

    - Natural language tool discovery
    - Contextual tool recommendations
    - Structured parameter schemas
    - Comprehensive tool documentation
"""

import asyncio
import copy
import functools
import json
import os
import re
import sys
from json.encoder import encode_basestring
from typing import Any, Dict, List, Optional, Union, Callable, Literal

from fastmcp import FastMCP

FASTMCP_AVAILABLE = True

# FastMCP's banner checks PyPI and says "Update available: 4.x -- Run: pip install --upgrade
# fastmcp". ToolUniverse requires fastmcp<4, so following that advice breaks the install it was
# printed by -- shown to everyone who ran `tu serve my_tool.py --share`. Someone who wants the
# check can still ask for it with FASTMCP_CHECK_FOR_UPDATES.
if not os.environ.get("FASTMCP_CHECK_FOR_UPDATES"):
    import fastmcp as _fastmcp

    _fastmcp.settings.check_for_updates = "off"


def _json_default(value: Any) -> Any:
    """Turn the values scientific code returns into JSON, not their str().

    json.dumps(default=_json_default) turned a numpy array into the text "[0. 3. 6. 9.]" -- measured with
    a @remote_tool returning an embedding -- so the caller received a string where it expected
    numbers. numpy arrays and scalars, and pandas frames and series, all have exact JSON forms.
    Anything else keeps the old fallback.
    """
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict) and hasattr(value, "columns"):
        return to_dict(orient="records")
    tolist = getattr(value, "tolist", None)
    if callable(tolist):
        return tolist()
    if isinstance(value, (set, frozenset)):
        return sorted(value, key=str)
    return str(value)


_SURROGATE = re.compile("[\ud800-\udfff]")


def _sendable(text: str) -> str:
    """``text`` with each half of a surrogate pair written as its JSON escape.

    Web services sometimes cut a text in the middle of an emoji, and json.loads accepts the
    half that is left. It has no UTF-8 form, so a reply holding one stopped the stdio server,
    and with it the user's whole session. In JSON text the escape means the same value.
    """
    if text.isascii():
        return text
    return _SURROGATE.sub(lambda half: f"\\u{ord(half[0]):04x}", text)


def _dump(value: Any) -> str:
    """Write a value as the JSON text of a reply.

    A model pays for every token of a reply. Without a space after each comma and colon the
    same JSON takes about 13 to 15% fewer, depending on the tokenizer (208 recorded tool
    replies), and non-ASCII text is written as itself because an escape such as ``\\u00e9``
    costs several.
    """
    return _sendable(
        json.dumps(
            value, ensure_ascii=False, separators=(",", ":"), default=_json_default
        )
    )


# A JSON string, or a run of anything else that is not white space.
_JSON_PIECE = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)*"|[^\s"]+')


def _compact_json_text(text: str) -> str:
    """Drop the layout of a reply that is JSON text already; ``text`` must be valid JSON.

    Works on the text instead of parsing and writing it again, so numbers keep the digits
    they were given (``0.10``, or more digits than a float holds) and repeated keys stay.
    """
    text = text.strip()
    if text[:1] not in ("{", "["):
        return text
    pieces = _JSON_PIECE.findall(text)
    if "\\u" in text:
        pieces = [_unescape_piece(p) if "\\u" in p else p for p in pieces]
    return "".join(pieces)


def _unescape_piece(piece: str) -> str:
    """``piece``, a JSON string, with its non-ASCII characters written as themselves."""
    return _sendable(json.dumps(json.loads(piece), ensure_ascii=False))


from .execute_function import ToolUniverse
from .tool_record import is_filled, peek
from .agentic_tool import render_agentic_instruction
from .credentials import ContextThreadPoolExecutor
from .logging_config import (
    get_logger,
)
from .result_pictures import take_pictures, with_pictures


def _save_full_response(serialized: str) -> str:
    """Save full response to a temp file and return the file path."""
    import tempfile

    fd, path = tempfile.mkstemp(suffix=".json", prefix="tooluniverse_result_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(_sendable(serialized))
    except Exception:
        os.close(fd)
        raise
    return path


# The ceiling a tool response is held to before it reaches an LLM's context.
# It was written as a bare `100_000` at both call sites; one number governing
# one contract belongs in one place.
MAX_RESPONSE_CHARS = 100_000


def _fit_preview(envelope: Dict[str, Any], serialized: str, max_chars: int) -> str:
    """``envelope`` carrying as much of ``serialized`` in ``_preview`` as fits.

    The budget is measured rather than estimated: ``json.dumps`` escapes the
    preview, so how many characters of ``serialized`` fit is not a subtraction.
    When even the empty envelope is over ``max_chars`` it is returned anyway --
    the metadata is the floor, and naming the overflow beats returning nothing.
    """
    best = _dump({**envelope, "_preview": ""})
    if len(best) > max_chars:
        return best
    lo, hi = 0, min(len(serialized), max_chars)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        trial = _dump({**envelope, "_preview": serialized[:mid]})
        if len(trial) <= max_chars:
            lo, best = mid, trial
        else:
            hi = mid - 1
    return best


# A list of at most this many plain values, no longer than this in all, is one value to a
# reader (a coordinate, a table row, an interval), so half of it would be a wrong value.
_ONE_VALUE_ITEMS = 16
_ONE_VALUE_CHARS = 400
# How many cut lists a shortened answer names, longest first.
_NAMED_CUTS = 20


class _TooLong(Exception):
    pass


def _plain(value: Any) -> Any:
    """``value`` as something JSON has: arrays, tables and sets become lists."""
    if value is None or isinstance(value, (str, int, float, dict, list, tuple)):
        return value
    return _plain(_json_default(value))


def _is_one_value(items: Any) -> bool:
    return (
        len(items) <= _ONE_VALUE_ITEMS
        and all(v is None or isinstance(v, (str, int, float)) for v in items)
        and len(_dump(items)) <= _ONE_VALUE_CHARS
    )


class _RowCounter:
    """The length of an answer when every list keeps its first ``n`` rows, for n = 1, 2, ...

    It adds up the length of what each further row brings instead of writing the answer
    again, and stops at the first ``n`` that is over ``room``. So it looks at about as much
    as will be shown, however long the answer is.
    """

    def __init__(self, value: Any, room: int, spare_short: bool):
        self.room = room
        self.spare_short = spare_short
        self.length = 0
        self.lengths = [0]  # lengths[n]: characters with n rows per list
        self.lists = []  # (n at which the list comes into view, its path, its full length)
        self._open = []
        self._n = 1
        try:
            self._add(value, "")
            self.lengths.append(self.length)
            while self._open:
                self._n += 1
                still_open, self._open = self._open, []
                for path, items in still_open:
                    self._add_row(items, self._n - 1, path)
                    if len(items) > self._n:
                        self._open.append((path, items))
                self.lengths.append(self.length)
        except _TooLong:
            pass

    def _count(self, chars: int) -> None:
        self.length += chars
        if self.length > self.room:
            raise _TooLong

    def _add_row(self, items: Any, index: int, path: str) -> None:
        self._count(1 if index else 0)
        self._add(items[index], path + "[]")

    def _add(self, value: Any, path: str) -> None:
        value = _plain(value)
        if isinstance(value, dict):
            self._count(2 + max(0, len(value) - 1))
            for key, child in value.items():
                if isinstance(key, str):
                    self._count(len(_sendable(encode_basestring(key))) + 1)
                else:
                    self._count(len(_dump({key: 0})) - 3)
                self._add(child, f"{path}.{key}" if path else str(key))
        elif isinstance(value, (list, tuple)):
            if self.spare_short and _is_one_value(value):
                self._count(len(_dump(value)))
                return
            self._count(2)
            self.lists.append((self._n, path, len(value)))
            for index in range(min(self._n, len(value))):
                self._add_row(value, index, path)
            if len(value) > self._n:
                self._open.append((path, value))
        elif isinstance(value, str):
            self._count(len(value))
            self._count(len(_sendable(encode_basestring(value))) - len(value))
        else:
            self._count(len(_dump(value)))

    def cut_lists(self, n: int) -> Dict[str, int]:
        """Path -> full length of the lists that lose rows at ``n``.

        ``[]`` in a path stands for every row, so many lists can share a path; the longest
        counts.
        """
        cut = {}
        for since, path, length in self.lists:
            if since <= n < length:
                cut[path] = max(length, cut.get(path, 0))
        return cut


def _keep_rows(value: Any, n: int, spare_short: bool) -> Any:
    """A copy of ``value`` with only the first ``n`` rows of every list in it."""
    value = _plain(value)
    if isinstance(value, dict):
        return {k: _keep_rows(v, n, spare_short) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        if spare_short and _is_one_value(value):
            return value
        return [_keep_rows(v, n, spare_short) for v in value[:n]]
    return value


def _cut_fields(
    result: Any, n: int, cut: Dict[str, int], full_chars: int
) -> Dict[str, Any]:
    """What a reply says about the rows that were left out of it."""
    named = sorted((p for p in cut if len(p) < 200), key=cut.get, reverse=True)
    named = named[:_NAMED_CUTS]
    fields = {"_truncated": True}
    note = (
        f"Response truncated: {full_chars:,} chars is too long, so every list longer than "
        f"{n} shows only its first {n}. `_full_lengths` gives how many there were"
        " ([] = each row; the longest list counts). Counts given by the tool itself"
        " are for its full answer."
    )
    if isinstance(result, dict):
        for key, value in result.items():
            if key in named and isinstance(value, (list, tuple)):
                fields[f"_{key}_showing"] = n
                fields[f"_{key}_total"] = len(value)
    else:
        total = len(result)
        fields["_showing"] = min(n, total)
        fields["_total"] = total
        note = f"Showing {min(n, total)} of {total} items. {note}"
        named = [p for p in named if p]
    if not (isinstance(result, dict) and "_note" in result):
        fields["_note"] = note
    fields["_rows_per_list"] = n
    fields["_full_lengths"] = {path or "[]": cut[path] for path in named}
    unnamed = len(cut.keys() - {""}) - len(named)
    if unnamed:  # past the first 20, or with a path too long to print
        fields["_more_cut_lists"] = unnamed
    return fields


def _cut_lists_to_fit(
    result: Any, full_chars: int, max_chars: int, extra: Dict[str, Any]
) -> Optional[str]:
    """``result`` with every list, at any depth, cut to the same number of rows.

    One number for all lists keeps lists that belong together (names beside values) in step,
    and leaves lists that are no longer than that alone. It is the largest number that fits.
    Returns None when even one row per list is too long.
    """
    is_dict = isinstance(result, dict)
    for spare_short in (True, False):
        counter = _RowCounter(result, max_chars, spare_short)
        n = len(counter.lengths) - 1
        while n:
            fields = {
                **_cut_fields(result, n, counter.cut_lists(n), full_chars),
                **extra,
            }
            # The braces of `fields` make up for its comma; a list goes under "data".
            room = max_chars - len(_dump(fields)) - (0 if is_dict else len('"data":'))
            if counter.lengths[n] <= room:
                rows = _keep_rows(result, n, spare_short)
                out = _dump({**(rows if is_dict else {"data": rows}), **fields})
                return out if len(out) <= max_chars else None
            while n and counter.lengths[n] > room:
                n -= 1
    return None


def _truncate_response(
    result: Any,
    serialized: str,
    max_chars: int,
    *,
    persist_full_result: bool = True,
) -> str:
    """Truncate oversized tool responses to fit LLM context windows.

    When ``persist_full_result`` is enabled, saves the full response to a temp
    file and includes that path. Remote providers disable persistence because
    a server-local path is unusable to callers and can retain sensitive data.
    Lists lose rows first; only when that does not help is the answer sent as cut-off text.
    """
    full_path = None
    if persist_full_result:
        try:
            full_path = _save_full_response(serialized)
        except Exception:
            full_path = None

    truncation_meta = (
        {
            "_full_result_file": full_path,
            "_full_result_note": f"Full response ({len(serialized):,} chars) saved to: {full_path}",
        }
        if full_path
        else {}
    )

    try:
        rows = _plain(result)
        if not isinstance(rows, (dict, list)):
            # JSON text, or a value the caller put under a key of its own.
            rows = json.loads(serialized)
        shortened = _cut_lists_to_fit(rows, len(serialized), max_chars, truncation_meta)
    except (ValueError, RecursionError):
        shortened = None
    if shortened is not None:
        return shortened

    # Fallback: a JSON envelope carrying the head of the response as text.
    #
    # This was `serialized[:max_chars] + suffix`, which cut a JSON document at
    # an arbitrary character and appended to it, so the answer was neither
    # valid JSON nor under the cap. Measured on four shapes -- a bare huge
    # string, a dict whose bulk is one string, a single-item list, and a dict
    # with a big list beside a huge sibling string -- every one came back
    # 100,039 chars and unparseable. A caller holding the tool to its declared
    # JSON return therefore got NOTHING from a response that had been
    # truncated precisely so that it could get something.
    envelope = {
        "_truncated": True,
        "_total_chars": len(serialized),
        "_note": (
            f"Response truncated: {len(serialized):,} chars exceeded the "
            f"{max_chars:,} character limit, and cutting its lists would not "
            f"make it fit. `_preview` holds the head of the JSON response as text."
        ),
        **truncation_meta,
    }
    return _fit_preview(envelope, serialized, max_chars)


def _readable_tool_title(name: str) -> str:
    """Human-readable title for a tool that declares none.

    The directory requires ``title`` on every tool. Registered names read
    ``Vendor_verb_what``, so replacing the separators is enough to give a
    reviewer and a user something legible without inventing wording that could
    drift from the description.
    """
    return name.replace("_", " ").strip() or name


# Tool calls mostly wait for web services, so a thread is cheap and too few of them make an instant
# lookup wait behind slow calls. The HTTP API (http_api_server.py) uses the same number.
DEFAULT_MAX_WORKERS = 20


class SMCP(FastMCP):
    """
    Scientific Model Context Protocol (SMCP) Server

    SMCP is an enhanced MCP (Model Context Protocol) server that seamlessly integrates
    ToolUniverse's extensive collection of scientific and scientific tools with the
    FastMCP framework. It provides a unified, AI-accessible interface for scientific
    computing, data analysis, and research workflows.

    The SMCP server extends standard MCP capabilities with scientific domain expertise,
    intelligent tool discovery, and optimized configurations for research applications.
    It automatically handles the complex task of exposing hundreds of specialized tools
    through a consistent, well-documented interface.

    Key Features:
    ============
    🔬 **Scientific Tool Integration**: Native access to 350+ specialized tools covering
       scientific databases, literature search, clinical data, genomics, proteomics,
       chemical informatics, and AI-powered analysis capabilities.

    🧠 **AI-Powered Tool Discovery**: Multi-tiered intelligent search system using:

       - ToolFinderLLM: Cost-optimized LLM-based semantic understanding with pre-filtering
       - Tool_RAG: Embedding-based similarity search
       - Keyword Search: Simple text matching as reliable fallback

    📡 **Full MCP Protocol Support**: Complete implementation of MCP specification with:

       - Standard methods (tools/list, tools/call, resources/*, prompts/*)
       - Custom scientific methods (tools/find, tools/search)
       - Multi-transport support (stdio, HTTP, SSE)
       - JSON-RPC 2.0 compliance with proper error handling

    ⚡ **High-Performance Architecture**: Production-ready features including:

       - Configurable thread pools for concurrent tool execution
       - Intelligent tool loading and caching
       - Resource management and graceful degradation
       - Comprehensive error handling and recovery

    🔧 **Developer-Friendly**: Simplified configuration and deployment with:

       - Sensible defaults for scientific computing
       - Flexible customization options
       - Comprehensive documentation and examples
       - Built-in diagnostic and monitoring tools

    Custom MCP Methods:
    ==================
    tools/find:
        AI-powered tool discovery using natural language queries. Supports semantic
        search, category filtering, and flexible response formats.

    tools/search:
        Alternative endpoint for tool discovery with identical functionality to
        tools/find, provided for compatibility and convenience.

    Parameters:
    ===========
    name : str, optional
        Human-readable server name used in logs and identification.
        Default: "SMCP Server"
        Examples: "Scientific Research API", "Drug Discovery Server"

    tooluniverse_config : ToolUniverse or dict, optional
        Either a pre-configured ToolUniverse instance or configuration dict.
        If None, creates a new ToolUniverse with default settings.
        Allows reuse of existing tool configurations and customizations.

    tool_categories : list of str, optional
        Specific ToolUniverse categories to load. If None and auto_expose_tools=True,
        loads all available tools. Common combinations:

        - Scientific: ["ChEMBL", "uniprot", "opentarget", "pubchem", "hpa"]
        - Literature: ["EuropePMC", "semantic_scholar", "pubtator", "agents"]
        - Clinical: ["fda_drug_label", "clinical_trials", "adverse_events"]

    exclude_tools : list of str, optional
        Specific tool names to exclude from loading. These tools will not be
        exposed via the MCP interface even if they are in the loaded categories.
        Useful for removing specific problematic or unwanted tools.

    exclude_categories : list of str, optional
        Tool categories to exclude from loading. These entire categories will
        be skipped during tool loading. Can be combined with tool_categories
        to first select categories and then exclude specific ones.

    include_tools : list of str, optional
        Specific tool names to include. If provided, only these tools will be
        loaded regardless of categories. Overrides category-based selection.

    tools_file : str, optional
        Path to a text file containing tool names to include (one per line).
        Alternative to include_tools parameter. Comments (lines starting with #)
        and empty lines are ignored.

    tool_config_files : dict of str, optional
        Additional tool configuration files to load. Format:
        {"category_name": "/path/to/config.json"}. These files will be loaded
        in addition to the default tool files.

    include_tool_types : list of str, optional
        Specific tool types to include. If provided, only tools of these types
        will be loaded. Available types include: 'OpenTarget', 'ToolFinderEmbedding',
        'ToolFinderKeyword', 'ToolFinderLLM', etc.

    exclude_tool_types : list of str, optional
        Tool types to exclude from loading. These tool types will be skipped
        during tool loading. Useful for excluding entire categories of tools
        (e.g., all ToolFinder types or all OpenTarget tools).

    profile : str or list of str, optional
        Profile configuration URI(s) to load. Can be a single URI string or a list
        of URIs for loading multiple Profile configurations. Supported formats:

        - Local file: "./config.yaml" or "/path/to/config.yaml"
        - HuggingFace: "hf:username/repo" or "hf:username/repo/file.yaml"
        - HTTP URL: "https://example.com/config.yaml"

        When provided, Profile configurations are loaded after tool initialization,
        applying LLM settings, hooks, and tool selections from the configuration files.
        Multiple profiles can be loaded sequentially, with later configurations
        potentially overriding earlier ones.

        Example: profile="./my-workspace.yaml"
        Example: profile=["hf:community/bio-tools", "./custom-tools.yaml"]

    auto_expose_tools : bool, default True
        Whether to automatically expose ToolUniverse tools as MCP tools.
        When True, all loaded tools become available via the MCP interface
        with automatic schema conversion and execution wrapping.

    expose_agentic_prompts : bool, default False
        Whether to expose loaded AgenticTool prompt templates as MCP prompts for
        execution by the connected host model. This path only renders instructions;
        it does not initialize or call a ToolUniverse backend LLM client. The legacy
        AgenticTool execution path remains available when credentials are configured.

    search_enabled : bool, default True
        Enable AI-powered tool search functionality via tools/find method.
        Includes ToolFinderLLM (cost-optimized LLM-based), Tool_RAG (embedding-based),
        and simple keyword search capabilities with intelligent fallback.

    max_workers : int, default 20
        Maximum number of concurrent worker threads for tool execution.
        Higher values allow more parallel tool calls but use more resources.
        Set a lower number for tools that compute on this machine.

    hooks_enabled : bool, default False
        Whether to enable output processing hooks for intelligent post-processing
        of tool outputs. When True, hooks can automatically summarize long outputs,
        save results to files, or apply other transformations.

    hook_config : dict, optional
        Custom hook configuration dictionary. If provided, overrides default
        hook settings. Should contain 'hooks' list with hook definitions.
        Example: {"hooks": [{"name": "summarization_hook", "type": "SummarizationHook", ...}]}

    hook_type : str, optional
        Simple hook type selection. Can be 'SummarizationHook', 'FileSaveHook',
        or a list of both. Provides an easy way to enable hooks without full configuration.
        Takes precedence over hooks_enabled when specified.

    compact_mode : bool, default False
        Enable compact mode that only exposes core tools to prevent context window overflow.
        When True:

        - Only exposes search tools (find_tools), execute tool (execute_tool),
          and tool discovery tools (list_tools, grep_tools, get_tool_info)
        - All tools are still loaded in background for execute_tool to work
        - Prevents automatic exposure of all tools, reducing context window usage
        - Maintains full functionality through search and execute capabilities
        - Tool discovery tools enable progressive disclosure: start with minimal info, request details when needed
        - Agent-friendly features: simple text search (no regex required), natural language task discovery,
          combined search+detail tools to reduce tool call overhead

    **kwargs**
        Additional arguments passed to the underlying FastMCP server instance.
        Supports all FastMCP configuration options for advanced customization.

    Raises:
    =======
    ImportError
        If FastMCP is not installed. FastMCP is a required dependency for SMCP.
        Install with: pip install fastmcp

    Notes:
    ======
    - SMCP automatically handles ToolUniverse tool loading and MCP conversion
    - Tool search uses ToolFinderLLM (optimized for cost) when available, gracefully falls back to simpler methods
    - All tools support JSON argument passing for maximum flexibility
    - Server supports graceful shutdown and comprehensive resource cleanup
    - Thread pool execution ensures non-blocking operation for concurrent requests
    - Built-in error handling provides informative debugging information
    """

    def __init__(
        self,
        name: Optional[str] = None,
        tooluniverse_config: Optional[Union[ToolUniverse, Dict[str, Any]]] = None,
        tool_categories: Optional[List[str]] = None,
        exclude_tools: Optional[List[str]] = None,
        exclude_categories: Optional[List[str]] = None,
        include_tools: Optional[List[str]] = None,
        tools_file: Optional[str] = None,
        tool_config_files: Optional[Dict[str, str]] = None,
        include_tool_types: Optional[List[str]] = None,
        exclude_tool_types: Optional[List[str]] = None,
        profile: Optional[Union[str, List[str]]] = None,
        workspace: Optional[str] = None,
        use_global: bool = False,
        auto_expose_tools: bool = True,
        expose_agentic_prompts: bool = False,
        search_enabled: bool = True,
        max_workers: int = DEFAULT_MAX_WORKERS,
        hooks_enabled: bool = False,
        hook_config: Optional[Dict[str, Any]] = None,
        hook_type: Optional[str] = None,
        compact_mode: bool = False,
        persist_oversized_results: bool = True,
        strict_input_schemas: bool = False,
        **kwargs,
    ):
        if not FASTMCP_AVAILABLE:
            raise ImportError(
                "FastMCP is required for SMCP. Install it with: pip install fastmcp"
            )

        # Filter out SMCP-specific kwargs before passing to FastMCP
        fastmcp_kwargs = kwargs.copy()
        fastmcp_kwargs.pop("tooluniverse", None)  # Remove if accidentally passed

        # Require Bearer-token authentication on HTTP transports when a token is
        # configured. This server can execute arbitrary tools (including the
        # Python code executor), so it must not be reachable unauthenticated over
        # the network. The bind guard in run()/run_simple() refuses to expose the
        # server on a non-loopback host unless this token is set.
        from .server_security import get_api_token

        _api_token = get_api_token()
        if _api_token and "auth" not in fastmcp_kwargs:
            try:
                from fastmcp.server.auth import StaticTokenVerifier

                fastmcp_kwargs["auth"] = StaticTokenVerifier(
                    tokens={_api_token: {"client_id": "tooluniverse", "scopes": []}}
                )
            except Exception as exc:  # pragma: no cover - depends on fastmcp version
                raise RuntimeError(
                    "TOOLUNIVERSE_API_TOKEN is set but Bearer-token authentication "
                    "could not be configured on this FastMCP version. Refusing to "
                    f"start an unauthenticated server. Original error: {exc}"
                )

        # Initialize FastMCP with default settings optimized for scientific use
        super().__init__(name=name or "SMCP Server", **fastmcp_kwargs)

        # Get logger for this class
        self.logger = get_logger("SMCP")

        # Initialize ToolUniverse with hook support
        self._owns_tooluniverse = not isinstance(tooluniverse_config, ToolUniverse)
        if not self._owns_tooluniverse:
            self.tooluniverse = tooluniverse_config
        else:
            self.tooluniverse = ToolUniverse(
                tool_files=tooluniverse_config,
                keep_default_tools=True,
                hooks_enabled=hooks_enabled,
                hook_config=hook_config,
                hook_type=hook_type,
                enable_name_shortening=True,
                workspace=workspace,
                use_global=use_global,
            )

        # Configuration
        self.tool_categories = tool_categories
        self.exclude_tools = exclude_tools or []
        self.exclude_categories = exclude_categories or []
        self.include_tools = include_tools or []
        self.tools_file = tools_file
        self.tool_config_files = tool_config_files or {}
        self.include_tool_types = include_tool_types or []
        self.exclude_tool_types = exclude_tool_types or []
        self.profile = profile
        self.compact_mode = compact_mode
        if not isinstance(persist_oversized_results, bool):
            raise TypeError("persist_oversized_results must be a boolean")
        self.persist_oversized_results = persist_oversized_results
        if not isinstance(strict_input_schemas, bool):
            raise TypeError("strict_input_schemas must be a boolean")
        self.strict_input_schemas = strict_input_schemas
        # In compact mode, don't auto-expose all tools
        self.auto_expose_tools = False if compact_mode else auto_expose_tools
        self.expose_agentic_prompts = expose_agentic_prompts
        self.search_enabled = search_enabled
        self.max_workers = max_workers
        self.hooks_enabled = hooks_enabled
        self.hook_config = hook_config
        self.hook_type = hook_type

        # Profile configuration storage
        self.profile_llm_config = None
        self.profile_metadata = None

        # Thread pool for concurrent tool execution
        # Preserve request-scoped credentials and tracing context across the async-to-sync
        # boundary. Standard ThreadPoolExecutor drops ContextVars and can therefore make a hosted
        # request silently fall back to process-global credentials.
        self.executor = ContextThreadPoolExecutor(max_workers=max_workers)

        # Track exposed tools to avoid duplicates
        self._exposed_tools = set()
        self._exposed_agentic_prompts = set()

        # Initialize TaskManager for MCP Tasks support
        from .task_manager import TaskManager

        self.task_manager = TaskManager(tool_universe=self.tooluniverse)
        self._task_manager_started = False

        # Load Profile configurations first if provided
        if profile:
            self._load_profile_configs(profile)

        # Initialize SMCP-specific features (after Profile is loaded)
        self._setup_smcp_tools()

        # Register custom MCP methods
        self._register_custom_mcp_methods()

        # Tell the host model what this server is for. FastMCP's `instructions`
        # is the one piece of text an MCP host puts verbatim into the model's
        # context at session start, and this server never set it (#875). With
        # deferred tools -- Claude Code lists MCP tools by name only -- the
        # model otherwise sees `find_tools`, `grep_tools`, `execute_tool` and
        # nothing that says those names lead to genes, drugs, trials or
        # variants. A caller-supplied value flows through **kwargs to FastMCP
        # and is left alone; this is a floor, not a ceiling.
        if not getattr(self, "instructions", None):
            try:
                self.instructions = self._default_instructions()
            except Exception as exc:  # pragma: no cover - never fail a server start
                self.logger.debug("Could not derive server instructions: %s", exc)

    def _default_instructions(self) -> str:
        """Describe this server from what it actually loaded, not from a fixed list.

        Deriving the text keeps it true as the catalogue grows and as a
        deployment's own category filters narrow it, which a hard-coded
        paragraph does not.
        """
        registered = set(self._exposed_tools)
        if getattr(self, "_find_tools_registered", False):
            # find_tools is registered straight onto FastMCP by
            # _register_search_tools, so it never enters _exposed_tools.
            registered.add("find_tools")
        entry_points = [
            name
            for name in (
                "find_tools",
                "list_tools",
                "grep_tools",
                "get_tool_info",
                "execute_tool",
            )
            if name in registered
        ]
        # compact_mode and tool_finder are this server's own plumbing, not
        # subject areas; naming them would tell the model to look for a
        # "compact_mode" database.
        plumbing = {"compact_mode", "tool_finder", "special_tools", "mcp_clients"}
        categories = sorted(
            str(name)
            for name, configs in (
                getattr(self.tooluniverse, "tool_category_dicts", {}) or {}
            ).items()
            if configs and str(name) not in plumbing
        )
        total = len(getattr(self.tooluniverse, "all_tool_dict", {}) or {})

        lines = []
        if total:
            lines.append(
                f"ToolUniverse exposes {total} scientific and biomedical tools "
                "through this server."
            )
        else:
            lines.append(
                "ToolUniverse exposes scientific and biomedical tools through "
                "this server."
            )
        if {"find_tools", "execute_tool"} <= registered:
            # Codex shows only about the first 250 characters of this text, so
            # when to call and what to do next come before everything else.
            lines.append(
                "For any factual question whose answer lives in a scientific or "
                "biomedical resource, not in your own knowledge, call find_tools "
                "FIRST, then execute_tool directly."
            )
            text = "The find_tools reply already holds each tool's inputs."
            listers = [n for n in ("list_tools", "grep_tools") if n in registered]
            if "get_tool_info" in registered:
                source = (
                    f"for a name from {' or '.join(listers)}, or " if listers else ""
                )
                text += (
                    f" Use get_tool_info only {source}to see the shape of the answer."
                )
            lines.append(text)
            lines.append(
                "Such questions: identifiers, nomenclature, reference sequences, "
                "catalogue codes, measured values, annotations, approvals, trials "
                "and literature."
            )
        elif entry_points:
            lines.append("Entry points: " + ", ".join(entry_points) + ".")
            first = "find_tools" if "find_tools" in entry_points else entry_points[0]
            lines.append(
                f"Call {first} FIRST for any factual question whose answer lives in a "
                "scientific or biomedical resource rather than in your own knowledge: "
                "identifiers, nomenclature, reference sequences, catalogue codes, "
                "measured values, annotations, approvals, trials and literature."
            )
        if categories:
            shown = categories[:60]
            text = ", ".join(shown)
            if len(categories) > len(shown):
                text += f", and {len(categories) - len(shown)} more"
            lines.append(f"Subject areas loaded on this server: {text}.")
        return "\n\n".join(lines)

    def _load_profile_configs(self, profile: Union[str, List[str]]):
        """
        Load Profile configurations.

        This method loads Profile configuration(s) and retrieves the LLM config
        and metadata from ToolUniverse. It completely reuses ToolUniverse's
        load_profile functionality without reimplementing any logic.

        Args:
            profile: Profile URI or list of URIs (e.g., "./config.yaml",
                      "hf:user/repo", or ["config1.yaml", "config2.yaml"])
        """
        profile_list = [profile] if isinstance(profile, str) else profile

        for uri in profile_list:
            self.logger.info("📦 Loading Profile: %s", uri)

            # Pass filtering parameters from SMCP to load_profile
            config = self.tooluniverse.load_profile(
                uri,
                **self._own_filters(),
            )

            # Get configurations from ToolUniverse (complete reuse)
            self.profile_metadata = self.tooluniverse.get_profile_metadata()
            self.profile_llm_config = self.tooluniverse.get_profile_llm_config()

            self.logger.info("✅ Profile loaded: %s", config.get("name", "Unknown"))

    def get_llm_config(self) -> Optional[Dict[str, Any]]:
        """
        Get the current Profile LLM configuration.

        Returns:
            LLM configuration dictionary or None if not set
        """
        return self.profile_llm_config

    def _register_custom_mcp_methods(self):
        """
        Register custom MCP protocol methods for enhanced functionality.

        This method extends the standard MCP protocol by registering custom handlers
        for scientific tool discovery and search operations, as well as MCP Tasks
        support for long-running operations.

        Custom Methods Registered:
        =========================
        - tools/find: AI-powered tool discovery using natural language queries
        - tools/search: Alternative endpoint for tool search (alias for tools/find)
        - tasks/get: Get current task status
        - tasks/list: List all tasks
        - tasks/cancel: Cancel a running task
        - tasks/result: Wait for task completion and get result

        Implementation Details:
        ======================
        - Uses FastMCP's middleware system instead of request handler patching
        - Implements custom middleware methods for tools/find and tools/search
        - Adds MCP Tasks protocol support for long-running tool operations
        - Standard MCP methods (tools/list, tools/call) are handled by FastMCP
        - Implements proper error handling and JSON-RPC 2.0 compliance

        Notes:
        ======
        This method is called automatically during SMCP initialization and should
        not be called manually.
        """
        try:
            # Temporarily disabled for Codex compatibility
            # Add custom middleware for tools/find and tools/search
            # self.add_middleware(self._tools_find_middleware)

            # Register MCP Tasks handlers
            # Note: FastMCP should handle these via its built-in MCP Tasks support
            # but we provide our own handlers for compatibility
            self.logger.info(
                "✅ Custom MCP methods registration skipped for Codex compatibility"
            )
            self.logger.info("✅ MCP Tasks support initialized")

        except Exception as e:
            self.logger.error(f"Error registering custom MCP methods: {e}")

    async def get_tools(self) -> dict:
        """Return registered tools as {name: Tool} dict (fastmcp 2/3 compat).

        fastmcp 2 had get_tools() returning a dict; fastmcp 3 replaced it with
        list_tools() returning a list.  This shim unifies both APIs.
        """
        if hasattr(FastMCP, "list_tools"):
            # fastmcp 3+: list_tools() is async and returns a list of Tool objects
            tools = await FastMCP.list_tools(self)
            return {t.name: t for t in tools}
        # fastmcp 2: delegate to the inherited get_tools() coroutine
        return await FastMCP.get_tools(self)  # type: ignore[attr-defined]

    def _get_valid_categories(self):
        """Get valid tool categories from ToolUniverse."""
        try:
            if hasattr(self.tooluniverse, "get_tool_types"):
                return set(self.tooluniverse.get_tool_types())
            temp_tu = ToolUniverse()
            return set(temp_tu.get_tool_types())
        except Exception as e:
            self.logger.error(f"Error getting valid categories: {e}")
            return set()

    def _load_tools_with_filters(self, tool_type=None, clear_existing=True):
        """Load tools with the common set of filter parameters.

        Centralizes the repeated pattern of calling load_tools with the same
        exclude/include/tools_file/config kwargs used across _setup_smcp_tools.

        ``clear_existing`` defaults to True because this server's filters
        describe what it is to serve, not what to add to whatever is loaded.
        Something usually IS loaded by the time this runs: a workspace
        profile.yaml is applied when ToolUniverse is constructed, and it loads
        the whole catalogue unless it says otherwise. Before this was explicit,
        `self.include_tools` being `[]` made load_tools infer "add", so the
        server's own filters quietly kept every tool that profile had loaded.
        The compact-mode step below is the one caller that really does mean
        "as well", and says so.
        """
        self.tooluniverse.load_tools(
            tool_type=tool_type,
            exclude_tools=self.exclude_tools,
            exclude_categories=self.exclude_categories,
            include_tools=self.include_tools,
            tools_file=self.tools_file,
            tool_config_files=self.tool_config_files,
            include_tool_types=self.include_tool_types,
            exclude_tool_types=self.exclude_tool_types,
            clear_existing=clear_existing,
        )

    def _ensure_compact_mode_categories(self):
        """Load tool discovery categories required for compact mode."""
        if not self.compact_mode:
            return
        for category in ("tool_finder", "compact_mode"):
            try:
                # ADDED to the selection above, not loaded instead of it.
                self._load_tools_with_filters(
                    tool_type=[category], clear_existing=False
                )
            except Exception as e:
                self.logger.debug(f"Could not load category {category}: {e}")

    def _load_by_categories(self):
        """Load tools for the requested categories with validation and fallback."""
        try:
            valid_categories = self._get_valid_categories()
            invalid = [c for c in self.tool_categories if c not in valid_categories]

            if invalid:
                self.logger.warning(
                    f"Invalid categories {invalid}. Available: {list(valid_categories)}"
                )
                valid_only = [c for c in self.tool_categories if c in valid_categories]
                if valid_only:
                    self.logger.info(f"Loading valid categories: {valid_only}")
                    self._load_tools_with_filters(tool_type=valid_only)
                else:
                    self.logger.warning(
                        "No valid categories found, loading all tools instead"
                    )
                    self._load_tools_with_filters()
            else:
                self._load_tools_with_filters(tool_type=self.tool_categories)

            self._ensure_compact_mode_categories()

        except Exception as e:
            self.logger.error(f"Error loading specified categories: {e}")
            self.logger.info("Falling back to loading all tools")
            self._load_tools_with_filters()
            self._ensure_compact_mode_categories()

    async def _tools_find_middleware(self, context, call_next):
        """
        Middleware for handling tools/find and tools/search requests.

        This middleware intercepts tools/find and tools/search requests and
        provides AI-powered tool discovery functionality.
        """
        # Check if this is a tools/find or tools/search request
        if hasattr(context, "method") and context.method in [
            "tools/find",
            "tools/search",
        ]:
            try:
                # Handle the custom method
                result = await self._handle_tools_find(context.id, context.params)
                return result
            except Exception as e:
                self.logger.error(f"Error in tools/find middleware: {e}")
                return {
                    "jsonrpc": "2.0",
                    "id": context.id,
                    "error": {"code": -32603, "message": f"Internal error: {str(e)}"},
                }

        # For all other methods, call the next middleware/handler
        return await call_next(context)

    async def _handle_tools_find(
        self, request_id: str, params: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Handle the custom tools/find MCP method.

        Searches for tools by natural language query and returns a JSON-RPC 2.0
        response in either ``detailed`` (default) or ``mcp_standard`` format.
        """
        try:
            # Extract parameters
            query = params.get("query", "")
            categories = params.get("categories")
            limit = params.get("limit", 10)
            use_advanced_search = params.get("use_advanced_search", True)
            search_method = params.get(
                "search_method", "auto"
            )  # 'auto', 'llm', 'embedding', 'keyword'
            format_type = params.get(
                "format", "detailed"
            )  # 'detailed' or 'mcp_standard'

            if not query:
                return {
                    "jsonrpc": "2.0",
                    "id": request_id,
                    "error": {
                        "code": -32602,
                        "message": "Invalid params: 'query' is required",
                    },
                }

            # Perform the search using existing search functionality
            search_result = await self._perform_tool_search(
                query=query,
                categories=categories,
                limit=limit,
                use_advanced_search=use_advanced_search,
                search_method=search_method,
            )

            # Parse the search result
            search_data = json.loads(search_result)

            # Handle different response formats
            if isinstance(search_data, list):
                # If search_data is a list, treat it as tools directly
                tools_list = search_data
                search_metadata = {
                    "search_query": query,
                    "search_method": "unknown",
                    "total_matches": len(tools_list),
                    "categories_filtered": categories,
                }
            elif isinstance(search_data, dict):
                # If search_data is a dict, extract tools and metadata
                tools_list = search_data.get("tools", [])
                search_metadata = {
                    "search_query": query,
                    "search_method": search_data.get("search_method", "unknown"),
                    "total_matches": search_data.get("total_matches", len(tools_list)),
                    "categories_filtered": categories,
                }
            else:
                # Fallback for unexpected format
                tools_list = []
                search_metadata = {
                    "search_query": query,
                    "search_method": "unknown",
                    "total_matches": 0,
                    "categories_filtered": categories,
                }

            # Format response based on requested format
            if format_type == "mcp_standard":
                # Format as standard MCP tools/list style response
                mcp_tools_list = []
                for tool in tools_list:
                    mcp_tool = {
                        "name": tool.get("name"),
                        "description": tool.get("description", ""),
                        "inputSchema": {
                            "type": "object",
                            "properties": tool.get("parameters", {}),
                            "required": tool.get("required", []),
                        },
                    }
                    mcp_tools_list.append(mcp_tool)

                result = {
                    "tools": mcp_tools_list,
                    "_meta": search_metadata,
                }
            else:
                # Return detailed format (default)
                result = search_data

            return {"jsonrpc": "2.0", "id": request_id, "result": result}

        except json.JSONDecodeError as e:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {
                    "code": -32603,
                    "message": f"Search result parsing error: {str(e)}",
                },
            }
        except Exception as e:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "error": {
                    "code": -32603,
                    "message": f"Internal error in tools/find: {str(e)}",
                },
            }

    # -- MCP Tasks Protocol Handlers --

    async def _ensure_task_manager(self) -> None:
        """Start the task manager if it has not been started yet."""
        if not self._task_manager_started:
            await self.task_manager.start()
            self._task_manager_started = True

    async def handle_tasks_get(
        self, task_id: str, auth_context: Optional[str] = None
    ) -> Dict[str, Any]:
        """Get current task status."""
        await self._ensure_task_manager()
        return await self.task_manager.get_status(task_id, auth_context)

    async def handle_tasks_list(
        self, auth_context: Optional[str] = None, cursor: Optional[str] = None
    ) -> Dict[str, Any]:
        """List all tasks."""
        await self._ensure_task_manager()
        return await self.task_manager.list_tasks(auth_context, cursor)

    async def handle_tasks_cancel(
        self, task_id: str, auth_context: Optional[str] = None
    ) -> Dict[str, Any]:
        """Cancel a running task."""
        await self._ensure_task_manager()
        return await self.task_manager.cancel_task(task_id, auth_context)

    async def handle_tasks_result(
        self,
        task_id: str,
        auth_context: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Wait for task completion and return its result."""
        await self._ensure_task_manager()
        result = await self.task_manager.get_result(task_id, auth_context, timeout)
        return {
            "content": [
                {
                    "type": "text",
                    "text": _dump(result),
                }
            ],
            "_meta": {
                "io.modelcontextprotocol/related-task": {
                    "taskId": task_id,
                },
            },
        }

    async def _perform_tool_search(
        self,
        query: str,
        categories: Optional[List[str]],
        limit: int,
        use_advanced_search: bool,
        search_method: str = "auto",
    ) -> str:
        """
        Execute tool search using the most appropriate search method available.

        Simplified unified interface that leverages the consistent tool interfaces.
        All search tools now return JSON format directly.

        Parameters:
        ===========
        query : str
            Natural language query describing the desired tool functionality
        categories : list of str, optional
            Tool categories to filter results by
        limit : int
            Maximum number of tools to return
        use_advanced_search : bool
            Whether to prefer AI-powered search when available
        search_method : str, default 'auto'
            Specific search method: 'auto', 'llm', 'embedding', 'keyword'

        Returns:
        ========
        str
            JSON string containing search results
        """
        try:
            # Determine which tool to use based on method and availability
            tool_name = self._select_search_tool(search_method, use_advanced_search)

            # Prepare unified function call - all search tools now use same interface
            function_call = {
                "name": tool_name,
                "arguments": {"description": query, "limit": limit},
            }

            # Add categories only if provided to avoid validation issues
            if categories is not None:
                function_call["arguments"]["categories"] = categories

            # Execute the search tool
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = asyncio.get_event_loop()
            result = await loop.run_in_executor(
                self.executor, self.tooluniverse.run_one_function, function_call
            )

            # All search tools now return JSON format directly
            # Ensure result is properly serialized to JSON
            if isinstance(result, str):
                try:
                    json.loads(result)
                    serialized = _compact_json_text(result)
                except (json.JSONDecodeError, ValueError):
                    serialized = _dump({"tools": [], "result": result})
            elif isinstance(result, dict) or isinstance(result, list):
                serialized = _dump(result)
            else:
                serialized = _dump({"tools": [], "result": str(result)})

            # Guard against oversized responses
            max_chars = MAX_RESPONSE_CHARS
            if len(serialized) > max_chars:
                serialized = _truncate_response(
                    result,
                    serialized,
                    max_chars,
                    persist_full_result=self.persist_oversized_results,
                )
            return _sendable(serialized)

        except Exception as e:
            error_msg = f"Search error: {str(e)}"
            self.logger.error(
                f"_perform_tool_search failed: {error_msg}", exc_info=True
            )
            return _dump(
                {
                    "error": error_msg,
                    "error_type": type(e).__name__,
                    "query": query,
                    "tools": [],
                }
            )

    def _select_search_tool(self, search_method: str, use_advanced_search: bool) -> str:
        """
        Select the appropriate search tool based on method and availability.

        Returns:
            str: Tool name to use for search
        """
        # Get available tools
        all_tools = self.tooluniverse.return_all_loaded_tools(copy_tools=False)
        available_tool_names = [tool.get("name", "") for tool in all_tools]

        # Handle specific method requests
        if search_method == "keyword":
            return "Tool_Finder_Keyword"
        elif search_method == "llm" and "Tool_Finder_LLM" in available_tool_names:
            return "Tool_Finder_LLM"
        elif search_method == "embedding" and "Tool_Finder" in available_tool_names:
            return "Tool_Finder"
        elif search_method == "auto":
            # Auto-selection priority: Keyword > RAG > LLM
            if use_advanced_search:
                if "Tool_Finder_Keyword" in available_tool_names:
                    return "Tool_Finder_Keyword"
                if "Tool_Finder" in available_tool_names:
                    return "Tool_Finder"
                elif "Tool_Finder_LLM" in available_tool_names:
                    return "Tool_Finder_LLM"
        else:
            # Invalid method or method not available, fallback to keyword
            return "Tool_Finder_Keyword"

    def _narrow_profile_to_filters(self):
        """Apply this server's own filters to what a Profile has already loaded.

        ToolUniverse loads a workspace profile.yaml while it is constructed, and one is
        written for the user on first use. The tools were then taken as they were, so
        ``--categories uniprot`` served the whole catalogue and ``--exclude-tools`` left
        the tool in. A ToolUniverse the caller loaded and handed over stays as it is.
        """
        source = getattr(self.tooluniverse, "_current_profile_source", None)
        # A Profile given to this server was loaded with the filters already.
        if not source or self.profile or not getattr(self, "_owns_tooluniverse", False):
            return
        filters = self._own_filters()
        if filters:
            uri, merge_workspace = source
            self.tooluniverse.load_profile(
                uri, _merge_workspace=merge_workspace, **filters
            )

    def _own_filters(self) -> Dict[str, Any]:
        """The filters this server was given, as ``load_profile`` takes them."""
        filters = {
            "tool_type": self.tool_categories,
            "exclude_tools": self.exclude_tools,
            "exclude_categories": self.exclude_categories,
            "include_tools": self.include_tools,
            "tools_file": self.tools_file,
            "tool_config_files": self.tool_config_files,
            "include_tool_types": self.include_tool_types,
            "exclude_tool_types": self.exclude_tool_types,
        }
        return {name: value for name, value in filters.items() if value}

    def _setup_smcp_tools(self):
        """Initialize ToolUniverse tools, expose them as MCP tools, and set up search.

        Handles: pre-loaded tool detection, category validation and loading with
        fallback, compact mode discovery categories, tool exposure to MCP,
        search initialization, and utility tool registration.
        """
        self._narrow_profile_to_filters()

        # Determine if ToolUniverse already has tools loaded
        preloaded_tools = getattr(self.tooluniverse, "all_tools", [])
        preloaded_count = (
            len(preloaded_tools) if isinstance(preloaded_tools, list) else 0
        )
        profile_loaded = (
            self.profile
            and hasattr(self.tooluniverse, "_current_profile_config")
            and preloaded_count > 0
        )

        if preloaded_count > 0:
            self.logger.info(
                f"ToolUniverse already pre-configured with {preloaded_count} tool(s); skipping automatic loading."
            )
            self._ensure_compact_mode_categories()

        if profile_loaded:
            self.logger.info(
                f"Profile configuration loaded {preloaded_count} tool(s), skipping additional loading"
            )
            self._ensure_compact_mode_categories()
        elif preloaded_count == 0 and self.tool_categories:
            self._load_by_categories()
        elif (
            preloaded_count == 0
            and (
                self.auto_expose_tools
                or self.compact_mode
                or self.expose_agentic_prompts
            )
            and not profile_loaded
        ):
            # Load all tools by default (unless Profile already handled it)
            self._load_tools_with_filters()
            self._ensure_compact_mode_categories()
            if self.compact_mode:
                self.logger.info(
                    f"Compact mode: Loaded {len(self.tooluniverse.all_tools)} tools in background"
                )

        # Auto-expose ToolUniverse tools as MCP tools
        # In compact mode, _expose_tooluniverse_tools will call _expose_core_discovery_tools
        if self.auto_expose_tools or self.compact_mode:
            self._expose_tooluniverse_tools()

        # AgenticTool configs can also be exposed as host-executed MCP prompts.
        # This path is independent of backend LLM credentials and intentionally
        # opt-in so existing servers retain their current surface area.
        if self.expose_agentic_prompts:
            self._expose_agentic_tool_prompts()

        # Add search functionality if enabled
        if self.search_enabled:
            self._add_search_tools()

        # Add utility tools
        self._add_utility_tools()

    def _expose_tooluniverse_tools(self):
        """Convert and register loaded ToolUniverse tools as MCP-compatible tools.

        Skips meta-tools (MCPAutoLoaderTool, MCPClientTool) and tracks already-exposed
        tools to prevent duplicates. Individual tool failures are logged but do not
        halt the process.
        """
        if not hasattr(self.tooluniverse, "all_tools"):
            self.logger.warning("No all_tools attribute in tooluniverse")
            return

        # Skip automatic tool exposure in compact mode
        if self.compact_mode:
            self.logger.info(
                "Compact mode: Skipping automatic tool exposure. "
                "Only core tools will be exposed."
            )
            # In compact mode, explicitly expose only core discovery tools
            self._expose_core_discovery_tools()
            return

        self.logger.info(
            f"Exposing {len(self.tooluniverse.all_tools)} tools from ToolUniverse"
        )

        # Define tool types that should not be exposed as MCP tools
        # These are internal/meta tools that are used for loading other tools
        skip_tool_types = {"MCPAutoLoaderTool", "MCPClientTool"}

        for i, tool_config in enumerate(self.tooluniverse.all_tools):
            try:
                # Debug: Check the type of tool_config
                if not isinstance(tool_config, dict):
                    self.logger.warning(
                        f"tool_config at index {i} is not a dict, it's {type(tool_config)}: {tool_config}"
                    )
                    continue

                tool_name = tool_config.get("name")
                tool_type = tool_config.get("type")

                # Skip internal/meta tools that are used for loading other tools
                if tool_type in skip_tool_types:
                    self.logger.debug(
                        f"Skipping exposure of meta tool: {tool_name} (type: {tool_type})"
                    )
                    continue

                if tool_name and tool_name not in self._exposed_tools:
                    # tool_name is already shortened (primary identifier)
                    self._create_mcp_tool_from_tooluniverse(tool_config, tool_name)
                    self._exposed_tools.add(tool_name)

            except Exception as e:
                self.logger.error(f"Error processing tool at index {i}: {e}")
                self.logger.debug(f"Tool config: {tool_config}")
                continue

        exposed_count = len(self._exposed_tools)
        self.logger.info(f"Successfully exposed {exposed_count} tools to MCP interface")

    def _iter_agentic_prompt_configs(self):
        """Yield filtered AgenticTool configs, including configs hidden for no API key.

        ``ToolUniverse.load_tools`` retains the raw per-category configurations in
        ``tool_category_dicts`` before availability filtering removes AgenticTools
        from ``all_tools``. Reading both collections lets SMCP expose instructions
        even when the backend-executed tool cannot initialize an LLM client.
        """
        candidates = []
        category_dicts = getattr(self.tooluniverse, "tool_category_dicts", {}) or {}
        for configs in category_dicts.values():
            if isinstance(configs, list):
                candidates.extend(configs)
        candidates.extend(getattr(self.tooluniverse, "all_tools", []) or [])

        include_names = set(self.include_tools or [])
        if self.tools_file:
            try:
                include_names.update(
                    self.tooluniverse._load_tool_names_from_file(self.tools_file)
                )
            except Exception as e:
                self.logger.warning(
                    f"Could not apply tools-file filtering to AgenticTool prompts: {e}"
                )

        exclude_names = set(self.exclude_tools or [])
        include_types = set(self.include_tool_types or [])
        exclude_types = set(self.exclude_tool_types or [])
        seen = set()

        for tool_config in candidates:
            if not isinstance(tool_config, dict):
                continue
            tool_name = tool_config.get("name")
            tool_type = tool_config.get("type")
            if not tool_name or tool_name in seen or tool_type != "AgenticTool":
                continue
            if tool_name in exclude_names:
                continue
            if include_names and tool_name not in include_names:
                continue
            if include_types and tool_type not in include_types:
                continue
            if tool_type in exclude_types:
                continue
            if not tool_config.get("prompt") or not is_filled(
                tool_config, "input_arguments"
            ):
                self.logger.warning(
                    f"Skipping invalid AgenticTool prompt config: {tool_name}"
                )
                continue

            seen.add(tool_name)
            yield tool_config

    def _expose_agentic_tool_prompts(self):
        """Register loaded AgenticTool prompt templates as MCP prompts."""
        exposed_count = 0
        for tool_config in self._iter_agentic_prompt_configs():
            tool_name = tool_config["name"]
            if tool_name in self._exposed_agentic_prompts:
                continue
            try:
                self._create_mcp_prompt_from_agentic_tool(tool_config)
                self._exposed_agentic_prompts.add(tool_name)
                exposed_count += 1
            except Exception as e:
                self.logger.error(
                    f"Failed to expose AgenticTool prompt {tool_name}: {e}"
                )

        self.logger.info(
            f"Successfully exposed {exposed_count} AgenticTool prompts to MCP interface"
        )

    def _create_mcp_prompt_from_agentic_tool(self, tool_config: Dict[str, Any]):
        """Create a typed, host-executed MCP prompt from an AgenticTool config."""
        import inspect
        from typing import Annotated

        from pydantic import Field

        tool_name = tool_config["name"]
        tool_description = tool_config.get("description", "")
        prompt_description = (
            "Host-executed instruction derived from the ToolUniverse AgenticTool "
            f"'{tool_name}'. {tool_description}"
        ).strip()
        parameters = peek(tool_config, "parameter", {}) or {}
        properties = parameters.get("properties", {}) or {}
        input_arguments = peek(tool_config, "input_arguments", []) or []
        required_params = parameters.get("required", []) or []

        func_params = []
        param_annotations = {}
        for is_required_phase in (True, False):
            for param_name in input_arguments:
                param_info = properties.get(param_name, {}) or {}
                is_required = param_name in required_params
                if is_required != is_required_phase:
                    continue

                python_type, extra_kwargs = self._resolve_param_type(param_info)
                field = Field(
                    description=param_info.get(
                        "description", f"{param_name} parameter"
                    ),
                    **extra_kwargs,
                )
                if is_required:
                    annotated_type = Annotated[python_type, field]
                    default = inspect.Parameter.empty
                else:
                    annotated_type = Annotated[Union[python_type, type(None)], field]
                    default = None

                param_annotations[param_name] = annotated_type
                func_params.append(
                    inspect.Parameter(
                        param_name,
                        inspect.Parameter.POSITIONAL_OR_KEYWORD,
                        default=default,
                        annotation=annotated_type,
                    )
                )

        def dynamic_prompt_function(**kwargs) -> str:
            prompt_arguments = {
                key: value for key, value in kwargs.items() if value is not None
            }
            return render_agentic_instruction(tool_config, prompt_arguments)

        dynamic_prompt_function.__name__ = tool_name
        dynamic_prompt_function.__signature__ = inspect.Signature(func_params)
        annotations = param_annotations.copy()
        annotations["return"] = str
        dynamic_prompt_function.__annotations__ = annotations
        dynamic_prompt_function.__doc__ = prompt_description

        self.prompt(
            name=tool_name,
            description=prompt_description,
            tags={"tooluniverse", "agentic-instruction"},
            meta={
                "tooluniverse": {
                    "source_type": "AgenticTool",
                    "execution": "host",
                }
            },
        )(dynamic_prompt_function)

    def _expose_core_discovery_tools(self):
        """
        Expose only core tool discovery tools in compact mode.
        """
        core_tool_names = [
            "list_tools",
            "grep_tools",
            "get_tool_info",
            "execute_tool",
        ]

        exposed_count = 0
        for tool_config in self.tooluniverse.all_tools:
            if not isinstance(tool_config, dict):
                continue

            tool_name = tool_config.get("name")
            if tool_name in core_tool_names:
                try:
                    if tool_name not in self._exposed_tools:
                        self._create_mcp_tool_from_tooluniverse(tool_config)
                        self._exposed_tools.add(tool_name)
                        exposed_count += 1
                        self.logger.debug(f"Exposed core tool: {tool_name}")
                except Exception as e:
                    self.logger.warning(f"Failed to expose core tool {tool_name}: {e}")

        self.logger.info(f"Compact mode: Exposed {exposed_count} core discovery tools")

    def _add_search_tools(self):
        """Register the ``find_tools`` MCP tool for AI-powered tool discovery.

        Initializes the tool finder (ToolFinderLLM > Tool_RAG > keyword fallback)
        and registers a ``find_tools`` MCP tool that delegates to ``_perform_tool_search``.
        """

        # Initialize tool finder (prefer LLM-based if available, fallback to embedding-based)
        self._init_tool_finder()

        if "tool_finder" in (self.exclude_categories or []):
            self.logger.info(
                "🚫 Skipping 'find_tools' registration (tool_finder excluded)"
            )
            return

        from mcp.types import ToolAnnotations

        @self.tool(
            annotations=ToolAnnotations(
                title="Find tools by description",
                readOnlyHint=True,  # Search tool is read-only
                destructiveHint=False,
            ),
            # From the return annotation FastMCP would declare {"result": string} and send
            # the whole answer a second time, escaped, as structuredContent.
            output_schema=None,
        )
        async def find_tools(
            query: str,
            categories: Optional[List[str]] = None,
            limit: int = 10,
            use_advanced_search: bool = True,
            search_method: str = "auto",
        ) -> str:
            """
            Find ToolUniverse tools for a task. Returns each tool's name, description and
            full inputs: enough to run it without get_tool_info.

            Args:
                query: Search query describing the desired functionality
                categories: Optional list of categories to filter by
                limit: Maximum number of results to return (default: 10)
                use_advanced_search: Use AI-powered search if available (default: True)
                search_method: Specific search method - 'auto', 'llm', 'embedding', 'keyword' (default: 'auto')

            Returns:
                JSON string containing matching tools with detailed information
            """
            return await self._perform_tool_search(
                query, categories, limit, use_advanced_search, search_method
            )

        # # Keep the original search_tools as an alias for backward compatibility
        # @self.tool()
        # async def search_tools(
        #     query: str,
        #     categories: Optional[List[str]] = None,
        #     limit: int = 10,
        #     use_advanced_search: bool = True,
        #     search_method: str = 'auto'
        # ) -> str:
        #     """
        #     Search available ToolUniverse tools (alias for find_tools).

        #     Args:
        #         query: Search query string describing the desired functionality
        #         categories: Optional list of categories to filter by
        #         limit: Maximum number of results to return
        #         use_advanced_search: Whether to use AI-powered tool finder
        #         search_method: Specific search method - 'auto', 'llm', 'embedding', 'keyword' (default: 'auto')

        #     Returns:
        #         JSON string containing matching tools information
        #     """
        #     return await self._perform_tool_search(query, categories, limit, use_advanced_search, search_method)

        self._find_tools_registered = True

    def _init_tool_finder(self):
        """Initialize the best available tool finder (LLM > RAG > keyword).

        Sets ``self.tool_finder_available`` and ``self.tool_finder_type``.
        Attempts to load the ``tool_finder`` category if no search tools
        are found among the already-loaded tools.
        """
        self.tool_finder_available = False
        self.tool_finder_type = None

        # Check if ToolFinderLLM is available in loaded tools
        try:
            all_tools = self.tooluniverse.return_all_loaded_tools(copy_tools=False)
            available_tool_names = [tool.get("name", "") for tool in all_tools]

            # Try ToolFinderLLM first (more advanced)
            if "Tool_Finder_LLM" in available_tool_names:
                self.tool_finder_available = True
                self.tool_finder_type = "Tool_Finder_LLM"
                self.logger.info("✅ Tool_Finder_LLM available for advanced search")
                return

            # Fallback to Tool_RAG (embedding-based)
            if "Tool_RAG" in available_tool_names:
                self.tool_finder_available = True
                self.tool_finder_type = "Tool_RAG"
                self.logger.info(
                    "✅ Tool_RAG (embedding-based) available for advanced search"
                )
                return

            # Check if ToolFinderKeyword is available for simple search
            if "Tool_Finder_Keyword" in available_tool_names:
                self.logger.info("✅ ToolFinderKeyword available for simple search")

            self.logger.warning("⚠️ No advanced tool finders available in loaded tools")
            self.logger.debug(
                f"Available tools: {available_tool_names[:5]}..."
            )  # Show first 5 tools
        except Exception as e:
            self.logger.warning(f"⚠️ Failed to check for tool finders: {e}")

        # Try to load tool finder tools if not already loaded
        try:
            # Respect exclude_categories - don't load if explicitly excluded
            if "tool_finder" in (self.exclude_categories or []):
                self.logger.debug("tool_finder category is excluded, skipping load")
            elif not self.tool_finder_available:
                # Only load if search tools aren't already available
                self.logger.info(
                    "Attempting to load tool_finder category for search functionality"
                )
                try:
                    # ADDED to whatever is serving, like the compact-mode step:
                    # this is a search capability the server lacked, not a new
                    # selection of what to serve.
                    self._load_tools_with_filters(
                        tool_type=["tool_finder"], clear_existing=False
                    )
                except Exception as e:
                    self.logger.debug(f"Could not load tool_finder category: {e}")

            # Re-check availability after potential loading
            all_tools = self.tooluniverse.return_all_loaded_tools(copy_tools=False)
            available_tool_names = [tool.get("name", "") for tool in all_tools]

            if "Tool_Finder_LLM" in available_tool_names:
                self.tool_finder_available = True
                self.tool_finder_type = "Tool_Finder_LLM"
                self.logger.info(
                    "✅ Successfully loaded Tool_Finder_LLM for advanced search"
                )
            elif "Tool_RAG" in available_tool_names:
                self.tool_finder_available = True
                self.tool_finder_type = "Tool_RAG"
                self.logger.info("✅ Successfully loaded Tool_RAG for advanced search")
            else:
                self.logger.warning("⚠️ Failed to load any advanced tool finder tools")

            # Check if ToolFinderKeyword is available for simple search
            if "Tool_Finder_Keyword" in available_tool_names:
                self.logger.info("✅ Tool_Finder_Keyword available for simple search")
            else:
                self.logger.warning(
                    "⚠️ ToolFinderKeyword not available, using fallback search"
                )

        except Exception as e:
            self.logger.warning(f"⚠️ Failed to load tool finder tools: {e}")
            self.logger.info(
                "📝 Advanced search will not be available, using simple keyword search only"
            )

    def _add_utility_tools(self):
        """Register utility tools (currently a no-op; execute_tool is a native ToolUniverse tool)."""

        # Note: execute_tool is now a ToolUniverse native tool
        # It is exposed via _expose_core_discovery_tools() in compact mode
        # or via _expose_tooluniverse_tools() in normal mode

    def add_custom_tool(
        self, name: str, function: Callable, description: Optional[str] = None, **kwargs
    ):
        """Add a custom Python function as an MCP tool.

        Args:
            name: Unique tool name for the MCP interface.
            function: Sync or async callable to register.
            description: If provided, overrides the function's docstring.
            **kwargs: Additional FastMCP tool configuration options.

        Returns:
            The decorated function registered with FastMCP.
        """
        if description:
            function.__doc__ = description

        # Use FastMCP's tool decorator
        decorated_function = self.tool(name=name, **kwargs)(function)
        return decorated_function

    def _get_tool_annotations(self, tool_config: Dict[str, Any]) -> Dict[str, bool]:
        """
        Get MCP tool annotations from tool config.

        Annotations should already be computed and stored in tool_config['mcp_annotations']
        during tool registration. This method simply retrieves them, with a fallback
        to compute them if they're missing (for backward compatibility).

        Parameters
        ----------
        tool_config : dict
            Tool configuration dictionary

        Returns
        -------
        dict
            Dictionary with readOnlyHint and destructiveHint boolean values
        """
        # Check if annotations are already in tool_config (preferred)
        if "mcp_annotations" in tool_config:
            return peek(tool_config, "mcp_annotations")

        # Fallback: compute annotations if not present (backward compatibility)
        from .tool_defaults import get_annotations_for_tool

        return get_annotations_for_tool(tool_config=tool_config)

    async def close(self):
        """Gracefully shut down the SMCP server, stopping the task manager and thread pool."""
        try:
            # Stop TaskManager
            if self._task_manager_started:
                await self.task_manager.stop()
                self.logger.info("TaskManager stopped")
        except Exception as e:
            self.logger.error(f"Error stopping TaskManager: {e}")

        try:
            # Shutdown thread pool
            self.executor.shutdown(wait=True)
        except Exception:
            pass

    def _print_tooluniverse_banner(self):
        """Print ToolUniverse branding banner after FastMCP banner with dynamic information."""
        # Get transport info if available
        transport_display = getattr(self, "_transport_type", "Unknown")
        server_url = getattr(self, "_server_url", "N/A")
        tools_count = len(self._exposed_tools)

        # Map transport types to display names
        transport_map = {
            "stdio": "STDIO",
            "streamable-http": "Streamable-HTTP",
            "http": "HTTP",
            "sse": "SSE",
        }
        transport_name = transport_map.get(transport_display, transport_display)

        # Format lines with proper alignment (matching FastMCP style)
        # Each line should be exactly 75 characters (emoji takes 2 display widths but counts as 1 in len())
        transport_line = f"                 📦 Transport:       {transport_name}"
        server_line = f"                 🔗 Server URL:      {server_url}"
        tools_line = f"                 🧰 Loaded Tools:    {tools_count}"

        # Pad to exactly 75 characters (emoji counts as 1 in len() but displays as 2)
        transport_line = transport_line + " " * (75 - len(transport_line))
        server_line = server_line + " " * (75 - len(server_line))
        tools_line = tools_line + " " * (75 - len(tools_line))

        banner = f"""
╭────────────────────────────────────────────────────────────────────────────╮
│                                                                            │
│                         🧬 ToolUniverse SMCP Server 🧬                     │
│                                                                            │
│            Bridging AI Agents with Scientific Computing Tools              │
│                                                                            │
│{transport_line}│
│{server_line}│
│{tools_line}│
│                                                                            │
│                 🌐 Website:  https://aiscientist.tools/                    │
│                 💻 GitHub:   https://github.com/mims-harvard/ToolUniverse  │
│                                                                            │
╰────────────────────────────────────────────────────────────────────────────╯
"""
        # In stdio mode, ensure the banner goes to stderr to avoid polluting stdout
        # which must exclusively carry JSON-RPC messages.
        import sys as _sys

        if getattr(self, "_transport_type", None) == "stdio":
            print(banner, file=_sys.stderr)
        else:
            print(banner)

    def run(self, *args, **kwargs):
        """
        Override run method to display ToolUniverse banner after FastMCP banner.

        This method intercepts the parent's run() call to inject our custom banner
        immediately after FastMCP displays its startup banner.
        """
        # Save transport information for banner display
        transport = kwargs.get("transport", args[0] if args else "unknown")
        host = kwargs.get("host", "127.0.0.1")
        port = kwargs.get("port", 7000)

        self._transport_type = transport

        # Refuse to expose an HTTP/SSE server on a non-loopback interface unless
        # a TOOLUNIVERSE_API_TOKEN is set (which also enables Bearer auth above).
        if transport in ("streamable-http", "http", "sse"):
            from .server_security import enforce_bind_security

            enforce_bind_security(host)

            # Binding to loopback is not, by itself, safe from remote browsers:
            # DNS rebinding lets a malicious webpage resolve its own origin to
            # 127.0.0.1 and reach this MCP endpoint as an in-browser client,
            # with no Bearer token required. FastMCP validates Host/Origin
            # itself once told to; ToolUniverse just needs to opt in.
            kwargs.setdefault("host_origin_protection", "auto")

        # Build server URL based on transport
        if transport == "streamable-http" or transport == "http":
            self._server_url = f"http://{host}:{port}/mcp"
        elif transport == "sse":
            self._server_url = f"http://{host}:{port}"
        else:
            self._server_url = "N/A (stdio mode)"

        # Use threading to print our banner shortly after FastMCP's banner
        import threading
        import time

        def delayed_banner():
            """Print ToolUniverse banner with a small delay to appear after FastMCP banner."""
            time.sleep(1.0)  # Delay to ensure FastMCP banner displays first
            self._print_tooluniverse_banner()

        # Start banner thread only on first run
        if not hasattr(self, "_tooluniverse_banner_shown"):
            self._tooluniverse_banner_shown = True
            banner_thread = threading.Thread(target=delayed_banner, daemon=True)
            banner_thread.start()

        # Call parent's run method (blocking call)
        return super().run(*args, **kwargs)

    def run_simple(
        self,
        transport: Literal["stdio", "http", "sse"] = "http",
        host: str = "127.0.0.1",
        port: int = 7000,
        **kwargs,
    ):
        """Start the SMCP server with the given transport.

        Args:
            transport: Communication protocol - "stdio", "http", or "sse".
            host: Bind address for HTTP/SSE transports.
            port: Port for HTTP/SSE transports.
            **kwargs: Additional arguments passed to FastMCP's run().
        """
        self.logger.info(f"🚀 Starting SMCP server '{self.name}'...")
        self.logger.info(
            f"📊 Loaded {len(self._exposed_tools)} tools from ToolUniverse"
        )
        self.logger.info(f"🔍 Search enabled: {self.search_enabled}")

        # Log hook configuration
        if self.hooks_enabled or self.hook_type:
            if self.hook_type:
                self.logger.info(f"🔗 Hooks enabled: {self.hook_type}")
            elif self.hook_config:
                hook_count = len(self.hook_config.get("hooks", []))
                self.logger.info(f"🔗 Hooks enabled: {hook_count} custom hooks")
            else:
                self.logger.info("🔗 Hooks enabled: default configuration")
        else:
            self.logger.info("🔗 Hooks disabled")

        # Configure logger for stdio mode to avoid stdout pollution
        if transport == "stdio":
            import logging
            import sys

            # Redirect all logger output to stderr for stdio mode
            for handler in self.logger.handlers[:]:
                self.logger.removeHandler(handler)

            stderr_handler = logging.StreamHandler(sys.stderr)
            stderr_handler.setLevel(logging.INFO)
            formatter = logging.Formatter("%(message)s")
            stderr_handler.setFormatter(formatter)
            self.logger.addHandler(stderr_handler)
            self.logger.setLevel(logging.INFO)

            # Also redirect root logger to stderr
            root_logger = logging.getLogger()
            for handler in root_logger.handlers[:]:
                root_logger.removeHandler(handler)
            root_logger.addHandler(stderr_handler)
            root_logger.setLevel(logging.INFO)

        try:
            if transport == "stdio":
                self.run(transport="stdio", **kwargs)
            elif transport == "http":
                self.run(transport="streamable-http", host=host, port=port, **kwargs)
            elif transport == "sse":
                self.run(transport="sse", host=host, port=port, **kwargs)
            else:
                raise ValueError(f"Unsupported transport: {transport}")

        except KeyboardInterrupt:
            self.logger.info("\n🛑 Server stopped by user")
        except Exception as e:
            self.logger.error(f"❌ Server error: {e}")
            raise
        finally:
            # Cleanup
            asyncio.run(self.close())

    # ------------------------------------------------------------------
    # JSON Schema -> Python type helpers for MCP tool construction
    # ------------------------------------------------------------------

    # Simple JSON Schema type -> Python type mapping (with lenient str coercion)
    _SIMPLE_TYPE_MAP = {
        "string": str,
        "integer": Union[int, str],
        "number": Union[float, str],
        "boolean": Union[bool, str],
        "array": list,
        "object": dict,
    }

    @staticmethod
    def _resolve_oneof_type(
        param_info: Dict[str, Any], *, strict: bool = False
    ) -> tuple:
        """Convert a JSON Schema oneOf spec to (python_type, field_kwargs_update).

        Returns:
            (python_type, extra_field_kwargs) where extra_field_kwargs may contain
            json_schema_extra with the oneOf schema.
        """
        one_of_types: List = []
        one_of_schemas: List = []
        for item in param_info["oneOf"]:
            item_type = item.get("type")
            if item_type == "string":
                if strict:
                    from pydantic import StrictStr

                    one_of_types.append(StrictStr)
                else:
                    one_of_types.append(str)
                one_of_schemas.append({"type": "string"})
            elif item_type == "array":
                items = item.get("items", {})
                if items.get("type") == "string":
                    one_of_types.append(list[str])
                    one_of_schemas.append(
                        {"type": "array", "items": {"type": "string"}}
                    )
                else:
                    one_of_types.append(list)
                    one_of_schemas.append({"type": "array", "items": items})
            elif item_type == "integer":
                if strict:
                    from pydantic import StrictInt

                    one_of_types.append(StrictInt)
                else:
                    one_of_types.append(int)
                one_of_schemas.append({"type": "integer"})
            elif item_type == "number":
                if strict:
                    from pydantic import StrictFloat

                    one_of_types.append(StrictFloat)
                else:
                    one_of_types.append(float)
                one_of_schemas.append({"type": "number"})
            elif item_type == "boolean":
                if strict:
                    from pydantic import StrictBool

                    one_of_types.append(StrictBool)
                else:
                    one_of_types.append(bool)
                one_of_schemas.append({"type": "boolean"})
            elif item_type == "object":
                one_of_types.append(dict)
                one_of_schemas.append(item)
            elif item_type == "null":
                one_of_types.append(type(None))
                one_of_schemas.append({"type": "null"})

        if len(one_of_types) == 0:
            python_type = str
        elif len(one_of_types) == 1:
            python_type = one_of_types[0]
        else:
            python_type = Union[tuple(one_of_types)]

        return python_type, {"json_schema_extra": {"oneOf": one_of_schemas}}

    @classmethod
    def _strict_param_type(cls, param_info: Dict[str, Any]):
        """Build a non-coercing Python type from one JSON Schema property."""
        from pydantic import StrictBool, StrictFloat, StrictInt, StrictStr

        enum = param_info.get("enum")
        if isinstance(enum, list) and enum:
            return Literal[tuple(enum)]

        alternatives = param_info.get("oneOf") or param_info.get("anyOf")
        if isinstance(alternatives, list) and alternatives:
            types = [
                cls._strict_param_type(option)
                for option in alternatives
                if isinstance(option, dict)
            ]
            return (
                Union[tuple(types)] if len(types) > 1 else (types[0] if types else Any)
            )

        param_type = param_info.get("type")
        if isinstance(param_type, list):
            types = [
                type(None)
                if item == "null"
                else cls._strict_param_type({**param_info, "type": item})
                for item in param_type
            ]
            return Union[tuple(types)] if len(types) > 1 else types[0]
        if param_type == "string":
            return StrictStr
        if param_type == "integer":
            return StrictInt
        if param_type == "number":
            return StrictFloat
        if param_type == "boolean":
            return StrictBool
        if param_type == "array":
            return list[cls._strict_param_type(param_info.get("items", {}))]
        if param_type == "object":
            return dict
        if param_type == "null":
            return type(None)
        return Any

    @staticmethod
    def _strict_field_constraints(param_info: Dict[str, Any]) -> Dict[str, Any]:
        """Translate common JSON Schema limits into Pydantic Field limits."""
        constraints: Dict[str, Any] = {}
        param_type = param_info.get("type")
        # "type" may be a list. ["integer", "null"] is how an optional parameter
        # is spelled across the shipped configs, and it is also what
        # mcp_tool_registry._py_type_to_json_schema infers for Optional[int].
        # The set membership test below hashes its left operand, so a list
        # raised TypeError: unhashable type: 'list'. Narrow to the first
        # non-null member, the same way _resolve_param_type does in its
        # non-strict branch, so the limits are still applied. The first
        # non-null member is the right one to read: of the 1674 list typed
        # parameters under data/, the 59 that carry a limit are either nullable
        # or ["array", "string"], so that member is what the limit describes.
        if isinstance(param_type, list):
            non_null = [item for item in param_type if item != "null"]
            param_type = non_null[0] if non_null else None
        if param_type == "string":
            mapping = {
                "minLength": "min_length",
                "maxLength": "max_length",
                "pattern": "pattern",
            }
        elif param_type in {"integer", "number"}:
            mapping = {
                "minimum": "ge",
                "maximum": "le",
                "exclusiveMinimum": "gt",
                "exclusiveMaximum": "lt",
                "multipleOf": "multiple_of",
            }
        elif param_type == "array":
            mapping = {"minItems": "min_length", "maxItems": "max_length"}
        else:
            mapping = {}
        for schema_name, field_name in mapping.items():
            if schema_name in param_info:
                constraints[field_name] = param_info[schema_name]
        return constraints

    @classmethod
    def _resolve_param_type(
        cls, param_info: Dict[str, Any], *, strict: bool = False
    ) -> tuple:
        """Map a single JSON Schema parameter to (python_type, extra_field_kwargs).

        Handles oneOf, simple types, array items cleanup, and nested object cleanup.
        """
        extra: Dict[str, Any] = {}

        if strict:
            return cls._strict_param_type(param_info), {
                "json_schema_extra": copy.deepcopy(param_info),
                **cls._strict_field_constraints(param_info),
            }

        # oneOf takes priority
        if "oneOf" in param_info:
            return cls._resolve_oneof_type(param_info)

        param_type = param_info.get("type", "string")

        # Handle nullable types like ["string", "null"]
        if isinstance(param_type, list):
            non_null = [t for t in param_type if t != "null"]
            is_nullable = "null" in param_type
            base_type = non_null[0] if non_null else "string"
            python_types = [cls._SIMPLE_TYPE_MAP.get(item, str) for item in non_null]
            if len(python_types) > 1:
                base_python_type = Union[tuple(python_types)]
            else:
                base_python_type = python_types[0] if python_types else str
            python_type = (
                Optional[base_python_type] if is_nullable else base_python_type
            )
            extra["json_schema_extra"] = {"type": param_info["type"]}
            param_type = base_type
        else:
            python_type = cls._SIMPLE_TYPE_MAP.get(param_type, str)

        if param_type == "array":
            items_info = param_info.get("items", {})
            cleaned_items = (
                {k: v for k, v in items_info.items() if k != "required"}
                if items_info
                else {"type": "string"}
            )
            array_schema = {"type": "array"}
            if items_info:
                array_schema["items"] = cleaned_items
            for key in ("prefixItems", "minItems", "maxItems", "uniqueItems"):
                if key in param_info:
                    array_schema[key] = param_info[key]
            extra["json_schema_extra"] = array_schema

        elif param_type == "object":
            object_props = param_info.get("properties", {})
            if object_props:
                cleaned_props = {}
                nested_required = []
                for prop_name, prop_val in object_props.items():
                    cleaned = prop_val.copy()
                    if "required" in cleaned:
                        req_value = cleaned.pop("required")
                        if req_value in ["True", "true", True]:
                            nested_required.append(prop_name)
                    cleaned_props[prop_name] = cleaned
                schema = {"type": "object", "properties": cleaned_props}
                if nested_required:
                    schema["required"] = nested_required
                extra["json_schema_extra"] = schema

        elif param_type not in cls._SIMPLE_TYPE_MAP:
            extra["json_schema_extra"] = {"type": param_type}

        return python_type, extra

    def _create_mcp_tool_from_tooluniverse(
        self, tool_config: Dict[str, Any], mcp_name: Optional[str] = None
    ):
        """Create an MCP tool from a ToolUniverse tool configuration.

        This method creates a function with proper parameter signatures that match
        the ToolUniverse tool schema, enabling FastMCP's automatic parameter validation.

        Args:
            tool_config: ToolUniverse tool configuration dictionary
            mcp_name: Optional shortened name for MCP exposure (if None, uses original name)
        """
        try:
            # Debug: Ensure tool_config is a dictionary
            if not isinstance(tool_config, dict):
                raise ValueError(
                    f"tool_config must be a dictionary, got {type(tool_config)}: {tool_config}"
                )

            tool_name = tool_config["name"]
            # Use shortened MCP name if provided, otherwise use original
            exposed_name = mcp_name if mcp_name is not None else tool_name
            description = tool_config.get(
                "description", f"ToolUniverse tool: {tool_name}"
            )
            parameters = peek(tool_config, "parameter", {})

            # Extract parameter information from the schema
            # Handle case where properties might be None (like in Finish tool)
            properties = parameters.get("properties")
            if properties is None:
                properties = {}
            required_params = parameters.get("required", [])

            def _schema_allows_null(schema: Dict[str, Any]) -> bool:
                schema_type = schema.get("type")
                if schema_type == "null":
                    return True
                if isinstance(schema_type, list) and "null" in schema_type:
                    return True
                return any(
                    _schema_allows_null(option)
                    for key in ("oneOf", "anyOf")
                    for option in schema.get(key, [])
                    if isinstance(option, dict)
                )

            # Handle non-standard schema format where 'required' is set on individual properties
            # instead of at the object level (common in ToolUniverse schemas)
            if not required_params and properties:
                required_params = [
                    param_name
                    for param_name, param_info in properties.items()
                    if param_info.get("required", False)
                ]

            # Build function signature dynamically with Pydantic Field support
            import inspect
            import keyword
            from typing import Annotated
            from pydantic import Field

            from .mcp_schema_adapter import (
                SignatureParameter,
                register_schema_passthrough_tool,
                register_signature_tool,
            )

            def _sanitize_param_name(name: str) -> str:
                """Convert an API param name to a valid Python identifier."""
                safe = name.replace("-", "_")
                if keyword.iskeyword(safe) or not safe.isidentifier():
                    safe = safe + "_"
                return safe

            # Create parameter signature for the function
            func_params = []
            param_annotations = {}
            schema_parameters = {}
            # Maps safe Python name → original API param name (only populated when different)
            _param_name_map: dict[str, str] = {}
            preserve_none = set(required_params)

            # Process parameters in two phases: required first, then optional
            # This ensures Python function signature validity (no default args before non-default)
            for is_required_phase in [True, False]:
                for param_name, param_info in properties.items():
                    safe_name = _sanitize_param_name(param_name)
                    if safe_name != param_name:
                        _param_name_map[safe_name] = param_name
                    param_description = param_info.get(
                        "description", f"{param_name} parameter"
                    )
                    is_required = param_name in required_params

                    # Skip if not in current phase
                    if is_required != is_required_phase:
                        continue

                    # Resolve Python type and optional json_schema_extra
                    python_type, extra_kwargs = self._resolve_param_type(
                        param_info, strict=self.strict_input_schemas
                    )
                    field_kwargs = {"description": param_description, **extra_kwargs}
                    pydantic_field = Field(**field_kwargs)

                    if is_required:
                        # Required parameter with description and schema info
                        schema_type = python_type
                        annotated_type = Annotated[schema_type, pydantic_field]
                        param_annotations[safe_name] = annotated_type
                        func_params.append(
                            inspect.Parameter(
                                safe_name,
                                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                annotation=annotated_type,
                            )
                        )
                    else:
                        # Optional parameter with description, schema info and default value
                        schema_type = (
                            python_type
                            if self.strict_input_schemas
                            else Union[python_type, type(None)]
                        )
                        annotated_type = Annotated[schema_type, pydantic_field]
                        param_annotations[safe_name] = annotated_type
                        default = (
                            param_info.get("default")
                            if self.strict_input_schemas
                            else None
                        )
                        # With a non-null default, None can only be an explicit input.
                        if default is not None and _schema_allows_null(param_info):
                            preserve_none.add(param_name)
                        func_params.append(
                            inspect.Parameter(
                                safe_name,
                                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                default=default,
                                annotation=annotated_type,
                            )
                        )
                    schema_parameters[safe_name] = SignatureParameter(
                        schema_type,
                        is_required,
                        param_description,
                        extra_kwargs.get("json_schema_extra"),
                    )

            # Add _tooluniverse_stream as an optional parameter for streaming support
            # This parameter is NOT exposed in the MCP schema (it's in kwargs but not in param_annotations)
            # Users can pass it to enable streaming, but it won't appear in the tool schema

            async def dynamic_tool_function(**kwargs) -> str:
                """Execute ToolUniverse tool with provided arguments."""
                import json

                stream_callback = None
                try:
                    # Remove ctx if present (legacy support)
                    ctx = kwargs.pop("ctx", None) if "ctx" in kwargs else None
                    # Extract streaming flag (users can optionally pass this)
                    stream_flag = bool(kwargs.pop("_tooluniverse_stream", False))
                    # Extract task metadata if present (for MCP Tasks)
                    task_request = (
                        kwargs.pop("_task", None) if "_task" in kwargs else None
                    )

                    # Drop None placeholders for omitted arguments and reverse-map
                    # sanitized param names (e.g. from_ → from, phys_par → phys-par)
                    args_dict = {
                        _param_name_map.get(k, k): v
                        for k, v in kwargs.items()
                        if v is not None or _param_name_map.get(k, k) in preserve_none
                    }
                    # FastMCP validates a required nullable input before this
                    # function, but its Pydantic invocation drops the explicit
                    # ``None`` from kwargs. Reinsert only those already-validated
                    # nullable required parameters; genuinely missing required
                    # non-null inputs still fail below.
                    for param_name in required_params:
                        if param_name not in args_dict and _schema_allows_null(
                            properties.get(param_name, {})
                        ):
                            args_dict[param_name] = None

                    # Check if tool supports tasks
                    execution_config = tool_config.get("execution", {})
                    task_support = execution_config.get("taskSupport", "forbidden")

                    # Handle task request
                    if task_request and task_support != "forbidden":
                        # Create task instead of executing directly
                        if not self._task_manager_started:
                            await self.task_manager.start()
                            self._task_manager_started = True

                        ttl = task_request.get("ttl", 3600000)  # Default 1 hour
                        task_id = await self.task_manager.create_task(
                            tool_name=tool_name,
                            arguments=args_dict,
                            ttl=ttl,
                        )

                        # Return task creation response
                        return _dump(
                            {
                                "_meta": {
                                    "task": {
                                        "taskId": task_id,
                                        "status": "working",
                                        "statusMessage": f"Task {task_id} submitted",
                                        "pollInterval": 5000,
                                    }
                                }
                            }
                        )

                    elif task_request and task_support == "forbidden":
                        return _dump(
                            {
                                "error": f"Tool {tool_name} does not support task execution"
                            }
                        )

                    # Validate required parameters (check against args_dict, not filtered_args)
                    missing_required = [
                        param for param in required_params if param not in args_dict
                    ]
                    if missing_required:
                        return _dump(
                            {
                                "error": f"Missing required parameters: {missing_required}",
                                "required": required_params,
                                "provided": list(args_dict.keys()),
                            }
                        )

                    function_call = {"name": tool_name, "arguments": args_dict}

                    try:
                        loop = asyncio.get_running_loop()
                    except RuntimeError:
                        loop = asyncio.get_event_loop()

                    if stream_flag and ctx is not None:

                        def _stream_callback(chunk: str) -> None:
                            if not chunk:
                                return
                            try:
                                future = asyncio.run_coroutine_threadsafe(
                                    ctx.info(_sendable(chunk)), loop
                                )

                                def _log_future_result(fut) -> None:
                                    exc = fut.exception()
                                    if exc:
                                        self.logger.debug(
                                            f"Streaming callback error for {tool_name}: {exc}"
                                        )

                                future.add_done_callback(_log_future_result)
                            except Exception as cb_error:  # noqa: BLE001
                                self.logger.debug(
                                    f"Failed to dispatch stream chunk for {tool_name}: {cb_error}"
                                )

                        # Assign the function to stream_callback
                        stream_callback = _stream_callback

                        # Note: _tooluniverse_stream was extracted from kwargs above
                        # and is not passed to the tool. The stream_callback is sufficient
                        # to enable streaming for downstream tools.

                    # In stdio mode, capture stdout to prevent pollution of JSON-RPC stream
                    is_stdio_mode = getattr(self, "_transport_type", None) == "stdio"

                    if is_stdio_mode:
                        # Wrap tool execution to capture stdout and redirect to stderr
                        def _run_with_stdout_capture():
                            import io

                            old_stdout = sys.stdout
                            try:
                                # Capture stdout during tool execution
                                stdout_capture = io.StringIO()
                                sys.stdout = stdout_capture

                                # Execute the tool
                                result = self.tooluniverse.run_one_function(
                                    function_call,
                                    stream_callback=stream_callback,
                                )

                                # Get captured output and redirect to stderr
                                captured_output = stdout_capture.getvalue()
                                if captured_output:
                                    self.logger.debug(
                                        f"[{tool_name}] Captured stdout: {captured_output}"
                                    )
                                    # Write to stderr to avoid polluting stdout
                                    print(captured_output, file=sys.stderr, end="")

                                return result
                            finally:
                                sys.stdout = old_stdout

                        run_callable = _run_with_stdout_capture
                    else:
                        # In HTTP/SSE mode, no need to capture stdout
                        run_callable = functools.partial(
                            self.tooluniverse.run_one_function,
                            function_call,
                            stream_callback=stream_callback,
                        )

                    # In one step: a second one would wait behind every call already queued.
                    result, pictures = await loop.run_in_executor(
                        self.executor, lambda: take_pictures(run_callable())
                    )

                    # Ensure result is properly serialized to JSON
                    if isinstance(result, str):
                        # Try to parse as JSON to validate, if fails wrap it
                        try:
                            json.loads(result)
                            serialized = _compact_json_text(result)
                        except (json.JSONDecodeError, ValueError):
                            # Not valid JSON, wrap it
                            serialized = _dump({"result": result})
                    elif isinstance(result, (dict, list)):
                        serialized = _dump(result)
                    else:
                        # For other types, convert to JSON
                        serialized = _dump({"result": result})

                    # Guard against oversized responses that overflow LLM context
                    max_chars = MAX_RESPONSE_CHARS
                    if len(serialized) > max_chars:
                        serialized = _truncate_response(
                            result,
                            serialized,
                            max_chars,
                            persist_full_result=self.persist_oversized_results,
                        )
                    serialized = _sendable(serialized)
                    if pictures:
                        return with_pictures(serialized, pictures)
                    return serialized

                except Exception as e:
                    error_msg = f"Error executing {tool_name}: {str(e)}"
                    self.logger.error(
                        f"{tool_name} execution failed: {error_msg}", exc_info=True
                    )
                    return _dump({"error": error_msg, "error_type": type(e).__name__})

            # Set function metadata (use exposed_name for MCP registration)
            dynamic_tool_function.__name__ = exposed_name
            dynamic_tool_function.__signature__ = inspect.Signature(func_params)
            annotations = param_annotations.copy()
            annotations["return"] = str
            dynamic_tool_function.__annotations__ = annotations

            # Create detailed docstring for internal use, but use clean description for FastMCP
            param_docs = []
            for param_name, param_info in properties.items():
                param_desc = param_info.get("description", f"{param_name} parameter")
                param_type = param_info.get("type", "string")
                is_required = param_name in required_params
                required_text = "required" if is_required else "optional"
                param_docs.append(
                    f"    {param_name} ({param_type}, {required_text}): {param_desc}"
                )

            # Set a simple docstring for the function (internal use)
            dynamic_tool_function.__doc__ = f"""{description}

Returns:
    str: Tool execution result
"""

            # Get tool annotations (with defaults and overrides)
            annotations_dict = self._get_tool_annotations(tool_config)

            # Convert to MCP ToolAnnotations object
            from mcp.types import ToolAnnotations

            tool_annotations = ToolAnnotations(
                # The connectors directory requires a title on every tool, and
                # rejects a submission without one. Tools that set their own in
                # ``mcp_annotations`` keep it; the rest get their registered
                # name made readable, which beats shipping no title at all.
                title=annotations_dict.get("title")
                or _readable_tool_title(
                    tool_config.get("original_name") or tool_config.get("name", "")
                ),
                readOnlyHint=annotations_dict.get("readOnlyHint"),
                destructiveHint=annotations_dict.get("destructiveHint"),
            )

            if tool_config.get("mcp_schema_mode") == "passthrough":
                register_schema_passthrough_tool(
                    self,
                    name=exposed_name,
                    description=description,
                    parameters=parameters,
                    annotations=tool_annotations,
                    fn=dynamic_tool_function,
                )
            elif not self.strict_input_schemas:
                register_signature_tool(
                    self,
                    name=exposed_name,
                    description=description,
                    parameters=schema_parameters,
                    annotations=tool_annotations,
                    fn=dynamic_tool_function,
                )
            else:
                # Register with FastMCP using exposed_name for MCP, but tool
                # execution uses original tool_name.
                registered_tool = self.tool(
                    description=description, annotations=tool_annotations
                )(dynamic_tool_function)
                # FastMCP derives discovery metadata from the Python signature.
                # Preserve the reviewed provider contract verbatim so omitted
                # optional fields are not incorrectly advertised as nullable
                # and bounds/enums remain visible to TOU clients.
                # FunctionTool is a Pydantic model whose normal assignment path
                # re-normalizes the schema and reintroduces nullable/default
                # metadata. Bypass that normalization after construction; the
                # callable's strict signature remains the runtime validator.
                strict_parameters = copy.deepcopy(parameters)
                object.__setattr__(registered_tool, "parameters", strict_parameters)
                # FastMCP 3 stores a validated copy in its local provider.
                # Update that copy as well; get_tool()/tools/list read it.
                local_provider = getattr(self, "_local_provider", None)
                components = getattr(local_provider, "_components", {})
                stored_tools = [
                    component
                    for component in components.values()
                    if getattr(component, "name", None) == exposed_name
                    and hasattr(component, "parameters")
                ]
                for stored_tool in stored_tools:
                    object.__setattr__(
                        stored_tool,
                        "parameters",
                        copy.deepcopy(strict_parameters),
                    )

        except Exception as e:
            self.logger.error(f"Error creating MCP tool from config: {e}")
            self.logger.error(f"Error type: {type(e)}")
            import traceback

            self.logger.error(f"Traceback: {traceback.format_exc()}")
            self.logger.debug(f"Tool config: {tool_config}")
            # Don't raise - continue with other tools
            return


# Convenience function for quick server creation
def create_smcp_server(
    name: str = "SMCP Server",
    tool_categories: Optional[List[str]] = None,
    search_enabled: bool = True,
    **kwargs,
) -> SMCP:
    """Create a configured SMCP server instance.

    Convenience wrapper around ``SMCP(...)`` with sensible defaults.

    Args:
        name: Human-readable server name.
        tool_categories: ToolUniverse categories to load (None loads all).
        search_enabled: Enable AI-powered tool discovery.
        **kwargs: Additional SMCP / FastMCP configuration options.

    Returns:
        Configured SMCP server instance ready to run.
    """
    return SMCP(
        name=name,
        tool_categories=tool_categories,
        search_enabled=search_enabled,
        **kwargs,
    )
