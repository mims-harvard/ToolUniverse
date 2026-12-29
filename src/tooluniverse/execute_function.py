"""
ToolUniverse Function Execution Module

This module provides the core ToolUniverse class for managing and executing various scientific and data tools.
It supports loading tools from JSON configurations, organizing them by categories, validating function calls,
and executing tools with proper error handling and caching.

The module includes support for:

- GraphQL tools (OpenTarget, OpenTarget Genetics)
- RESTful API tools (Monarch, ChEMBL, PubChem, etc.)
- FDA drug labeling and adverse event tools
- Clinical trials tools
- Literature search tools (EuropePMC, Semantic Scholar, PubTator)
- Biological databases (HPA, Reactome, UniProt)
- MCP (Model Context Protocol) clients and auto-loaders
- Enrichment analysis tools
- Package management tools

Classes:
    ToolUniverse: Main class for tool management and execution

Constants:
    default_tool_files: Default mapping of tool categories to JSON file paths
    tool_type_mappings: Mapping of tool type strings to their implementation classes
"""

import asyncio
import contextlib
import copy
import inspect
import json
import re
import random
import string
import os
import time
import hashlib
import warnings
import threading
from pathlib import Path
from contextlib import nullcontext
from concurrent.futures import as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from .utils import (
    with_failure_status,
    evaluate_function_call,
    extract_function_call_json,
    function_call_problem,
    read_json_list,
)
from .remote_connections import global_env_file

# Shared with mcp_client_tool, which needs the same unwrapping at call time.
from .utils import concise_exception_message as _concise_exception_message
from .exceptions import (
    ToolError,
    ToolUnavailableError,
    ToolValidationError,
    ToolConfigError,
    ToolServerError,
)
from .base_tool import resolve_configured_operation, with_undeclared_warning
from .identifier_advice import with_identifier_advice
from .identifier_spelling import canonical_spelling
from .tool_registry import (
    auto_discover_tools,
    get_tool_registry,
    register_external_tool,
    get_tool_class_lazy,
    get_tool_errors,
    mark_tool_unavailable,
    usable_tool_configs,
)
from .logging_config import (
    get_logger,
    debug,
    info,
    warning,
    error,
    set_log_level,
)
from .cache.result_cache_manager import ResultCacheManager
from .output_hook import HookManager, HookProcessingError
from .catalog_file import CatalogFile
from .default_config import default_tool_files, get_default_hook_config
from .tool_record import copy_fields, pack_records, peek, snapshot
from .credentials import (
    ContextThreadPoolExecutor,
    credential_context,
    current_credentials,
    get_credential,
    has_credential_context,
    is_credential_name,
    process_credentials,
)
from .credential_instance_cache import CredentialInstanceCache, config_version

# Determine the directory where the current file is located
current_dir = os.path.dirname(os.path.abspath(__file__))

# Check if lazy loading is enabled (default: True for better performance)
_TRUTHY_VALUES = {"true", "1", "yes"}
LAZY_LOADING_ENABLED = (
    os.getenv("TOOLUNIVERSE_LAZY_LOADING", "true").lower() in _TRUTHY_VALUES
)


if LAZY_LOADING_ENABLED:
    # Use lazy auto-discovery by default (much faster)
    debug("Starting lazy tool auto-discovery...")
    tool_type_mappings = auto_discover_tools(lazy=True)
else:
    # Use full auto-discovery (slower but ensures all tools are immediately available)
    debug("Starting full tool auto-discovery...")
    tool_type_mappings = auto_discover_tools(lazy=False)

# Update the registry with any manually added tools
tool_type_mappings = get_tool_registry()

if LAZY_LOADING_ENABLED:
    debug(
        f"Lazy tool registry initialized with {len(tool_type_mappings)} immediately available tools"
    )
else:
    debug(f"Full tool registry initialized with {len(tool_type_mappings)} tools")

for _tool_name, _tool_class in sorted(tool_type_mappings.items()):
    debug(f"  - {_tool_name}: {_tool_class.__name__}")


@dataclass
class _BatchCacheInfo:
    namespace: str
    version: str
    cache_key: str


@dataclass
class _BatchJob:
    signature: str
    call: Dict[str, Any]
    function_name: str
    arguments: Dict[str, Any]
    indices: List[int] = field(default_factory=list)
    tool_instance: Any = None
    cache_info: Optional[_BatchCacheInfo] = None
    cache_key_composed: Optional[str] = None
    skip_execution: bool = False


def _accepted_types(schema: Any) -> set:
    """The JSON types a schema accepts, through unions; null is not counted."""
    if not isinstance(schema, dict):
        return set()
    declared = schema.get("type")
    types = set(declared) if isinstance(declared, list) else {declared}
    for key in ("anyOf", "oneOf"):
        for option in schema.get(key) or []:
            types |= _accepted_types(option)
    return types - {None, "null"}


class ToolCallable:
    """
    A callable wrapper for a tool that validates kwargs and calls run_one_function.

    This class provides the dynamic function interface for tools, allowing
    them to be called like regular Python functions with keyword arguments.
    """

    def __init__(self, engine: "ToolUniverse", tool_name: str):
        self.engine = engine
        self.tool_name = tool_name
        self.schema = engine.all_tool_dict[tool_name]["parameter"]
        self.__doc__ = engine.all_tool_dict[tool_name].get("description", tool_name)

    def __call__(
        self, *, stream_callback=None, use_cache=False, validate=True, **kwargs
    ):
        """
        Execute the tool with the provided keyword arguments.

        Context-aware execution - works in both sync and async contexts.

        In sync context:
            result = tu.tools.some_tool(param="value")  # Returns result directly

        In async context:
            result = await tu.tools.some_tool(param="value")  # Returns coroutine

        Args:
            stream_callback: Optional callback for streaming responses
            use_cache: Whether to use result caching
            validate: Whether to validate parameters against schema
            **kwargs: Tool-specific arguments

        Returns:
            Tool execution result (sync) or coroutine (async)
        """
        import asyncio

        function_call = {"name": self.tool_name, "arguments": kwargs}

        # Detect if we're in an async context
        try:
            asyncio.get_running_loop()
            # In async context - return coroutine
            return self._call_async(function_call, stream_callback, use_cache, validate)
        except RuntimeError:
            # Not in async context - execute synchronously
            return self._call_sync(function_call, stream_callback, use_cache, validate)

    def _call_sync(self, function_call, stream_callback, use_cache, validate):
        """Synchronous execution - handles both sync and async tools."""
        import asyncio

        # Check if tool is async
        function_name = function_call.get("name")
        tool_instance = (
            self.engine._get_tool_instance(function_name, cache=True)
            if function_name
            else None
        )

        if tool_instance and inspect.iscoroutinefunction(tool_instance.run):
            # Async tool in sync context - use asyncio.run()
            return asyncio.run(
                self.engine.run_one_function_async(
                    function_call,
                    stream_callback=stream_callback,
                    use_cache=use_cache,
                    validate=validate,
                )
            )
        else:
            # Sync tool - use regular execution
            return self.engine.run_one_function(
                function_call,
                stream_callback=stream_callback,
                use_cache=use_cache,
                validate=validate,
            )

    async def _call_async(self, function_call, stream_callback, use_cache, validate):
        """Asynchronous execution."""
        return await self.engine.run_one_function_async(
            function_call,
            stream_callback=stream_callback,
            use_cache=use_cache,
            validate=validate,
        )


class ToolNamespace:
    """
    Dynamic namespace for accessing tools as callable functions.

    This class provides the `tu.tools.tool_name(**kwargs)` interface,
    dynamically creating ToolCallable instances for each available tool.
    """

    def __init__(self, engine: "ToolUniverse"):
        self.engine = engine

    def __getattr__(self, name: str) -> ToolCallable:
        """Return a ToolCallable for the requested tool name."""
        if name in self.engine.all_tool_dict:
            return ToolCallable(self.engine, name)

        # Notebooks, inspect and others probe any object for optional attributes
        # such as ``_ipython_display_``. No tool name starts with an underscore.
        if name.startswith("_"):
            raise AttributeError(f"Tool '{name}' not found")

        # Attempt a targeted on-demand load for this tool name
        try:
            self.engine.load_tools(include_tools=[name])
        except Exception:
            # Ignore load errors here; we'll surface a clearer error below if still missing
            pass
        if name in self.engine.all_tool_dict:
            return ToolCallable(self.engine, name)

        # A tool disabled by default (e.g. the code executors, which run
        # caller-supplied code) is intentionally absent until its env var is set.
        opt_in_env = getattr(self.engine, "_excluded_opt_in_tools", {}).get(name)
        if opt_in_env:
            raise AttributeError(
                f"Tool '{name}' is disabled by default because it runs "
                f"caller-supplied code. Set {opt_in_env}=1 in the environment "
                f"before starting ToolUniverse to enable it."
            )

        # Build a helpful reason summary
        try:
            status = self.engine.get_lazy_loading_status()
            reason = (
                f"after targeted load; "
                f"lazy_loading_enabled={status.get('lazy_loading_enabled')}, "
                f"loaded_tools_count={status.get('loaded_tools_count')}, "
                f"immediately_available_tools={status.get('immediately_available_tools')}"
            )
        except Exception:
            reason = "after targeted load"

        raise AttributeError(f"Tool '{name}' not found ({reason})")

    def __len__(self) -> int:
        """Return the number of available tools."""
        return len(self.engine.all_tool_dict)

    def __iter__(self):
        """Iterate over tool names."""
        return iter(self.engine.all_tool_dict.keys())

    def __contains__(self, name: str) -> bool:
        """Check if a tool exists."""
        return name in self.engine.all_tool_dict

    def refresh(self):
        """Refresh tool discovery (re-discover MCP/remote tools)."""
        self.engine.refresh_tools()

    def eager_load(self, names: Optional[List[str]] = None):
        """Pre-instantiate tools to reduce first-call latency."""
        self.engine.eager_load_tools(names)


_read_json_list_as_shipped = read_json_list


def _reads_configs_as_shipped() -> bool:
    """Whether read_json_list here is still the function this package came with."""
    return read_json_list is _read_json_list_as_shipped


def _load_global_dotenv(workspace_dotenv, logger=None):
    """Load ~/.tooluniverse/.env as a global secrets store (override=False).

    Skipped when the workspace .env already IS the global file (avoids a
    redundant second load). Shell env and the workspace .env both win over
    the global file because override=False.
    """
    from pathlib import Path

    try:
        global_dotenv = Path.home() / ".tooluniverse" / ".env"
        if global_dotenv == Path(workspace_dotenv) or not global_dotenv.exists():
            return
    except (RuntimeError, OSError):  # no home folder, or not ours to read
        return
    try:
        from dotenv import load_dotenv as _load_dotenv

        _load_dotenv(global_dotenv, override=False)
        if logger:
            logger.debug(f"Loaded global .env: {global_dotenv}")
    except Exception as exc:  # noqa: BLE001
        if logger:
            logger.debug(f"Could not load global .env: {exc}")


def explain_remote_load_failure(
    config: dict[str, Any], detail: str, environ: dict[str, str] | None = None
) -> tuple[str, bool]:
    """Say why a connected remote server's tools did not load, and what fixes it.

    Returns (message, missing_key). missing_key is True only when the configured key is not
    set at all, which is the case a person fixes by saving one -- the caller words that
    message so the CLI offers the .tooluniverse/.env tip.

    Every failure used to read "is unavailable: <detail>. The connection was kept; start the
    server and call load_tools() again." Measured with a borrower who had joined someone's
    machine and then opened a new terminal: the detail was a 401 from the platform, buried in
    an httpx traceback string, and the advice to start the server was wrong twice over -- the
    server was running, and it was not theirs to start. The tool then reported "not found",
    and the CLI added "check tool name spelling". The actual cause, a key that was not set in
    that terminal, was never named.
    """
    env = os.environ if environ is None else environ
    label = config.get("connection_name") or config.get("name") or "remote server"
    # httpx's text is a URL, a status line and a link to MDN, repeated by the caller. The
    # person reading this needs only whether the platform answered, and with what.
    import re as _re

    status = _re.search(r"\b([45]\d\d)\b", detail)
    short = (
        f"the platform answered {status.group(1)}"
        if status
        else (detail.splitlines()[0][:160] if detail else "no answer")
    )
    auth_env = str(config.get("auth_env") or "")
    url = str(config.get("server_url") or "")
    lowered = detail.lower()

    if auth_env and not (env.get(auth_env) or "").strip():
        message = (
            f"Remote tools from '{label}' require API key {auth_env}, which is not set. "
            f"Save it once in {global_env_file()} as {auth_env}=<your key> so every "
            f"terminal has it, or export it in this one."
        )
        return message, True
    refused = bool(status and status.group(1) == "403") or "forbidden" in lowered
    if auth_env and refused and "/relay/" in url:
        # 403 from a shared machine's relay: the key was accepted and this account is no
        # longer allowed in. Measured: after the owner removed the borrower, and again after
        # the owner stopped sharing, this used to say the key "may have expired or been
        # revoked -- create a new API key". A new key gets the same 403; only the owner can
        # change it.
        message = (
            f"Remote tools from '{label}' could not load: the platform accepted your key but "
            f"refused access to this machine. Usually its owner stopped sharing it or removed "
            f"your account. Ask them for a new share code and run `tu connect <code>`, or "
            f"remove it with `tu disconnect {label}`."
        )
        return message, False
    # The status as parsed above, never a bare "401" in the text: the detail carries the relay
    # URL, whose random server id can contain those digits, and then any failure at all read
    # as a refused key.
    code = status.group(1) if status else ""
    if auth_env and (
        code in ("401", "403") or "unauthorized" in lowered or "forbidden" in lowered
    ):
        message = (
            f"Remote tools from '{label}' could not load: the platform rejected the key in "
            f"{auth_env}. It may have expired or been revoked -- create a new API key in "
            f"your account and save it in {global_env_file()}."
        )
        return message, False
    if "/relay/" in url and status and status.group(1) == "402":
        # Not an outage: the relay refuses with 402 when the owner's call limit is used up or
        # the sharing period they set has ended. "Will load again once its owner brings it back
        # online" sent people waiting for a machine that was online all along.
        if "expired" in lowered:
            message = (
                f"Remote tools from '{label}' could not load: the period its owner set for "
                f"sharing this machine has ended. Ask the owner to extend it."
            )
        elif "limit" in lowered:
            message = (
                f"Remote tools from '{label}' could not load: the tool run limit its owner set "
                f"for this machine is used up. Ask the owner to raise it."
            )
        else:
            message = (
                f"Remote tools from '{label}' could not load: the platform refused them (402). "
                f"Either the tool run limit the machine's owner set is used up, or the period "
                f"they set for sharing it has ended. Ask the owner to raise or extend it."
            )
        return message, False
    if "/relay/" in url:
        # A shared machine: the person loading it is a borrower, so "start the server" is
        # not something they can do.
        message = (
            f"Remote tools from '{label}' could not load: the machine that serves them is "
            f"not reachable right now ({short}). The connection is kept and will load "
            f"again once its owner brings it back online."
        )
        return message, False
    message = (
        f"Remote MCP server '{label}' is unavailable: {detail}. The connection was kept; "
        f"start the server and call load_tools() again."
    )
    return message, False


#: A service that keeps users' logins for them (for example a hosted ToolUniverse website) sets
#: this to tell its users where to add a missing login, instead of the Python-oriented
#: "pass credentials={...} or set an environment variable", which is wrong advice for a
#: scientist chatting with an AI app. ``{key}`` is the first missing key, ``{keys}`` all of them.
CREDENTIAL_HELP_ENV = "TOOLUNIVERSE_CREDENTIAL_HELP"


def _service_credential_help(missing):
    template = os.environ.get(CREDENTIAL_HELP_ENV, "").strip()
    if not template or not missing:
        return None
    try:
        return template.format(keys=", ".join(missing), key=missing[0])
    except (KeyError, IndexError, ValueError):
        return template


def describe_alternative_keys(missing, credentials_call):
    """How to supply one of several keys (any one is enough). Returns ``(sentence, next_steps)``."""
    help_text = _service_credential_help(missing)
    if help_text:
        return help_text, [help_text]
    return (
        "Provide one as a request credential or environment variable.",
        [
            f"Pass one of the missing keys in {credentials_call}(credentials={{...}})",
            "Or set one of them as a local environment variable",
            "Run `tu status` to check which API keys are configured",
        ],
    )


def describe_missing_keys(missing, credentials_call):
    """How to supply the named keys, and the steps that actually work.

    ``required_api_keys`` holds two different kinds of name. A provider
    credential can be passed per request, but a server URL or a data path is
    deployment configuration: ``_get_api_key`` reads those from the process
    environment on purpose, so a caller who passes one as a request credential
    is ignored. Telling everyone to "provide them as request credentials" sent
    that caller to retry the one route that cannot work for their key.

    Returns ``(sentence, next_steps)``.
    """
    scoped = [name for name in missing if is_credential_name(name)]
    process_only = [name for name in missing if not is_credential_name(name)]

    if not process_only:
        help_text = _service_credential_help(missing)
        if help_text:
            return help_text, [help_text]
        return (
            "Provide them as request credentials or environment variables.",
            [
                f"Pass the missing keys in {credentials_call}(credentials={{...}})",
                "Or set them as local environment variables",
            ],
        )
    only = ", ".join(process_only)
    if not scoped:
        return (
            f"Set them as environment variables: {only} "
            "names deployment configuration, which is read from the process "
            "environment and cannot be passed as a request credential.",
            [f"Set {only} in the environment of the process serving these tools"],
        )
    return (
        f"Provide {', '.join(scoped)} as request credentials or environment "
        f"variables, and {only} as environment variables only -- it names "
        "deployment configuration, which cannot be passed per request.",
        [
            f"Pass {', '.join(scoped)} in {credentials_call}(credentials={{...}})",
            f"Set {only} in the environment of the process serving these tools",
        ],
    )


@contextlib.contextmanager
def _exit_is_an_error():
    """Report sys.exit() inside a tool as that call's failure.

    SystemExit is not an Exception, so it passes every error handler and ends the
    server, with every other tool and everyone else's running calls.
    """
    try:
        yield
    except SystemExit as exc:
        said = f": {exc.code}" if isinstance(exc.code, str) else f" (code {exc.code})"
        raise RuntimeError(
            f"The tool called sys.exit() instead of returning a result{said}"
        ) from exc


class ToolUniverse:
    """
    A comprehensive tool management system for loading, organizing, and executing various scientific and data tools.

    The ToolUniverse class provides a centralized interface for managing different types of tools including
    GraphQL tools, RESTful APIs, MCP clients, and specialized scientific tools. It handles tool loading,
    filtering, caching, and execution.

    Attributes:
        all_tools (list): List of all loaded tool configurations
        all_tool_dict (dict): Dictionary mapping tool names to their configurations
        tool_category_dicts (dict): Dictionary organizing tools by category
        tool_files (dict): Dictionary mapping category names to their JSON file paths
        callable_functions (dict): Cache of instantiated tool objects
    """

    #: Serialises lazy tool initialisation (see ``_get_tool_instance``). Shared by
    #: every instance: overlapping model loads interfere process-wide, whichever
    #: instance starts them. Re-entrant because one tool's initialisation can
    #: initialise another.
    _tool_init_lock = threading.RLock()

    # Maximum tool name length for MCP compatibility
    # 50 chars for tool name + 14 chars for 'tooluniverse__' prefix = 64 chars (Claude's limit)
    MAX_TOOL_NAME_LENGTH = 45

    def __init__(
        self,
        tool_files=default_tool_files,
        keep_default_tools=True,
        log_level: str = None,
        hooks_enabled: bool = False,
        hook_config: dict = None,
        hook_type: str = None,
        enable_name_shortening: bool = False,
        profile: Optional[str] = None,
        workspace: Optional[str] = None,
        use_global: bool = False,
        load_workspace: bool = True,
        credential_instance_cache_size: Optional[int] = None,
        credential_instance_cache_ttl: Optional[float] = None,
    ):
        """
        Initialize the ToolUniverse with tool file configurations.

        Args:
            tool_files (dict, optional): Dictionary mapping category names to JSON file paths.
                                       Defaults to default_tool_files.
            keep_default_tools (bool, optional): Whether to keep default tools when custom
                                               tool_files are provided. Defaults to True.
            log_level (str, optional): Log level for this instance. Can be 'DEBUG', 'INFO',
                                     'WARNING', 'ERROR', 'CRITICAL'. If None, uses global setting.
            hooks_enabled (bool, optional): Whether to enable output hooks. Defaults to False.
            hook_config (dict, optional): Configuration for hooks. If None, uses default config.
            hook_type (str or list, optional): Simple hook type selection. Can be 'SummarizationHook',
                                             'FileSaveHook', or a list of both. Defaults to 'SummarizationHook'.
                                             If both hook_config and hook_type are provided, hook_config takes precedence.
            enable_name_shortening (bool, optional): Whether to enable automatic tool name shortening
                                                   for MCP compatibility. Defaults to False.
            profile (str, optional): URI of a Profile configuration to load automatically
                                   (e.g. ``"./my-profile.yaml"``, ``"hf:user/repo"``).
                                   Overrides the ``TOOLUNIVERSE_PROFILE`` environment variable.
                                   When provided, ``load_profile()`` is called after initialization.
            workspace (str, optional): Path to the local workspace directory for user-defined
                                       tools. Overrides the ``TOOLUNIVERSE_HOME`` environment
                                       variable and the default ``./.tooluniverse`` directory.
            use_global (bool, optional): When True, use the global ``~/.tooluniverse`` directory
                                         as the default workspace instead of ``./.tooluniverse``.
                                         Has no effect if ``workspace`` or ``TOOLUNIVERSE_HOME`` is set.
            load_workspace (bool, optional): When False, do not read workspace ``.env``,
                                            Profile, or user tools during initialization.
                                            Provider servers use this isolation mode so they
                                            expose only explicitly registered tools.
            credential_instance_cache_size (int, optional): Maximum request-credential-isolated
                tool instances retained per ToolUniverse object. Defaults to 256 or
                ``TOOLUNIVERSE_CREDENTIAL_INSTANCE_CACHE_SIZE``. Set to 0 to disable reuse.
            credential_instance_cache_ttl (float, optional): Idle expiration in seconds for
                request-credential-isolated tool instances. Defaults to 900 or
                ``TOOLUNIVERSE_CREDENTIAL_INSTANCE_CACHE_TTL``. Set to 0 to disable reuse.
        """
        # Set log level if specified
        if log_level is not None:
            set_log_level(log_level)

        # Get logger for this class
        self.logger = get_logger("ToolUniverse")

        # Initialize name mapper for shortening and alias support
        from .tool_name_utils import ToolNameMapper

        self.name_mapper = ToolNameMapper()
        self.enable_name_shortening = enable_name_shortening
        # The mapper only learns short->original for names it has shortened
        # itself. A client that received shortened names from a *different*
        # process calls back with names this mapper has never seen, so the
        # reverse index is primed from the registry on the first miss.
        self._name_mapper_primed = False
        self.load_workspace = load_workspace

        if enable_name_shortening:
            self.logger.debug("Name shortening enabled for MCP compatibility")
        else:
            self.logger.debug("Name mapper initialized for alias support only")

        # Initialize any necessary attributes here FIRST
        self.all_tools: List[Dict[str, Any]] = []
        self.all_tool_dict: Dict[str, Dict[str, Any]] = {}
        self.tool_category_dicts: Dict[str, List[Dict[str, Any]]] = {}
        # Maps tool name → missing required API key names (for better "not found" errors)
        self._excluded_api_key_tools: Dict[str, List[str]] = {}
        # Keep the corresponding configurations for discovery-only consumers such as
        # ``tu find``.  Gated tools must stay out of ``all_tool_dict`` so agents cannot
        # execute them, but dropping their metadata made real tools undiscoverable.
        self._excluded_api_key_tool_configs: Dict[str, Dict[str, Any]] = {}
        self._excluded_any_api_key_tools: Dict[str, List[str]] = {}
        # Maps tool name → the loaded record of a tool in either table above, so
        # that a request with the credentials can activate it without a reload.
        self._gated_tool_records: dict[str, dict[str, Any]] = {}
        # Maps tool name → the env var that enables it, for tools shipped with
        # "load_by_default": false (they run caller-supplied code; see #992).
        self._excluded_opt_in_tools: Dict[str, str] = {}
        self._credential_tool_load_lock = threading.RLock()
        self.tool_finder = None
        if tool_files is None:
            tool_files = default_tool_files
        elif keep_default_tools:
            merged = dict(default_tool_files)
            merged.update(tool_files)
            tool_files = merged
        self.tool_files = tool_files

        self.logger.debug("Tool files:")
        self.logger.debug(json.dumps(tool_files, indent=2))
        self.callable_functions = {}
        credential_cache_size = (
            int(os.getenv("TOOLUNIVERSE_CREDENTIAL_INSTANCE_CACHE_SIZE", "256"))
            if credential_instance_cache_size is None
            else credential_instance_cache_size
        )
        credential_cache_ttl = (
            float(os.getenv("TOOLUNIVERSE_CREDENTIAL_INSTANCE_CACHE_TTL", "900"))
            if credential_instance_cache_ttl is None
            else credential_instance_cache_ttl
        )
        self._credential_instance_cache = CredentialInstanceCache(
            max_size=credential_cache_size,
            idle_ttl_seconds=credential_cache_ttl,
        )

        # Refresh the global tool_type_mappings to include any tools registered during imports
        global tool_type_mappings
        tool_type_mappings = get_tool_registry()

        self.hooks_enabled = hooks_enabled
        self.hook_manager = None  # built below, once the workspace .env is read

        # Initialize caching configuration
        cache_enabled = (
            os.getenv("TOOLUNIVERSE_CACHE_ENABLED", "true").lower() in _TRUTHY_VALUES
        )
        persistence_enabled = (
            os.getenv("TOOLUNIVERSE_CACHE_PERSIST", "true").lower() in _TRUTHY_VALUES
        )
        memory_size = int(os.getenv("TOOLUNIVERSE_CACHE_MEMORY_SIZE", "256"))
        default_ttl_env = os.getenv("TOOLUNIVERSE_CACHE_DEFAULT_TTL")
        default_ttl = int(default_ttl_env) if default_ttl_env else None
        singleflight_enabled = (
            os.getenv("TOOLUNIVERSE_CACHE_SINGLEFLIGHT", "true").lower()
            in _TRUTHY_VALUES
        )

        configured_cache_path = os.getenv("TOOLUNIVERSE_CACHE_PATH")
        configured_cache_dir = os.getenv("TOOLUNIVERSE_CACHE_DIR")
        cache_path = configured_cache_path
        if not cache_path and persistence_enabled:
            base_dir = configured_cache_dir
            if not base_dir:
                try:
                    base_dir = os.path.join(str(Path.home()), ".tooluniverse")
                except RuntimeError:  # no HOME, and a user id without an account
                    base_dir = None
            # The cache manager makes the folder. A read-only home is common in
            # containers and hosted runners, so without a folder it continues with the
            # memory layer, and it warns if the user has asked for this path.
            if base_dir:
                cache_path = os.path.join(base_dir, "cache.sqlite")

        self.cache_manager = ResultCacheManager(
            memory_size=memory_size,
            persistent_path=cache_path if persistence_enabled else None,
            enabled=cache_enabled,
            persistence_enabled=persistence_enabled,
            singleflight=singleflight_enabled,
            default_ttl=default_ttl,
            warn_on_persistence_error=bool(
                configured_cache_path or configured_cache_dir
            ),
        )

        self._strict_validation = (
            os.getenv("TOOLUNIVERSE_STRICT_VALIDATION", "false").lower()
            in _TRUTHY_VALUES
        )

        # Lenient type coercion: auto-convert parameter types for better UX
        self.lenient_type_coercion = (
            os.getenv("TOOLUNIVERSE_COERCE_TYPES", "true").lower() in _TRUTHY_VALUES
        )

        # Initialize dynamic tools namespace
        self.tools = ToolNamespace(self)

        # Phase 5 & 6 – resolve workspace directory
        # Priority: workspace= param → TOOLUNIVERSE_HOME env → ./.tooluniverse (local)
        # Use ~/.tooluniverse when use_global=True and no explicit workspace is set.
        self._workspace_dir: Path = self._resolve_workspace(workspace, use_global)

        # Provider runtimes must not inherit a developer's local Profile, tools,
        # secrets, or saved consumer connections. Keep the path available for
        # APIs that inspect it, but skip all workspace I/O and auto-loading.
        if not self.load_workspace:
            self._workspace_profile_config = None
            self._start_hooks(hook_config, hook_type)
            return

        # Auto-load .env from workspace directory (secrets stay out of profile.yaml).
        # Existing env vars are never overwritten (shell / system env always wins).
        _ws_dotenv = self._workspace_dir / ".env"
        if _ws_dotenv.exists():
            try:
                from dotenv import load_dotenv as _load_dotenv

                _load_dotenv(_ws_dotenv, override=False)
                self.logger.debug(f"Loaded workspace .env: {_ws_dotenv}")
            except Exception as _exc:
                self.logger.debug(f"Could not load workspace .env: {_exc}")

        # Also load ~/.tooluniverse/.env so keys saved there are visible from
        # any workspace (global secrets store). Shell env / workspace .env win.
        _load_global_dotenv(_ws_dotenv, self.logger)

        # A summary hook needs a model key, which may be in one of these files
        self._start_hooks(hook_config, hook_type)

        # Seed workspace with default_profile.yaml on first use (if workspace dir exists
        # but has no profile.yaml). This gives the user a visible, editable starting point.
        _ws_profile_yaml = self._workspace_dir / "profile.yaml"
        if self._workspace_dir.exists() and not _ws_profile_yaml.exists():
            try:
                import shutil as _shutil

                _default = Path(__file__).parent / "data" / "default_profile.yaml"
                if _default.exists():
                    _shutil.copy2(_default, _ws_profile_yaml)
                    self.logger.info(
                        f"Created default profile.yaml in workspace: {_ws_profile_yaml}"
                    )
            except Exception as _exc:
                self.logger.debug(f"Could not seed default profile.yaml: {_exc}")

        # Read workspace profile.yaml (if present) as the base config for this workspace.
        # This config is used as base when --load merges on top, or auto-applied when no
        # explicit profile is specified.
        self._workspace_profile_config: Optional[dict] = None
        _ws_profile_yaml = self._workspace_dir / "profile.yaml"
        if _ws_profile_yaml.exists():
            try:
                import yaml as _yaml

                with open(_ws_profile_yaml, "r", encoding="utf-8") as _f:
                    self._workspace_profile_config = _yaml.safe_load(_f) or {}
            except Exception as _exc:
                self.logger.warning(f"Could not read {_ws_profile_yaml}: {_exc}")

        # Phase 5 – auto-load Profile
        # Priority: profile= param → TOOLUNIVERSE_PROFILE env var → workspace profile.yaml
        effective_profile = profile or os.getenv("TOOLUNIVERSE_PROFILE")
        if effective_profile:
            try:
                # load_profile() will merge workspace profile.yaml as base if present
                self.load_profile(effective_profile)
                self.logger.info(f"Auto-loaded Profile: {effective_profile}")
            except Exception as e:
                self.logger.warning(
                    f"Failed to auto-load Profile '{effective_profile}': {e}"
                )
        elif self._workspace_profile_config is not None:
            try:
                # No explicit profile given — auto-apply workspace profile.yaml directly
                self.load_profile(str(_ws_profile_yaml), _merge_workspace=False)
                self.logger.info(
                    f"Auto-loaded workspace profile.yaml: {_ws_profile_yaml}"
                )
            except Exception as e:
                self.logger.warning(f"Failed to auto-load workspace profile.yaml: {e}")

    def _start_hooks(self, hook_config, hook_type):
        """Build the hook manager the caller asked for, if any."""
        if not self.hooks_enabled:
            self.logger.debug("Output hooks disabled")
            return
        if hook_config is not None:
            # Use provided hook_config (takes precedence)
            self.logger.info("Using provided hook_config")
        elif hook_type is not None:
            # Use hook_type to generate simple configuration
            hook_config = self._create_hook_config_from_type(hook_type)
            self.logger.info(f"Using hook_type: {hook_type}")
        else:
            # Use default configuration with SummarizationHook
            hook_config = get_default_hook_config()
            self.logger.info("Using default hook configuration (SummarizationHook)")

        self.hook_manager = HookManager(hook_config, self)
        self.logger.info("Output hooks enabled")

    @staticmethod
    def _resolve_workspace(workspace: Optional[str], use_global: bool = False) -> Path:
        """
        Resolve the effective workspace directory.

        Priority order:

        1. ``workspace`` parameter (if provided) — directory is created if absent
        2. ``TOOLUNIVERSE_HOME`` environment variable — directory is created if absent
        3. ``~/.tooluniverse`` when ``use_global=True``
        4. ``./.tooluniverse`` (current directory, default local mode)

        The default directories (3 & 4) are NOT auto-created; if they do not exist
        no workspace tools are loaded and workspace profile.yaml is silently skipped.
        """
        if workspace:
            p = Path(workspace)
            if p.exists() and not p.is_dir():
                raise ValueError(f"Workspace path exists but is not a directory: {p}")
            p.mkdir(parents=True, exist_ok=True)
            return p
        env_home = os.getenv("TOOLUNIVERSE_HOME")
        if env_home:
            p = Path(env_home)
            if p.exists() and not p.is_dir():
                raise ValueError(
                    f"TOOLUNIVERSE_HOME path exists but is not a directory: {p}"
                )
            p.mkdir(parents=True, exist_ok=True)
            return p
        if use_global:
            try:
                p = Path.home() / ".tooluniverse"
                p.exists()  # raises if the home folder cannot be read
                return p
            except (RuntimeError, OSError):
                pass  # fall through to local default
        return Path.cwd() / ".tooluniverse"

    def register_custom_tool(
        self,
        tool_class,
        tool_name=None,
        tool_config=None,
        instantiate=False,
        tool_instance=None,
    ):
        """
        Register a custom tool class or instance at runtime.

        Args:
            tool_class: The tool class to register (required if tool_instance is None)
            tool_name (str, optional): Name to register under. Uses class name if None.
            tool_config (dict, optional): Tool configuration dictionary to add to all_tools
            instantiate (bool, optional): If True, immediately instantiate and cache the tool.
                                         Defaults to False for backward compatibility.
            tool_instance (optional): Pre-instantiated tool object. If provided, tool_class
                                     is inferred from the instance.

        Returns:
            str: The name the tool was registered under

        Examples:
            # Register tool class only (lazy instantiation)
            tu.register_custom_tool(MyTool, tool_config={...})

            # Register and immediately instantiate
            tu.register_custom_tool(MyTool, tool_config={...}, instantiate=True)

            # Register pre-instantiated tool
            instance = MyTool({...})
            tu.register_custom_tool(tool_class=MyTool, tool_instance=instance, tool_config={...})
        """
        # If tool_instance is provided, infer tool_class from it
        if tool_instance is not None:
            tool_class = tool_instance.__class__
        elif tool_class is None:
            raise ValueError("Either tool_class or tool_instance must be provided")

        name = tool_name or tool_class.__name__

        # Register the tool class to global registry
        register_external_tool(name, tool_class)

        # Update the global tool_type_mappings
        global tool_type_mappings
        tool_type_mappings = get_tool_registry()

        # Process tool_config if provided
        if tool_config:
            # Ensure the config has the correct type
            if "type" not in tool_config:
                tool_config["type"] = name

            # Add MCP annotations to tool config
            from .tool_defaults import add_annotations_to_tool_config

            add_annotations_to_tool_config(tool_config)

            tool_name_in_config = tool_config.get("name", name)
            # Deduplicate: if a tool with this name already exists, replace it in-place
            # rather than appending a duplicate entry
            existing_idx = next(
                (
                    i
                    for i, t in enumerate(self.all_tools)
                    if isinstance(t, dict) and t.get("name") == tool_name_in_config
                ),
                None,
            )
            if existing_idx is not None:
                self.logger.warning(
                    f"Custom tool '{tool_name_in_config}' already registered; replacing."
                )
                self.all_tools[existing_idx] = tool_config
            else:
                self.all_tools.append(tool_config)
            self.all_tool_dict[tool_name_in_config] = tool_config

            # Handle tool instantiation
            if tool_instance is not None:
                # Use provided instance
                self.callable_functions[tool_name_in_config] = tool_instance
                self.logger.debug(
                    f"Registered pre-instantiated tool '{tool_name_in_config}'"
                )
            elif instantiate:
                # Instantiate now
                try:
                    # Use the same logic as _get_or_initialize_tool (line 2318)
                    # Try to instantiate with tool_config parameter
                    try:
                        instance = tool_class(tool_config=tool_config)
                    except TypeError:
                        # If tool doesn't accept tool_config, try without parameters
                        instance = tool_class()

                    self.callable_functions[tool_name_in_config] = instance
                    self.logger.debug(
                        f"Instantiated and cached tool '{tool_name_in_config}'"
                    )
                except Exception as e:
                    self.logger.error(
                        f"Failed to instantiate tool '{tool_name_in_config}': {e}"
                    )
                    raise
            # else: lazy instantiation (existing behavior)

            # Add to category for proper organization
            category = tool_config.get("category", "custom")
            if category not in self.tool_category_dicts:
                self.tool_category_dicts[category] = []
            if tool_name_in_config not in self.tool_category_dicts[category]:
                self.tool_category_dicts[category].append(tool_name_in_config)

        if tool_config:
            self.logger.info(f"Custom tool '{name}' registered successfully!")
        else:
            self.logger.warning(
                f"Custom tool '{name}' class registered, but no tool_config was provided. "
                f"The tool will NOT appear in all_tool_dict and cannot be executed. "
                f"Pass tool_config={{...}} to make it fully runnable."
            )
        return name

    def force_full_discovery(self):
        """
        Force full tool discovery, importing all tool modules immediately.

        This can be useful when you need to ensure all tools are available
        immediately, bypassing lazy loading.

        Returns:
            dict: Updated tool registry with all discovered tools
        """
        global tool_type_mappings
        self.logger.info("Forcing full tool discovery...")

        tool_type_mappings = auto_discover_tools(lazy=False)
        self.logger.info(
            f"Full discovery complete. {len(tool_type_mappings)} tools available."
        )

        return tool_type_mappings

    def get_lazy_loading_status(self):
        """
        Get information about lazy loading status and available tools.

        Returns:
            dict: Dictionary with lazy loading status and tool counts
        """
        from .tool_registry import _discovery_completed, _lazy_registry

        return {
            "lazy_loading_enabled": LAZY_LOADING_ENABLED,
            "full_discovery_completed": _discovery_completed,
            "immediately_available_tools": len(tool_type_mappings),
            "lazy_mappings_available": len(_lazy_registry),
            "loaded_tools_count": (
                len(self.all_tools) if hasattr(self, "all_tools") else 0
            ),
        }

    def get_tool_types(self):
        """
        Get the types of tools available in the tool files.

        Returns:
            list: A list of tool type names (category keys).
        """
        return list(self.tool_files.keys())

    def _get_api_key(self, key_name: str):
        """Get an API key from the active request or the environment fallback."""
        if is_credential_name(key_name):
            return get_credential(key_name)
        # required_api_keys historically also contains server URLs, package flags, and other
        # deployment configuration. Those are not tenant secrets and remain process-scoped.
        return os.environ.get(key_name)

    def _check_api_key_requirements(self, tool_config):
        """
        Check if a tool's required API keys are available.
        Also supports optional_api_keys which enhance performance but don't block loading.

        Args:
            tool_config (dict): Tool configuration containing optional 'required_api_keys' and 'optional_api_keys' fields

        Returns:
            tuple: (bool, list) - (all_keys_available, missing_keys)
        """
        required_keys = tool_config.get("required_api_keys", [])
        optional_keys = tool_config.get("optional_api_keys", [])

        missing_keys = []

        # Check required keys (all must be available)
        for key in required_keys:
            if not self._get_api_key(key):
                missing_keys.append(key)

        # Check optional keys (log if missing, but don't block loading)
        # Optional keys enhance performance but tools still work without them
        if optional_keys:
            optional_available = any(self._get_api_key(key) for key in optional_keys)
            if not optional_available:
                tool_name = tool_config.get("name", "unknown")
                self.logger.debug(
                    f"Tool '{tool_name}': Optional API keys not set for better performance: {', '.join(optional_keys)}"
                )

        # Tool is valid if all required keys are available
        # Optional keys do NOT block loading
        all_valid = len(missing_keys) == 0

        return all_valid, missing_keys

    def _activate_credential_tool(self, function_name: str) -> None:
        """Load a previously gated tool when this request supplies its credentials.

        Tools are still skipped during the initial load for backward compatibility and to
        avoid constructing clients that require credentials in ``__init__``. A request-scoped
        credential can activate just the requested tool without changing process environment.
        Once loaded, execution-time checks keep later requests fail-closed.
        """
        if (
            function_name not in self._excluded_api_key_tools
            and function_name not in self._excluded_any_api_key_tools
        ):
            return

        with self._credential_tool_load_lock:
            missing_keys = self._excluded_api_key_tools.get(function_name)
            alternative_keys = self._excluded_any_api_key_tools.get(function_name)
            required_ready = bool(missing_keys) and all(
                self._get_api_key(key) for key in missing_keys
            )
            alternative_ready = bool(alternative_keys) and any(
                self._get_api_key(key) for key in alternative_keys
            )
            if not required_ready and not alternative_ready:
                return

            if function_name not in self.all_tool_dict:
                tool = self._gated_tool_records.get(function_name)
                if tool is None or tool.get("type") == "MCPAutoLoaderTool":
                    # Nothing was kept, or loading it means contacting its server.
                    self.load_tools(include_tools=[function_name], quiet=True)
                    if function_name not in self.all_tool_dict:
                        return
                elif self._gate_on_credentials(tool):
                    return
                else:
                    self.all_tools.append(tool)
                    self.refresh_tool_name_desc()

            # Only now: a request that finds no entry here expects the tool loaded.
            self._excluded_api_key_tools.pop(function_name, None)
            self._excluded_api_key_tool_configs.pop(function_name, None)
            self._excluded_any_api_key_tools.pop(function_name, None)
            self._gated_tool_records.pop(function_name, None)

    def _gate_on_credentials(self, tool: dict[str, Any]) -> list[str]:
        """Return the credentials a tool still lacks, and set it aside if there are any."""
        tool_name = tool.get("name", "")

        if "required_api_keys" in tool:
            all_keys_available, missing_keys = self._check_api_key_requirements(tool)
            if not all_keys_available:
                self._excluded_api_key_tools[tool_name] = list(missing_keys)
                self._excluded_api_key_tool_configs[tool_name] = copy.deepcopy(tool)
                self._gated_tool_records[tool_name] = tool
                self.logger.debug(
                    f"Skipping tool '{tool_name}' due to missing API keys: {', '.join(missing_keys)}"
                )
                return missing_keys

        if tool.get("type") == "AgenticTool":
            from .agentic_tool import AgenticTool

            if not AgenticTool.has_any_api_keys():
                self.logger.debug(
                    f"Skipping agentic tool '{tool_name}' due to missing LLM API keys"
                )
                # Each of these ungates the tool on its own, so each is
                # worth naming to someone who has none of them.
                # VLLM_SERVER_URL was missing here while the warning below
                # already offered it, and AZURE_OPENAI_API_KEY stands
                # for the Azure pair, whose endpoint is no use by itself.
                self._excluded_any_api_key_tools[tool_name] = [
                    "AZURE_OPENAI_API_KEY",
                    "OPENAI_API_KEY",
                    "OPENROUTER_API_KEY",
                    "TRUSTEDROUTER_API_KEY",
                    "GEMINI_API_KEY",
                    "VLLM_SERVER_URL",
                    "BEDROCK_REGION",
                ]
                self._gated_tool_records[tool_name] = tool
                return [
                    (
                        "LLM API keys (AZURE_OPENAI_API_KEY, OPENAI_API_KEY, "
                        "OPENROUTER_API_KEY, TRUSTEDROUTER_API_KEY, GEMINI_API_KEY, "
                        "VLLM_SERVER_URL, or BEDROCK_REGION)"
                    )
                ]

        return []

    def _missing_required_credentials(self, function_name: str) -> List[str]:
        """Return missing credentials for a loaded or initially gated tool."""
        tool_config = self.all_tool_dict.get(function_name)
        if tool_config is not None:
            return [
                key
                for key in tool_config.get("required_api_keys", [])
                if not self._get_api_key(key)
            ]
        gated = list(self._excluded_api_key_tools.get(function_name, []))
        # The list was taken when the tool was gated at load time, so it names
        # every required key. Reporting a key the caller has just supplied sends
        # them looking for a problem they already fixed, so only the ones still
        # unresolved are named -- unless that leaves nothing to report, in which
        # case the tool is unavailable for some other reason and the full list
        # is still the most useful thing to say.
        unresolved = [key for key in gated if not self._get_api_key(key)]
        return unresolved or gated

    def _missing_alternative_credentials(self, function_name: str) -> List[str]:
        """Return an any-of credential group when none of its choices is available."""
        alternatives = self._excluded_any_api_key_tools.get(function_name, [])
        if alternatives and not any(self._get_api_key(key) for key in alternatives):
            return list(alternatives)
        return []

    def generate_env_template(
        self, all_missing_keys, output_file: str = ".env.template"
    ):
        """Generate a template .env file with all required API keys (only writes if content changed)."""
        content = "# API Keys for ToolUniverse\n# Copy this file to .env and fill in your actual API keys\n\n"
        for key in sorted(all_missing_keys):
            content += f"{key}=your_api_key_here\n\n"

        try:
            try:
                with open(output_file, "r", encoding="utf-8") as f:
                    existing = f.read()
            except OSError:
                existing = None

            if existing == content:
                return  # no change — don't overwrite

            with open(output_file, "w", encoding="utf-8") as f:
                f.write(content)

            verb = "Updated" if existing is not None else "Generated"
            self.logger.info(
                f"{verb} API key template: {output_file}. Copy this file to .env and fill in your API keys"
            )
        except OSError as e:
            self.logger.warning(
                f"Could not generate {output_file} (likely read-only file system): {e}"
            )

    def _create_hook_config_from_type(self, hook_type):
        """
        Create hook configuration from simple hook_type parameter.

        Args:
            hook_type (str or list): Hook type(s) to enable. Can be 'SummarizationHook',
                                   'FileSaveHook', or a list of both.

        Returns:
            dict: Generated hook configuration
        """
        # Handle single hook type
        if isinstance(hook_type, str):
            hook_types = [hook_type]
        else:
            hook_types = hook_type

        # Validate hook types
        valid_types = ["SummarizationHook", "FileSaveHook"]
        for htype in hook_types:
            if htype not in valid_types:
                raise ValueError(
                    f"Invalid hook_type: {htype}. Valid types are: {valid_types}"
                )

        # Create hooks list
        hooks = []

        for htype in hook_types:
            if htype == "SummarizationHook":
                hooks.append(
                    {
                        "name": "summarization_hook",
                        "type": "SummarizationHook",
                        "enabled": True,
                        "conditions": {
                            "output_length": {"operator": ">", "threshold": 5000}
                        },
                        "hook_config": {
                            "chunk_size": 32000,
                            "focus_areas": "key_findings_and_results",
                            "max_summary_length": 3000,
                        },
                    }
                )
            elif htype == "FileSaveHook":
                hooks.append(
                    {
                        "name": "file_save_hook",
                        "type": "FileSaveHook",
                        "enabled": True,
                        "conditions": {
                            "output_length": {"operator": ">", "threshold": 1000}
                        },
                        "hook_config": {
                            "temp_dir": None,
                            "file_prefix": "tool_output",
                            "include_metadata": True,
                            "auto_cleanup": None,  # on, as temp_dir is not set
                            "cleanup_age_hours": 168,
                        },
                    }
                )

        return {"hooks": hooks}

    def load_tools(
        self,
        categories=None,
        tool_type=None,
        exclude_tools=None,
        exclude_categories=None,
        include_tools=None,
        tool_config_files=None,
        tools_file=None,
        include_tool_types=None,
        exclude_tool_types=None,
        python_files=None,
        quiet=True,
        clear_existing=None,
        _apply_profile_defaults=True,
    ):
        """
        Load tools into the instance, with optional filtering.

        Args:
            categories (list, optional): Tool category names to load. If None, all categories
                are loaded. Use ``list_categories()`` to see available names.
            tool_type (list, optional): Deprecated alias for ``categories``.
            exclude_tools (list, optional): Tool names to exclude. Supports glob patterns
                (e.g. ``["EuropePMC_*"]``).
            exclude_categories (list, optional): Category names to skip entirely.
            include_tools (list or str, optional): Only load these tools. Supports glob
                patterns (e.g. ``["EuropePMC_*", "ChEMBL_*"]``). Pass a file path string
                to read names from a text file (one per line).
            tool_config_files (dict, optional): Extra JSON config files to load.
                Format: ``{"category_name": "/path/to/config.json"}``.
            tools_file (str, optional): Deprecated. Pass a file path to ``include_tools``
                instead.
            python_files (list, optional): List of Python file paths (str or Path) to import
                as user tools. Each file should contain ``@register_tool``-decorated classes.
                Example: ``python_files=["/path/to/my_tool.py"]``.
            include_tool_types (list, optional): Only load tools whose ``type`` field is
                in this list (e.g. ``["RESTTool", "GraphQLTool"]``).
            exclude_tool_types (list, optional): Skip tools whose ``type`` field is in
                this list.
            quiet (bool, optional): Suppress missing-API-key warnings and
                ``.env.template`` generation. Default ``True``. Pass ``False``
                to see which keys are missing.
            clear_existing (bool, optional): Whether to drop the tools already
                loaded before loading this selection. ``True`` makes the call
                mean "load ONLY this" and ``False`` makes it mean "load this AS
                WELL". The default, ``None``, infers it the way this method
                always has -- clearing unless ``include_tools`` or ``tools_file``
                names tools -- which is ambiguous exactly when it matters, since
                one argument then carries both intents. Say which one you mean
                whenever something may already be loaded, and note that a
                workspace ``profile.yaml`` loads the catalogue at construction.

        When a Profile is active, omitted filter arguments inherit the Profile's
        ``tools`` settings.  This keeps a plain ``load_tools()`` reload consistent
        with the Profile that initialized the instance.  Explicit arguments still
        override the corresponding Profile defaults.

        Examples:
            # Load everything (default)
            tu.load_tools()

            # Load only two categories
            tu.load_tools(categories=["ChEMBL", "EuropePMC"])

            # Load tools by name with glob wildcards
            tu.load_tools(include_tools=["EuropePMC_*", "ChEMBL_get_molecule_*"])

            # Combine: exclude one category, exclude specific tools
            tu.load_tools(
                exclude_categories=["tool_finder"],
                exclude_tools=["EuropePMC_slow_tool"],
            )
        """
        # A Profile describes the tool universe for the lifetime of this instance,
        # not only for the first load.  Re-applying its omitted filter arguments
        # prevents a later, otherwise ordinary ``load_tools()`` call from silently
        # restoring tools that the Profile excluded.  ``load_profile()`` disables
        # this inheritance for its own load so a newly selected Profile cannot
        # inherit filters from the previous one.
        if _apply_profile_defaults:
            profile_tools = (getattr(self, "_current_profile_config", {}) or {}).get(
                "tools", {}
            )
            if categories is None and tool_type is None:
                profile_categories = profile_tools.get("categories")
                categories = profile_categories or None
            if exclude_tools is None:
                exclude_tools = profile_tools.get("exclude_tools", [])
            if exclude_categories is None:
                exclude_categories = profile_tools.get("exclude_categories", [])
            if include_tools is None and tools_file is None:
                # `or None`, not `[]`: an empty profile list means "the Profile
                # names no tools", which is the same as omitting the argument.
                # Leaving it as `[]` made it non-None, and the full-reload branch
                # below tests for None -- so every workspace profile.yaml (the
                # seeded default has `include_tools: []`) silently turned a later
                # `load_tools(categories=[...])` into an additive no-op.
                include_tools = profile_tools.get("include_tools") or None
            if include_tool_types is None:
                include_tool_types = profile_tools.get("include_tool_types", [])
            if exclude_tool_types is None:
                exclude_tool_types = profile_tools.get("exclude_tool_types", [])

        # --- backward-compat: tool_type → categories ---
        if tool_type is not None:
            warnings.warn(
                "load_tools(tool_type=...) is deprecated; use categories= instead.",
                DeprecationWarning,
                stacklevel=2,
            )
            if categories is None:
                categories = tool_type
        self.logger.debug(f"Number of tools before load tools: {len(self.all_tools)}")

        # Clear the tools already loaded, so that this call means "load only
        # this" rather than "load this as well". Which one a caller wanted used
        # to be INFERRED from `include_tools`, and one argument cannot carry two
        # intents: SMCP passes `include_tools=[]` on every load and depended on
        # the inference to skip the clear for its compact-mode additions, which
        # also made its filtered load inherit everything a workspace profile had
        # loaded at construction. `clear_existing` now says it outright, and the
        # inference is only the default for callers that do not.
        if clear_existing is None:
            clear_existing = include_tools is None and tools_file is None
        if clear_existing:
            self.all_tools = []
            self.all_tool_dict = {}
            self.tool_category_dicts = {}
            self._excluded_api_key_tools = {}
            self._excluded_api_key_tool_configs = {}
            self._excluded_any_api_key_tools = {}
            self._gated_tool_records = {}
            self._excluded_opt_in_tools = {}

        # Handle tools_file parameter (alternative to include_tools)
        if tools_file:
            include_tools = self._load_tool_names_from_file(tools_file)

        # Handle include_tools parameter
        if isinstance(include_tools, str):
            # If include_tools is a string, treat it as a file path
            include_tools = self._load_tool_names_from_file(include_tools)

        # Convert parameters to sets for efficient lookup
        exclude_tools_set = set(exclude_tools or [])
        exclude_categories_set = set(exclude_categories or [])
        include_tools_set = set(include_tools or []) if include_tools else None
        include_tool_types_set = (
            set(include_tool_types or []) if include_tool_types else None
        )
        exclude_tool_types_set = (
            set(exclude_tool_types or []) if exclude_tool_types else None
        )

        # Log operations
        if exclude_tools_set:
            self.logger.info(
                f"Excluding tools by name: {', '.join(list(exclude_tools_set)[:5])}{'...' if len(exclude_tools_set) > 5 else ''}"
            )
        if exclude_categories_set:
            self.logger.info(
                f"Excluding categories: {', '.join(exclude_categories_set)}"
            )
        if include_tools_set:
            self.logger.info(
                f"Including only specific tools: {len(include_tools_set)} tools specified"
            )
        if include_tool_types_set:
            self.logger.info(
                f"Including only tool types: {', '.join(include_tool_types_set)}"
            )
        if exclude_tool_types_set:
            self.logger.info(
                f"Excluding tool types: {', '.join(exclude_tool_types_set)}"
            )
        if tool_config_files:
            if not isinstance(tool_config_files, dict):
                raise TypeError(
                    f"tool_config_files must be a dict mapping category names to file paths, "
                    f"got {type(tool_config_files).__name__}. "
                    f'Example: tool_config_files={{"my_category": "/path/to/config.json"}}'
                )
            self.logger.info(
                f"Loading additional config files: {', '.join(tool_config_files.keys())}"
            )

        # Merge additional config files with existing tool_files
        all_tool_files = self.tool_files.copy()
        if tool_config_files:
            # Validate that additional config files exist
            for category, file_path in tool_config_files.items():
                if os.path.exists(file_path):
                    all_tool_files[category] = file_path
                    self.logger.debug(
                        f"Added config file for category '{category}': {file_path}"
                    )
                else:
                    self.logger.warning(
                        f"Config file for category '{category}' not found: {file_path}"
                    )

        # Determine which categories to process
        if categories is None:
            categories_to_load = [
                cat
                for cat in all_tool_files.keys()
                if cat not in exclude_categories_set
            ]
        else:
            if not isinstance(categories, list):
                raise TypeError(
                    f"categories must be a list of category name strings, got {type(categories).__name__}"
                )
            categories_to_load = [
                cat for cat in categories if cat not in exclude_categories_set
            ]

        # Track existing tools before loading new ones (for merge mode)
        # When include_tools is specified, we preserve previously loaded tools
        existing_tool_names = (
            {t.get("name") for t in self.all_tools if isinstance(t, dict)}
            if include_tools_set
            else None
        )

        # The packaged files are parsed once and kept in one prepared file. An
        # application that reads the configs in its own way gets exactly that.
        prepared = CatalogFile(all_tool_files) if _reads_configs_as_shipped() else None

        # Load tools from specified categories
        for each in categories_to_load:
            ready = prepared.read(each) if prepared else None
            if ready is not None:
                self.all_tools += ready
                self.tool_category_dicts[each] = ready
                self.logger.debug(f"Loaded {len(ready)} tools from category '{each}'")
            elif each in all_tool_files:
                try:
                    loaded_data = read_json_list(all_tool_files[each])

                    # Handle different data formats
                    if isinstance(loaded_data, dict):
                        # A single tool config dict — wrap in a list.
                        # (list(loaded_data.values()) would produce string "tools".)
                        loaded_tool_list = [loaded_data]
                        self.logger.debug(f"Single-dict JSON wrapped into list: 1 tool")
                    elif isinstance(loaded_data, list):
                        loaded_tool_list = loaded_data
                    else:
                        self.logger.warning(
                            f"Unexpected data format from {all_tool_files[each]}: {type(loaded_data)}"
                        )
                        continue

                    # Packaged files are checked by the tests, user files here.
                    if not str(all_tool_files[each]).startswith(current_dir + os.sep):
                        loaded_tool_list = usable_tool_configs(
                            loaded_tool_list, all_tool_files[each], self.logger
                        )

                    # Add MCP annotations to each tool config
                    from .tool_defaults import add_annotations_to_tool_config

                    for tool in loaded_tool_list:
                        if isinstance(tool, dict):
                            # Normalize 'tool_name' → 'name' for user-written configs
                            if "name" not in tool and "tool_name" in tool:
                                tool["name"] = tool.pop("tool_name")
                            # Set source_file and category for proper annotation derivation
                            if "source_file" not in tool:
                                tool["source_file"] = all_tool_files[each]
                            if "category" not in tool:
                                tool["category"] = each
                            add_annotations_to_tool_config(tool)
                    loaded_tool_list = pack_records(loaded_tool_list)
                    if prepared:
                        prepared.add(each, loaded_tool_list)

                    self.all_tools += loaded_tool_list
                    self.tool_category_dicts[each] = loaded_tool_list
                    self.logger.debug(
                        f"Loaded {len(loaded_tool_list)} tools from category '{each}'"
                    )
                except Exception as e:
                    # Optional tool files (FileNotFoundError) should not be treated as errors
                    error_msg = str(e)
                    if "No such file or directory" in error_msg or isinstance(
                        e, FileNotFoundError
                    ):
                        self.logger.debug(
                            f"Optional tool category '{each}' not found: {all_tool_files.get(each)}"
                        )
                    else:
                        # Real errors (parsing, permissions, etc.) should still be logged
                        self.logger.error(
                            f"Error loading tools from category '{each}' "
                            f"({all_tool_files[each]}): {e}"
                        )
            else:
                self.logger.warning(
                    f"Tool category '{each}' not found in available tool files"
                )
        if prepared:
            prepared.save()

        # Import user Python tools so their @register_tool decorators run,
        # then load all decorator configs (built-in + user) in one pass,
        # then load user JSON configs last so they take highest priority.
        workspace_python_files, json_files = self._get_user_tool_files()
        extra_python_files = []
        if python_files:
            from pathlib import Path

            for pf in python_files:
                p = Path(pf)
                if not p.exists():
                    self.logger.warning(f"python_files: file not found: {p}")
                else:
                    extra_python_files.append(p)
        all_python_files = workspace_python_files + extra_python_files
        if all_python_files:
            self._import_user_python_tools(all_python_files)

        self._load_auto_discovered_configs(
            category_filtered=categories is not None or bool(exclude_categories_set)
        )

        if json_files:
            self._load_user_json_configs(json_files)

        # Connections are explicit, local, and secret-free. Load them after
        # user configs so their generated proxy names are deterministic and
        # can be filtered by the normal include/exclude options below.
        self._load_connected_remote_tools()

        # Filter and deduplicate tools
        self._filter_and_deduplicate_tools(
            exclude_tools_set,
            include_tools_set,
            include_tool_types_set,
            exclude_tool_types_set,
            existing_tool_names,
            quiet=quiet,
        )

        # Process MCP Auto Loader tools
        self.logger.debug("Checking for MCP Auto Loader tools...")
        self._process_mcp_auto_loaders()

    def _load_connected_remote_tools(self):
        """Load tools selected with ``tu connect`` without contacting a registry."""
        if not self.load_workspace:
            return
        source = "connections.json"
        try:
            from .remote_connections import connection_configs, connections_path

            source = connections_path()
            configs = usable_tool_configs(connection_configs(), source, self.logger)
        except Exception as exc:
            self.logger.warning(
                f"Could not read remote tool connections from {source}: {exc}"
            )
            return

        existing = {
            item.get("name")
            for item in self.all_tools
            if isinstance(item, dict) and item.get("name")
        }
        for config in configs:
            if config.get("name") in existing:
                continue
            self.all_tools.append(config)
            existing.add(config.get("name"))

    def _load_tool_names_from_file(self, file_path):
        """
        Load tool names from a text file (one tool name per line).

        Args:
            file_path (str): Path to the text file containing tool names

        Returns:
            list: List of tool names loaded from the file
        """
        try:
            if not os.path.exists(file_path):
                self.logger.error(f"Tools file not found: {file_path}")
                return []

            with open(file_path, "r", encoding="utf-8") as f:
                tool_names = []
                for _line_num, line in enumerate(f, 1):
                    line = line.strip()
                    if line and not line.startswith(
                        "#"
                    ):  # Skip empty lines and comments
                        tool_names.append(line)

            self.logger.info(
                f"Loaded {len(tool_names)} tool names from file: {file_path}"
            )
            return tool_names

        except Exception as e:
            self.logger.error(f"Error loading tool names from file {file_path}: {e}")
            return []

    def _filter_and_deduplicate_tools(
        self,
        exclude_tools_set,
        include_tools_set,
        include_tool_types_set=None,
        exclude_tool_types_set=None,
        existing_tool_names=None,
        quiet=True,
    ):
        """
        Filter tools based on inclusion/exclusion criteria and remove duplicates.

        Args:
            exclude_tools_set (set): Set of tool names to exclude
            include_tools_set (set or None): Set of tool names to include (if None, include all)
            include_tool_types_set (set or None): Set of tool types to include (if None, include all)
            exclude_tool_types_set (set or None): Set of tool types to exclude (if None, exclude none)
            existing_tool_names (set or None): Set of tool names that were already loaded before this call.
                                               These tools will be preserved even if not in include_tools_set.
                                               Used for merge mode when loading specific tools.
        """
        tool_name_list = []
        dedup_all_tools = []
        # Maps tool name -> index in dedup_all_tools for O(1) last-seen-wins updates
        tool_name_to_idx: Dict[str, int] = {}
        all_missing_keys = set()
        duplicate_names = set()
        excluded_tools_count = 0
        included_tools_count = 0
        missing_included_tools = set()
        if not hasattr(self, "_excluded_opt_in_tools"):
            self._excluded_opt_in_tools = {}

        # If include_tools_set is specified, track which tools we found
        if include_tools_set:
            missing_included_tools = include_tools_set.copy()

        for each in self.all_tools:
            # Handle both dict and string entries
            if isinstance(each, dict):
                tool_name = each.get("name", "")
                tool_type = each.get("type", "Unknown")
            elif isinstance(each, str):
                self.logger.warning(f"Found string in all_tools: {each}")
                continue
            else:
                self.logger.warning(f"Unknown type in all_tools: {type(each)} - {each}")
                continue

            # Security opt-in gate (fail-closed). A tool config may set
            # "load_by_default": false to ship disabled -- used for the Python
            # executors, which run caller-supplied code (see #992). Such a tool
            # loads only when the operator sets its "opt_in_env" variable to a
            # truthy value in the process environment. include_tools does NOT
            # override this: the on-demand ``tu.tools.NAME()`` path loads a tool
            # by name via include_tools internally, so honoring it here would let
            # any call silently re-enable a disabled-by-default tool.
            if each.get("load_by_default") is False:
                opt_in_env = each.get("opt_in_env")
                enabled = (
                    bool(opt_in_env)
                    and os.getenv(opt_in_env, "").strip().lower() in _TRUTHY_VALUES
                )
                if not enabled:
                    self._excluded_opt_in_tools[tool_name] = opt_in_env
                    missing_included_tools.discard(tool_name)
                    self.logger.debug(
                        f"Skipping opt-in tool '{tool_name}': set {opt_in_env}=1 "
                        f"to enable (it runs caller-supplied code)"
                    )
                    continue
                self._excluded_opt_in_tools.pop(tool_name, None)

            # Check tool type inclusion/exclusion
            if include_tool_types_set and tool_type not in include_tool_types_set:
                self.logger.debug(
                    f"Excluding tool '{tool_name}' - type '{tool_type}' not in include list"
                )
                continue

            if exclude_tool_types_set and tool_type in exclude_tool_types_set:
                self.logger.debug(
                    f"Excluding tool '{tool_name}' - type '{tool_type}' is excluded"
                )
                continue

            # Preserve existing tools (merge mode)
            # If this tool was already loaded before this call, keep it regardless of filters
            if existing_tool_names and tool_name in existing_tool_names:
                # Skip excluded tools even if previously loaded
                if tool_name in exclude_tools_set:
                    excluded_tools_count += 1
                    self.logger.debug(
                        f"Excluding previously loaded tool by name: {tool_name}"
                    )
                    continue

                # Keep this existing tool (last-seen wins)
                if tool_name in tool_name_to_idx:
                    dedup_all_tools[tool_name_to_idx[tool_name]] = each
                    duplicate_names.add(tool_name)
                else:
                    tool_name_to_idx[tool_name] = len(dedup_all_tools)
                    tool_name_list.append(tool_name)
                    dedup_all_tools.append(each)
                # Mark as found so include_tools warnings are not falsely triggered
                missing_included_tools.discard(tool_name)
                continue

            # If include_tools_set is specified, only include tools in that set
            if include_tools_set:
                if tool_name not in include_tools_set:
                    continue
                else:
                    missing_included_tools.discard(tool_name)
                    included_tools_count += 1

            # Skip excluded tools
            if tool_name in exclude_tools_set:
                excluded_tools_count += 1
                self.logger.debug(f"Excluding tool by name: {tool_name}")
                continue

            # Check API key requirements
            missing_keys = self._gate_on_credentials(each)
            if missing_keys:
                all_missing_keys.update(missing_keys)
                continue
            if "required_api_keys" in each:
                # A partial reload after the operator supplied the key should not
                # leave stale discovery metadata saying that the tool is gated.
                self._excluded_api_key_tools.pop(tool_name, None)
                self._excluded_api_key_tool_configs.pop(tool_name, None)

            # Last-seen wins: user tools loaded after built-ins naturally override them
            if tool_name in tool_name_to_idx:
                dedup_all_tools[tool_name_to_idx[tool_name]] = each
                duplicate_names.add(tool_name)
            else:
                tool_name_to_idx[tool_name] = len(dedup_all_tools)
                tool_name_list.append(tool_name)
                dedup_all_tools.append(each)

        # Report statistics
        if duplicate_names:
            self.logger.debug(
                f"Duplicate tool names found and dropped: {', '.join(list(duplicate_names)[:5])}{'...' if len(duplicate_names) > 5 else ''}"
            )
        if excluded_tools_count > 0:
            self.logger.info(f"Excluded {excluded_tools_count} tools by name")
        if include_tools_set:
            self.logger.info(f"Included {included_tools_count} tools by name filter")
            if missing_included_tools:
                self.logger.warning(
                    f"Could not find {len(missing_included_tools)} requested tools: {', '.join(list(missing_included_tools)[:5])}{'...' if len(missing_included_tools) > 5 else ''}"
                )

        self.all_tools = dedup_all_tools
        self.refresh_tool_name_desc()

        info(f"Number of tools after load tools: {len(self.all_tools)}")

        # Generate template for missing API keys
        if len(all_missing_keys) > 0:
            # Feature-24B-02: allow suppression via TOOLUNIVERSE_QUIET=1 or quiet param
            # so repeated invocations don't spam the terminal with key warnings.
            import os as _os

            _env_quiet = _os.environ.get("TOOLUNIVERSE_QUIET", "")
            if not quiet and not _env_quiet:
                warning(
                    f"Some tools will not be loaded due to missing API keys: {', '.join(all_missing_keys)}"
                )
                self.generate_env_template(all_missing_keys)

    def _get_user_tool_files(self):
        """
        Return (python_files, json_files) from the configured workspace directory.

        ``self._workspace_dir`` is always set (defaults to ``./.tooluniverse`` for
        local mode, or ``~/.tooluniverse`` when ``use_global=True``).  If the
        directory does not exist, an empty list pair is returned.

        Supports two layout conventions:

        - Flat: ``*.py`` / ``*.json`` directly in the workspace root
        - Organised: ``tools/*.py`` and ``data/`` or ``configs/*.json``
        """
        python_files = []
        json_files = []

        if self._workspace_dir is not None:
            # Single configurable workspace
            search_roots = [self._workspace_dir]
        else:
            # Default: global then local .tooluniverse
            search_roots = []
            try:
                search_roots.append(Path.home() / ".tooluniverse")
            except RuntimeError:
                self.logger.debug(
                    "Could not determine home directory; skipping ~/.tooluniverse scan"
                )
            search_roots.append(Path.cwd() / ".tooluniverse")

        for base in search_roots:
            if not base.exists():
                continue
            # Imported here: most processes have no workspace folder.
            from .profile.loader import ProfileLoader

            # Read profile.yaml if present — log pack name, warn on missing env vars
            from .tool_registry import _read_profile_yaml

            _read_profile_yaml(base, context=f"workspace '{base}'")
            py_files, js_files = ProfileLoader.get_tool_files_from_dir(base)
            python_files.extend(py_files)
            json_files.extend(js_files)

        return python_files, json_files

    def _import_user_python_tools(self, python_files):
        """
        Import user Python tool files so their @register_tool decorators run.

        Uses spec_from_file_location so files do not need to live inside the
        tooluniverse package.  Each file is registered in sys.modules under a
        name derived from its path hash.  On subsequent calls, the file's mtime
        is compared to the cached value; if the file was edited, the module is
        reloaded so the changes take effect without a process restart.
        """
        import importlib.util
        import importlib
        import sys
        import hashlib

        if not hasattr(self, "_user_tool_mtimes"):
            self._user_tool_mtimes: dict = {}

        # importlib.reload() requires that the parent package exists in sys.modules.
        # Register a stub so reload works correctly when a second ToolUniverse
        # instance is created in the same process.
        if "_tooluniverse_user" not in sys.modules:
            import types

            stub = types.ModuleType("_tooluniverse_user")
            stub.__path__ = []  # marks it as a package
            sys.modules["_tooluniverse_user"] = stub

        for py_file in python_files:
            # Include a short path hash so files with the same stem but different
            # directories (e.g. flat vs organised layout) get distinct module names.
            path_hash = hashlib.md5(str(py_file.resolve()).encode()).hexdigest()[:6]
            module_name = f"_tooluniverse_user.{py_file.stem}_{path_hash}"
            try:
                current_mtime = py_file.stat().st_mtime
            except OSError as e:
                self.logger.warning(f"Failed to load user tool file {py_file}: {e}")
                continue

            if module_name in sys.modules:
                cached_mtime = self._user_tool_mtimes.get(module_name)
                if cached_mtime == current_mtime:
                    self.logger.debug(f"User tool file unchanged, skipping: {py_file}")
                    continue
                # File was edited — reload so the changes take effect.
                self.logger.info(f"User tool file changed, reloading: {py_file}")
                try:
                    importlib.reload(sys.modules[module_name])
                    self._user_tool_mtimes[module_name] = current_mtime
                except (Exception, SystemExit) as e:
                    self.logger.warning(
                        f"Failed to reload user tool file {py_file}: {type(e).__name__}: {e}"
                    )
                continue

            try:
                spec = importlib.util.spec_from_file_location(module_name, py_file)
                module = importlib.util.module_from_spec(spec)
                # Register before exec so the module is importable from inside itself
                # and so re-entrant calls don't reload it.
                sys.modules[module_name] = module
                spec.loader.exec_module(module)
                self._user_tool_mtimes[module_name] = current_mtime
                self.logger.info(f"Loaded user tool file: {py_file}")
            except (Exception, SystemExit) as e:
                # Remove broken module so a later fix-and-retry can reload it
                sys.modules.pop(module_name, None)
                self.logger.warning(
                    f"Failed to load user tool file {py_file}: {type(e).__name__}: {e}"
                )

    def _load_user_json_configs(self, json_files):
        """
        Load JSON tool configs from user directories and append to all_tools.

        Each file may contain a single config dict or a list of config dicts.
        Files named 'profile.yaml' / 'profile.json' are skipped (handled separately).
        """
        from .tool_defaults import add_annotations_to_tool_config

        for json_file in json_files:
            if json_file.stem in ("profile",):
                continue
            try:
                with open(json_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if json_file.name == "connections.json" and "connections" in data:
                    continue  # written by ``tu connect``, read on its own below
                for config in usable_tool_configs(data, json_file, self.logger):
                    if "source_file" not in config:
                        config["source_file"] = str(json_file)
                    add_annotations_to_tool_config(config)
                    self.all_tools.append(config)
                    self.logger.info(
                        f"Loaded user tool config '{config['name']}' from {json_file}"
                    )
            except Exception as e:
                self.logger.warning(f"Failed to load user config file {json_file}: {e}")

    def _load_tools_from_sources(self, loader, sources: list):
        """
        Phase 4: Load Python tool files and JSON configs from external Profile sources.

        Each entry in ``sources`` is a URI (local path, hf:user/repo, GitHub URL,
        or https:// file URL).  The URI is resolved to a local directory by
        ``ProfileLoader.resolve_to_local_dir()``, which handles downloading and
        caching automatically.  The directory is then scanned for tool files
        using ``ProfileLoader.get_tool_files_from_dir()``.

        Last-seen definition wins: sources are processed in order, so later
        entries override earlier ones for duplicate tool names.

        Args:
            loader: ``ProfileLoader`` instance (already has a cache dir).
            sources: List of URI strings from the Profile config's ``sources`` field.
        """
        from .profile.loader import ProfileLoader

        for source_uri in sources:
            if not isinstance(source_uri, str) or not source_uri.strip():
                continue
            try:
                local_dir = loader.resolve_to_local_dir(source_uri)
                python_files, json_files = ProfileLoader.get_tool_files_from_dir(
                    local_dir
                )
                if python_files:
                    self._import_user_python_tools(python_files)
                if json_files:
                    self._load_user_json_configs(json_files)
                self.logger.info(
                    f"Loaded source '{source_uri}': "
                    f"{len(python_files)} Python files, {len(json_files)} JSON configs"
                )
            except Exception as e:
                self.logger.warning(
                    f"Failed to load Profile source '{source_uri}': {e}"
                )

    def _load_auto_discovered_configs(self, category_filtered=False):
        """
        Load auto-discovered configs from the decorator registry and sub-package
        list registry.

        Configs registered via ``@register_tool(config=...)`` are loaded from
        the singleton-per-type config registry.  Configs registered by
        sub-package ``__init__.py`` files via ``register_tool_configs()`` are
        loaded from the flat list registry — this supports multiple tool
        instances per class (e.g. JLCSearch has 8 distinct configs).

        Every built-in decorator config also has an entry in its category's
        JSON file. When ``categories`` or ``exclude_categories`` narrows the
        load, that JSON decides, so the built-in decorator copies are skipped:
        the registry holds whichever modules happen to have been imported, and
        ``load_tools(categories=["opennih"])`` used to return GTEx tools
        whenever gtex_tool had been imported earlier in the process. Decorator
        configs from user or plugin modules have no category and still load.
        """
        from ._lazy_registry_static import STATIC_LAZY_REGISTRY
        from .tool_registry import (
            get_config_registry,
            get_list_config_registry,
            get_tool_registry,
        )

        tool_classes = get_tool_registry() if category_filtered else {}

        # Build a set of names already present so we never double-add
        existing_names = {t.get("name") for t in self.all_tools if isinstance(t, dict)}

        # 1. Decorator-registered configs (one per tool type)
        discovered_configs = get_config_registry()
        if discovered_configs:
            self.logger.debug(
                f"Loading {len(discovered_configs)} auto-discovered tool configs"
            )
            for _tool_type, config in discovered_configs.items():
                built_in_module = STATIC_LAZY_REGISTRY.get(_tool_type)
                if (
                    built_in_module
                    and getattr(tool_classes.get(_tool_type), "__module__", None)
                    == f"tooluniverse.{built_in_module}"
                ):
                    continue
                if "name" in config and config["name"] not in existing_names:
                    # Ensure the config has a "type" field so init_tool can find the class.
                    # Make a shallow copy to avoid mutating the shared registry dict.
                    if "type" not in config:
                        config = {**config, "type": _tool_type}
                    self.all_tools.append(config)
                    existing_names.add(config["name"])
                    self.logger.debug(f"Added auto-discovered config: {config['name']}")

        # 2. Sub-package list configs (multiple instances per tool type)
        subpkg_configs = get_list_config_registry()
        if subpkg_configs:
            self.logger.debug(f"Loading {len(subpkg_configs)} sub-package tool configs")
            for config in subpkg_configs:
                if "name" in config and config["name"] not in existing_names:
                    self.all_tools.append(config)
                    existing_names.add(config["name"])
                    self.logger.debug(f"Added sub-package config: {config['name']}")

    def _missing_tool_error(self, function_name: str) -> tuple[str, list[str]]:
        """Why a tool is absent, and what to do -- for every place that reports it missing.

        A tool from a connected remote server is only registered if that server loaded. When
        it did not, "not found -- check the spelling" sends someone hunting for a typo that is
        not there. Measured with a borrower in a new terminal: the load warning named the
        missing key correctly and the final error still said to check the spelling, because
        three separate places produce this error and only two had been taught the reason.

        A missing key is worded exactly like the existing "requires API key(s) not set"
        error, which the CLI recognises and answers with the .tooluniverse/.env tip.
        """
        for prefix, failure in getattr(self, "_failed_remote_connections", {}).items():
            if not prefix or not function_name.startswith(prefix):
                continue
            missing = failure.get("missing_env") or ""
            label = failure.get("label") or "remote server"
            if missing:
                return (
                    (
                        f"Tool '{function_name}' requires API key(s) not set: {missing}. "
                        f"It comes from your connection '{label}'; save {missing}=<your key> "
                        f"in {global_env_file()} so every terminal has it."
                    ),
                    [
                        f"Save {missing}=<your key> in {global_env_file()}",
                        "Run `tu connections` to see what this terminal is connected to",
                    ],
                )
            return (
                f"Tool '{function_name}' is not available. {failure.get('message', '')}",
                ["Run `tu connections` to see what this terminal is connected to"],
            )
        opt_in_env = getattr(self, "_excluded_opt_in_tools", {}).get(function_name)
        if opt_in_env:
            return (
                (
                    f"Tool '{function_name}' is disabled by default because it runs "
                    f"caller-supplied code. Set {opt_in_env}=1 in the environment "
                    f"before starting ToolUniverse to enable it."
                ),
                [f"Set {opt_in_env}=1 in the environment, then reload"],
            )
        return (
            f"Tool '{function_name}' not found even after loading tools",
            [
                "Check tool name spelling",
                "Verify tool is available in loaded categories",
            ],
        )

    # How often one failed connection may be tried again on demand.
    _REMOTE_RELOAD_INTERVAL = 30.0

    def _reload_failed_remote_connection(self, function_name: str) -> None:
        """Load once more the connection a missing tool belongs to.

        Connections load when the process starts. An assistant started while a borrowed
        machine was offline kept answering that its tools were unavailable after the machine
        came back, until the assistant itself was restarted -- although the message it gave
        said the connection "will load again once its owner brings it back online". Retried
        at most every 30 seconds per connection, and only when one of its tools is wanted.
        """
        if not function_name or function_name in self.all_tool_dict:
            return
        import time

        failures = getattr(self, "_failed_remote_connections", {})
        attempts = self.__dict__.setdefault("_remote_reload_attempts", {})
        for prefix in list(failures):
            if not function_name.startswith(prefix):
                continue
            now = time.monotonic()
            if now - attempts.get(prefix, float("-inf")) < self._REMOTE_RELOAD_INTERVAL:
                return
            attempts[prefix] = now
            self._process_mcp_auto_loaders(only_prefix=prefix)
            return

    # With the process's own keys: this can start inside a request (the first one, or one that
    # wants a tool whose server was offline), but every later caller shares what it registers.
    @process_credentials()
    def _process_mcp_auto_loaders(self, only_prefix: str | None = None):
        """
        Process any MCPAutoLoaderTool instances to automatically discover and register MCP tools.

        This method scans through all loaded tools for MCPAutoLoaderTool instances and runs their
        auto-discovery process to find and register MCP tools from configured servers. It handles
        async operations properly with cleanup and error handling.

        Side Effects:

            - May add new tools to the tool registry
            - Logs debug information about the discovery process
            - Updates tool counts after MCP registration
        """
        self.logger.debug("Starting _process_mcp_auto_loaders")
        if only_prefix is None:
            self._failed_remote_connections = {}
        else:
            # One connection again; the others' recorded failures stand.
            getattr(self, "_failed_remote_connections", {}).pop(only_prefix, None)
        import asyncio
        import warnings

        auto_loaders = []
        self.logger.debug(f"Checking {len(self.all_tools)} tools for MCPAutoLoaderTool")
        for tool_config in self.all_tools:
            if tool_config.get("type") == "MCPAutoLoaderTool" and (
                only_prefix is None or tool_config.get("tool_prefix") == only_prefix
            ):
                auto_loaders.append(tool_config)
                self.logger.debug(f"Found MCPAutoLoaderTool: {tool_config['name']}")

        if not auto_loaders:
            self.logger.debug("No MCP Auto Loader tools found")
            return

        info(f"Found {len(auto_loaders)} MCP Auto Loader tool(s), processing...")

        # Check if we're already in an event loop
        try:
            asyncio.get_running_loop()
            in_event_loop = True
            self.logger.debug("Already in an event loop, using async approach")
        except RuntimeError:
            in_event_loop = False
            self.logger.debug("No event loop running, will create new one")

        # Process each auto loader
        for loader_config in auto_loaders:
            self.logger.debug(f"Processing loader: {loader_config['name']}")
            try:
                # Validate required fields before creating instance
                if not loader_config.get("server_url"):
                    error_msg = f"MCPAutoLoaderTool '{loader_config['name']}' is missing required field 'server_url'"
                    self.logger.error(error_msg)
                    warning(error_msg)
                    continue

                # Create auto loader instance
                self.logger.debug("Creating auto loader instance...")
                auto_loader = get_tool_class_lazy("MCPAutoLoaderTool")(loader_config)
                self.logger.debug("Auto loader instance created")

                # Run auto-load process with proper session cleanup and timeout
                self.logger.debug("Starting auto-load process...")

                async def _run_auto_load(loader):
                    """Run auto-load with proper cleanup"""
                    try:
                        # Get timeout from loader config or use default (30 seconds)
                        timeout = loader_config.get("timeout", 30)
                        result = await asyncio.wait_for(
                            loader.auto_load_and_register(self), timeout=timeout
                        )
                        return result
                    except asyncio.TimeoutError:
                        error_msg = f"MCP Auto Loader '{loader_config['name']}' timed out after {timeout} seconds"
                        self.logger.warning(error_msg)
                        warning(error_msg)
                        return {
                            "discovered_count": 0,
                            "registered_count": 0,
                            "tools": [],
                            "registered_tools": [],
                            "error": "timeout",
                        }
                    finally:
                        # Ensure session cleanup
                        await loader._close_session()

                if in_event_loop:
                    # We're already in an event loop, so we can't use run_until_complete
                    # Instead, we'll skip MCP auto-loading for now and warn the user
                    warning(
                        f"Warning: Cannot process MCP Auto Loader '{loader_config['name']}' because we're already in an event loop."
                    )
                    self.logger.debug(
                        "This is a known limitation when SMCP is used within an async context."
                    )
                    self.logger.debug(
                        "MCP tools will need to be loaded manually or the server should be run outside of an async context."
                    )
                    continue
                else:
                    # No event loop, safe to create one
                    # Suppress ResourceWarnings during cleanup
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", ResourceWarning)

                        loop = asyncio.new_event_loop()
                        asyncio.set_event_loop(loop)
                        try:
                            self.logger.debug("Running auto_load_and_register...")
                            result = loop.run_until_complete(
                                _run_auto_load(auto_loader)
                            )
                            self.logger.debug(
                                f"Auto-load completed with result: {result}"
                            )

                            info(
                                f"MCP Auto Loader '{loader_config['name']}' processed:"
                            )
                            info(
                                f"  - Discovered: {result.get('discovered_count', 0)} tools"
                            )
                            info(
                                f"  - Registered: {result.get('registered_count', 0)} tools"
                            )

                            # Log detailed tool information without polluting stdio stdout.
                            if result.get("tools"):
                                info(
                                    f"  📋 Discovered MCP tools: {', '.join(result['tools'])}"
                                )

                            if result.get("registered_tools"):
                                info(
                                    f"  🔧 Registered tools in ToolUniverse: {', '.join(result['registered_tools'])}"
                                )
                                self.logger.debug(
                                    f"  - Tools: {', '.join(result['registered_tools'])}"
                                )

                        finally:
                            self.logger.debug("Closing async loop...")
                            # Clean up any remaining tasks
                            try:
                                pending = asyncio.all_tasks(loop)
                                for task in pending:
                                    task.cancel()
                                if pending:
                                    loop.run_until_complete(
                                        asyncio.gather(*pending, return_exceptions=True)
                                    )
                            except Exception:
                                pass  # Ignore cleanup errors
                            finally:
                                loop.close()
                            self.logger.debug("Async loop closed")

            except Exception as e:
                self.logger.debug("MCP auto-loader processing failed", exc_info=True)
                detail = _concise_exception_message(e)
                message, missing_key = explain_remote_load_failure(
                    loader_config, detail
                )
                # Remembered per tool prefix, so a call to one of this connection's tools
                # can say why it is missing instead of "not found -- check the spelling".
                prefix = loader_config.get("tool_prefix")
                if prefix:
                    self._failed_remote_connections[prefix] = {
                        "message": message,
                        "missing_env": str(loader_config.get("auth_env") or "")
                        if missing_key
                        else "",
                        "label": loader_config.get("connection_name")
                        or loader_config.get("name")
                        or "remote server",
                    }
                warning(message)

        # Update tool count after MCP registration
        self.logger.debug(
            f"Number of tools after MCP auto-loading: {len(self.all_tool_dict)}"
        )
        self.logger.debug("_process_mcp_auto_loaders completed")

    def list_built_in_tools(self, mode="config", scan_all=False):
        """
        List all built-in tool categories and their statistics with different modes.

        This method provides a comprehensive overview of all available tools in the ToolUniverse,
        organized by categories. It reads directly from the default tool files to gather statistics,
        so it works even before calling load_tools().

        Args:
            mode (str, optional): Organization mode for tools. Defaults to 'config'.
                - 'config': Organize by config file categories (original behavior)
                - 'type': Organize by tool types (implementation classes)
                - 'list_name': Return a list of all tool names
                - 'list_spec': Return a list of all tool specifications
            scan_all (bool, optional): Whether to scan all JSON files in data directory recursively.
                If True, scans all JSON files in data/ and its subdirectories.
                If False (default), uses predefined tool file mappings.

        Returns:
            dict or list:

                - For 'config' and 'type' modes: A dictionary containing tool statistics
                - For 'list_name' mode: A list of all tool names
                - For 'list_spec' mode: A list of all tool specifications

        Example:
            >>> tool_universe = ToolUniverse()
            >>> # Group by config file categories (predefined files only)
            >>> stats = tool_universe.list_built_in_tools(mode='config')
            >>> # Scan all JSON files in data directory recursively
            >>> stats = tool_universe.list_built_in_tools(mode='config', scan_all=True)
            >>> # Get all tool names from all JSON files
            >>> tool_names = tool_universe.list_built_in_tools(mode='list_name', scan_all=True)

        Note:

            - This method reads directly from tool files and works without calling load_tools()
            - Tools are deduplicated across categories, so the same tool won't be counted multiple times
            - The summary is automatically printed to console when this method is called (except for list_name and list_spec modes)
            - When scan_all=True, all JSON files in data/ and subdirectories are scanned
        """
        if mode not in ["config", "type", "list_name", "list_spec"]:
            # Handle invalid modes gracefully
            if mode is None:
                mode = "config"  # Default to config mode
            else:
                # For invalid string modes, return error info instead of raising
                return {
                    "status": "error",
                    "error": f"Invalid mode '{mode}'. Must be one of: 'config', 'type', 'list_name', 'list_spec'",
                }

        # For list_name and list_spec modes, we can return early with just the data
        if mode in ["list_name", "list_spec"]:
            all_tools = []
            all_tool_names = set()  # For deduplication across categories

            if scan_all:
                # Scan all JSON files in data directory recursively
                all_tools, all_tool_names = self._scan_all_json_files()
            else:
                # Use predefined tool files (original behavior)
                all_tools, all_tool_names = self._scan_predefined_files()

            # Deduplicate tools by name
            unique_tools = {}
            for tool in all_tools:
                if tool["name"] not in unique_tools:
                    unique_tools[tool["name"]] = tool

            if mode == "list_name":
                return sorted(list(unique_tools.keys()))
            elif mode == "list_spec":
                return list(unique_tools.values())

        # Original logic for config and type modes
        result = {
            "categories": {},
            "total_categories": 0,
            "total_tools": 0,
            "mode": mode,
            "summary": "",
        }

        if scan_all:
            # Scan all JSON files in data directory recursively
            all_tools, all_tool_names = self._scan_all_json_files()

            # For config mode with scan_all, organize by file names
            if mode == "config":
                file_tools_map = {}
                for tool in all_tools:
                    # Get the source file for this tool (we need to track this)
                    # For now, we'll organize by tool type as a fallback
                    tool_type = tool.get("type", "Unknown")
                    if tool_type not in file_tools_map:
                        file_tools_map[tool_type] = []
                    file_tools_map[tool_type].append(tool)

                for category, tools in file_tools_map.items():
                    result["categories"][category] = {"count": len(tools)}
        else:
            # Use predefined tool files (original behavior)
            all_tools, all_tool_names = self._scan_predefined_files()

            # Read tools from each category file
            for category, file_path in self.tool_files.items():
                try:
                    # Read the JSON file for this category
                    tools_in_category = read_json_list(file_path)

                    if mode == "config":
                        tool_names = [tool["name"] for tool in tools_in_category]
                        result["categories"][category] = {"count": len(tool_names)}

                except Exception as e:
                    warning(
                        f"Warning: Could not read tools from {category} ({file_path}): {e}"
                    )
                    if mode == "config":
                        result["categories"][category] = {"count": 0}

        # If mode is 'type', organize by tool types instead
        if mode == "type":
            # Deduplicate tools by name first
            unique_tools = {}
            for tool in all_tools:
                if tool["name"] not in unique_tools:
                    unique_tools[tool["name"]] = tool

            # Group by tool type
            type_groups = {}
            for tool in unique_tools.values():
                tool_type = tool.get("type", "Unknown")
                if tool_type not in type_groups:
                    type_groups[tool_type] = []
                type_groups[tool_type].append(tool["name"])

            # Build result for type mode
            for tool_type, tool_names in type_groups.items():
                result["categories"][tool_type] = {
                    "count": len(tool_names),
                    "tools": sorted(tool_names),
                }

        # Calculate totals
        result["total_categories"] = len(result["categories"])
        result["total_tools"] = len(all_tool_names)

        # Generate summary information
        mode_title = "Config File Categories" if mode == "config" else "Tool Types"
        summary_lines = [
            "=" * 60,
            f"🔧 ToolUniverse Built-in Tools Overview ({mode_title})",
            "=" * 60,
            f"📊 Total Categories: {result['total_categories']}",
            f"🛠️  Total Unique Tools: {result['total_tools']}",
            f"📋 Organization Mode: {mode}",
            "",
            f"📂 {mode_title} Breakdown:",
            "-" * 40,
        ]

        # Sort categories by tool count (descending) for better visualization
        sorted_categories = sorted(
            result["categories"].items(), key=lambda x: x[1]["count"], reverse=True
        )

        for category, category_info in sorted_categories:
            count = category_info["count"]
            # Add visual indicators for different tool counts
            if count >= 10:
                icon = "🟢"
            elif count >= 5:
                icon = "🟡"
            elif count >= 1:
                icon = "🟠"
            else:
                icon = "🔴"

            # Format category name to be more readable
            if mode == "config":
                display_name = category.replace("_", " ").title()
            else:
                display_name = category

            summary_lines.append(f"  {icon} {display_name:<35} {count:>3} tools")

            # For type mode, optionally show some tool examples
            if (
                mode == "type"
                and "tools" in category_info
                and len(category_info["tools"]) <= 5
            ):
                for tool_name in category_info["tools"]:
                    summary_lines.append(f"    └─ {tool_name}")
            elif (
                mode == "type"
                and "tools" in category_info
                and len(category_info["tools"]) > 5
            ):
                for tool_name in category_info["tools"][:3]:
                    summary_lines.append(f"    └─ {tool_name}")
                summary_lines.append(
                    f"    └─ ... and {len(category_info['tools']) - 3} more"
                )

        summary_lines.extend(
            ["-" * 40, "✅ Ready to use! Call load_tools() to initialize.", "=" * 60]
        )

        result["summary"] = "\n".join(summary_lines)

        # Print summary to console directly
        print(result["summary"])

        return result

    def _read_tools_from_file(self, file_path):
        """
        Read tools from a single JSON file with error handling.

        Args:
            file_path (str): Path to the JSON file

        Returns:
            list: List of tool configurations from the file
        """
        try:
            tools_in_file = read_json_list(file_path)

            # Handle different data formats
            if isinstance(tools_in_file, dict):
                # Convert dict of tools to list of tools
                tools_in_file = list(tools_in_file.values())
            elif not isinstance(tools_in_file, list):
                # Skip files that don't contain tool configurations
                return []

            # Validate tools have required fields
            valid_tools = []
            for tool in tools_in_file:
                # Validate that tool is a dict, has "name" field, and name is a string
                if isinstance(tool, dict) and "name" in tool:
                    name_value = tool["name"]
                    # Ensure name is a string (not a dict/object) - this filters out schema files
                    if isinstance(name_value, str):
                        valid_tools.append(tool)

            return valid_tools

        except Exception as e:
            warning(f"Warning: Could not read tools from {file_path}: {e}")
            return []

    def _scan_predefined_files(self):
        """
        Scan predefined tool files (original behavior).

        Returns:
            tuple: (all_tools, all_tool_names) where all_tools is a list of tool configs
                   and all_tool_names is a set of tool names for deduplication
        """
        all_tools = []
        all_tool_names = set()

        # Read tools from each category file
        for _category, file_path in self.tool_files.items():
            tools_in_category = self._read_tools_from_file(file_path)
            all_tools.extend(tools_in_category)
            # Only add string names to the set (filter out any non-string names as extra safety)
            tool_names = [
                tool["name"]
                for tool in tools_in_category
                if isinstance(tool.get("name"), str)
            ]
            all_tool_names.update(tool_names)

        # Also include remote tools
        try:
            remote_dir = os.path.join(current_dir, "data", "remote_tools")
            if os.path.isdir(remote_dir):
                for fname in os.listdir(remote_dir):
                    if not fname.lower().endswith(".json"):
                        continue
                    fpath = os.path.join(remote_dir, fname)
                    remote_tools = self._read_tools_from_file(fpath)
                    if remote_tools:
                        all_tools.extend(remote_tools)
                        # Only add string names to the set (filter out any non-string names as extra safety)
                        tool_names = [
                            tool["name"]
                            for tool in remote_tools
                            if isinstance(tool.get("name"), str)
                        ]
                        all_tool_names.update(tool_names)
        except Exception as e:
            warning(f"Warning: Failed to scan remote tools directory: {e}")

        return all_tools, all_tool_names

    def _scan_all_json_files(self):
        """
        Recursively scan all JSON files in the data directory and its subdirectories.

        Returns:
            tuple: (all_tools, all_tool_names) where all_tools is a list of tool configs
                   and all_tool_names is a set of tool names for deduplication
        """
        all_tools = []
        all_tool_names = set()

        # Get the data directory path
        data_dir = os.path.join(current_dir, "data")

        if not os.path.exists(data_dir):
            warning(f"Warning: Data directory not found: {data_dir}")
            return all_tools, all_tool_names

        # Recursively find all JSON files, excluding schema files
        json_files = []
        for root, _dirs, files in os.walk(data_dir):
            # Skip schemas directory (contains JSON schema definition files, not tool configs)
            if "schemas" in root:
                continue
            for file in files:
                if file.lower().endswith(".json"):
                    # Skip files with "schema" in the name
                    if "schema" in file.lower():
                        continue
                    json_files.append(os.path.join(root, file))

        self.logger.debug(f"Found {len(json_files)} JSON files to scan")

        # Read tools from each JSON file using the common method
        for json_file in json_files:
            tools_in_file = self._read_tools_from_file(json_file)
            if tools_in_file:
                all_tools.extend(tools_in_file)
                # Only add string names to the set (filter out any non-string names as extra safety)
                tool_names = [
                    tool["name"]
                    for tool in tools_in_file
                    if isinstance(tool.get("name"), str)
                ]
                all_tool_names.update(tool_names)
                self.logger.debug(f"Loaded {len(tools_in_file)} tools from {json_file}")

        self.logger.info(
            f"Scanned {len(json_files)} JSON files, found {len(all_tools)} tools"
        )
        return all_tools, all_tool_names

    def refresh_tool_name_desc(
        self,
        enable_full_desc=False,
        include_names=None,
        exclude_names=None,
        include_categories=None,
        exclude_categories=None,
    ):
        """
        Refresh the tool name and description mappings with optional filtering.

        This method rebuilds the internal tool dictionary and generates filtered lists of tool names
        and descriptions based on the provided filter criteria.

        Args:
            enable_full_desc (bool, optional): If True, includes full tool JSON as description.
                                             If False, uses "name: description" format. Defaults to False.
            include_names (list, optional): List of tool names to include.
            exclude_names (list, optional): List of tool names to exclude.
            include_categories (list, optional): List of categories to include.
            exclude_categories (list, optional): List of categories to exclude.

        Returns:
            tuple: A tuple containing (tool_name_list, tool_desc_list) after filtering.
        """
        # Rebuild all_tool_dict from scratch so it always mirrors all_tools exactly.
        # Without this clear, stale entries from a previous load_tools() call persist
        # when load_tools() is called with include_tools=[] (which skips the clear at
        # the top of load_tools()), causing excluded tools to remain in all_tool_dict
        # even after being correctly removed from all_tools.
        # Published only when complete: other requests read it meanwhile.
        all_tool_dict = {}
        tool_name_list = []
        tool_desc_list = []
        for tool in self.all_tools:
            # Use the stored original name if available (avoids re-shortening
            # an already-shortened name when this method is called multiple times)
            original_name = tool.get("original_name", tool["name"])

            # If shortening enabled, use shortened name as primary key
            if self.enable_name_shortening:
                shortened_name = self.name_mapper.get_shortened(
                    original_name, max_length=self.MAX_TOOL_NAME_LENGTH
                )
                tool["name"] = shortened_name  # Overwrite with shortened name
                tool["original_name"] = original_name  # Store original for reference
            else:
                shortened_name = original_name

            # Use shortened name throughout (it's now the primary identifier)
            tool_name_list.append(shortened_name)
            if enable_full_desc:
                tool_desc_list.append(json.dumps(snapshot(tool)))
            else:
                tool_desc_list.append(shortened_name + ": " + tool["description"])

            # Store with SHORTENED name as key (primary identifier)
            all_tool_dict[shortened_name] = tool

            # Register aliases with the name mapper for backward compatibility
            if "aliases" in tool and tool["aliases"]:
                for alias in tool["aliases"]:
                    self.name_mapper.add_alias(alias, shortened_name)

        self.all_tool_dict = all_tool_dict

        # Apply filtering if any filter argument is provided
        if any([include_names, exclude_names, include_categories, exclude_categories]):
            candidate_names = set(tool_name_list)
            if include_categories is not None:
                include_cat_set = set(include_categories)
                candidate_names = {
                    n
                    for n in candidate_names
                    if self.all_tool_dict.get(n, {}).get("category") in include_cat_set
                }
            if exclude_categories is not None:
                exclude_cat_set = set(exclude_categories)
                candidate_names -= {
                    n
                    for n in candidate_names
                    if self.all_tool_dict.get(n, {}).get("category") in exclude_cat_set
                }
            if include_names is not None:
                candidate_names &= set(include_names)
            if exclude_names is not None:
                candidate_names -= set(exclude_names)
            pairs = [
                (n, d)
                for n, d in zip(tool_name_list, tool_desc_list)
                if n in candidate_names
            ]
            tool_name_list = [n for n, _ in pairs]
            tool_desc_list = [d for _, d in pairs]

        self.logger.debug(
            f"Number of tools after refresh and filter: {len(tool_name_list)}"
        )

        return tool_name_list, tool_desc_list

    def prepare_one_tool_prompt(self, tool):
        """
        Prepare a single tool configuration for prompt usage by filtering to essential keys.

        Args:
            tool (dict): Tool configuration dictionary.

        Returns:
            dict: Tool configuration with only essential keys for prompting.
        """
        valid_keys = ["name", "description", "parameter", "required"]
        # Copy the four keys that survive rather than copying the whole config and
        # deleting the rest: the discarded keys (return_schema, test_examples,
        # settings and so on) are the larger part of a tool config, and this runs on
        # every tool the finders return.
        return copy_fields(tool, valid_keys)

    def prepare_tool_prompts(self, tool_list, mode="prompt", valid_keys=None):
        """
        Prepare a list of tool configurations for different usage modes.

        Args:
            tool_list (list): List of tool configuration dictionaries.
            mode (str): Preparation mode. Options:

                - 'prompt': Keep essential keys for prompting (name, description, parameter, required)
                - 'example': Keep extended keys for examples (name, description, parameter, required, query_schema, fields, label, type)
                - 'custom': Use custom valid_keys parameter
            valid_keys (list, optional): Custom list of keys to keep when mode='custom'.

        Returns:
            list: List of tool configurations with only specified keys.
        """
        if mode == "prompt":
            valid_keys = ["name", "description", "parameter", "required"]
        elif mode == "example":
            valid_keys = [
                "name",
                "description",
                "parameter",
                "required",
                "query_schema",
                "fields",
                "label",
                "type",
            ]
        elif mode == "custom":
            if valid_keys is None:
                raise ValueError("valid_keys must be provided when mode='custom'")
        else:
            raise ValueError(
                f"Invalid mode: {mode}. Must be 'prompt', 'example', or 'custom'"
            )

        # Copy only the keys that survive the filter. Deep-copying each tool and
        # then deleting most of its keys spends the bulk of the work on data that is
        # thrown away.
        return [copy_fields(tool, valid_keys) for tool in tool_list]

    def get_tool_specification_by_names(self, tool_names, format="default"):
        """
        Retrieve tool specifications by their names using tool_specification method.

        Args:
            tool_names (list): List of tool names to retrieve.
            format (str, optional): Output format. Options: 'default', 'openai'.
                                   If 'openai', returns OpenAI function calling format. Defaults to 'default'.

        Returns:
            list: List of tool specifications for the specified names.
                 Tools not found will be reported but not included in the result.
        """
        picked_tool_list = []
        for each_name in tool_names:
            tool_spec = self.tool_specification(each_name, format=format)
            if tool_spec:
                picked_tool_list.append(tool_spec)
        return picked_tool_list

    def get_one_tool_by_one_name(self, tool_name, return_prompt=True):
        """
        Retrieve a single tool specification by name, optionally prepared for prompting.

        This is a convenience method that calls get_one_tool_by_one_name.

        Args:
            tool_name (str): Name of the tool to retrieve.
            return_prompt (bool, optional): If True, returns tool prepared for prompting.
                                          If False, returns full tool configuration. Defaults to True.

        Returns:
            dict or None: Tool configuration if found, None otherwise.
        """
        warning(
            "The 'get_one_tool_by_one_name' method is deprecated and will be removed in a future version. "
            "Please use 'tool_specification' instead."
        )
        return self.tool_specification(tool_name, return_prompt=return_prompt)

    def _sanitize_schema_for_openai(self, schema):
        """Recursively sanitize a JSON Schema object for OpenAI function calling compatibility.

        Handles three categories of issues that cause OpenAI to reject schemas:

        1. **Legacy required flags** — ``required: True/False`` embedded on individual
           property schemas (not valid JSON Schema).  Collected and rebuilt as a proper
           top-level ``required`` array on the enclosing object schema.

        2. **Array type unions** — ``type: ["string", "null"]`` (JSON Schema draft-4
           shorthand).  OpenAI only accepts a single string for ``type``; this converts
           them to ``anyOf: [{"type": "string"}, {"type": "null"}]``.

        3. **``additionalProperties: True``** — OpenAI's validator rejects this value;
           the key is removed.

        Recurses into ``properties``, ``items``, and ``anyOf`` / ``oneOf`` / ``allOf``
        so that deeply-nested sub-schemas are also cleaned up.

        Args:
            schema (dict): A JSON Schema dict to sanitize (not mutated in place).

        Returns:
            dict: A new dict with all issues resolved.
        """
        if not isinstance(schema, dict):
            return schema

        schema = dict(schema)

        # ── Fix 1: array type unions → anyOf ─────────────────────────────────
        if isinstance(schema.get("type"), list):
            type_list = schema.pop("type")
            # Preserve items if present at this level (belongs to the array sub-schema)
            outer_items = schema.pop("items", None)
            any_of = []
            for t in type_list:
                sub: dict = {"type": t}
                if t == "array":
                    sub["items"] = outer_items if outer_items is not None else {}
                any_of.append(sub)
            # Merge with existing anyOf if already present
            existing_any = schema.pop("anyOf", [])
            schema["anyOf"] = existing_any + any_of

        # ── Fix 2: legacy required:bool flags on properties ──────────────────
        if "properties" in schema and isinstance(schema["properties"], dict):
            required_from_booleans = []
            new_props = {}
            for prop_name, prop_config in schema["properties"].items():
                if isinstance(prop_config, dict):
                    prop_config = dict(prop_config)
                    if prop_config.get("required") is True:
                        required_from_booleans.append(prop_name)
                    prop_config.pop("required", None)
                    new_props[prop_name] = self._sanitize_schema_for_openai(prop_config)
                else:
                    new_props[prop_name] = prop_config
            schema["properties"] = new_props

            existing_required = schema.get("required")
            if isinstance(existing_required, list):
                merged = list(set(existing_required + required_from_booleans))
                schema["required"] = merged
            elif required_from_booleans:
                schema["required"] = required_from_booleans
            elif "required" in schema and not isinstance(schema["required"], list):
                del schema["required"]

        # ── Fix 3: additionalProperties: True ────────────────────────────────
        if schema.get("additionalProperties") is True:
            del schema["additionalProperties"]

        # ── Recurse into items and combiners ─────────────────────────────────
        if "items" in schema and isinstance(schema["items"], dict):
            schema["items"] = self._sanitize_schema_for_openai(schema["items"])

        for combiner in ("anyOf", "oneOf", "allOf"):
            if combiner in schema and isinstance(schema[combiner], list):
                schema[combiner] = [
                    self._sanitize_schema_for_openai(s) if isinstance(s, dict) else s
                    for s in schema[combiner]
                ]

        # Final safety pass: remove any boolean required that survived
        if isinstance(schema.get("required"), bool):
            del schema["required"]

        return schema

    def tool_specification(self, tool_name, return_prompt=False, format="default"):
        """
        Retrieve a single tool configuration by name.

        Args:
            tool_name (str): Name of the tool to retrieve.
            return_prompt (bool, optional): If True, returns tool prepared for prompting.
                                          If False, returns full tool configuration. Defaults to False.
            format (str, optional): Output format. Options: 'default', 'openai'.
                                   If 'openai', returns OpenAI function calling format. Defaults to 'default'.

        Returns:
            dict or None: Tool configuration if found, None otherwise.
        """
        if tool_name not in self.all_tool_dict:
            # Fix-R3-05: a tool held back for a missing API key is not "not
            # found" -- the name is correct and the fix is to set a key, not to
            # re-check the spelling. `tu info <gated tool>` printed this
            # misleading warning immediately above the accurate API-key error.
            missing_keys = getattr(self, "_excluded_api_key_tools", {}).get(tool_name)
            if missing_keys:
                warning(
                    f"Tool {tool_name} is not loaded: requires API key(s) not set: "
                    f"{', '.join(missing_keys)}."
                )
            else:
                warning(f"Tool name {tool_name} not found in the loaded tools.")
            return None

        tool_config = self.all_tool_dict[tool_name]

        if return_prompt:
            return self.prepare_one_tool_prompt(tool_config)

        # Process parameter schema based on format.
        #
        # The only thing written here is a ``required`` flag on each property, so
        # only the dictionaries on the way to those flags are copied. Deep-copying
        # the whole configuration also copied the return schema, the test examples
        # and everything else, on every call, to change one key per property. The
        # remaining fields are shared with the loaded configuration, as they already
        # were on the path below that returns ``tool_config`` unchanged. Values that are
        # still packed are unpacked for the caller only, so that a search does not
        # leave the unpacked ones of every result behind.
        if format == "openai":
            parameter_schema = peek(tool_config, "parameter")
        else:
            answer = snapshot(tool_config)
            parameter_schema = answer.get("parameter")
        if isinstance(parameter_schema, dict):
            if format == "openai":
                # Recursively sanitize for OpenAI: removes legacy required:bool flags
                # from nested property schemas, rebuilds required arrays, and strips
                # additionalProperties:True which OpenAI rejects. The sanitizer
                # rebuilds every dictionary it touches, so it needs no copy.
                sanitized = self._sanitize_schema_for_openai(parameter_schema)
                return {
                    "name": tool_config["name"],
                    "description": tool_config["description"],
                    "parameters": sanitized,
                }

            properties = parameter_schema.get("properties")
            if properties is not None:
                required_properties = parameter_schema.get("required", [])
                # For default format: add required fields to properties
                processed_properties = {
                    prop_name: (
                        {**prop_config, "required": prop_name in required_properties}
                        if isinstance(prop_config, dict)
                        else prop_config
                    )
                    for prop_name, prop_config in properties.items()
                }
                answer["parameter"] = {
                    **parameter_schema,
                    "properties": processed_properties,
                }
                return answer

        if format == "openai":
            # Tool has no structured parameter schema — return a valid empty spec
            return {
                "name": tool_config["name"],
                "description": tool_config.get("description", ""),
                "parameters": {"type": "object", "properties": {}},
            }

        return tool_config

    def get_tool_type_by_name(self, tool_name):
        """
        Get the type of a tool by its name.

        Args:
            tool_name (str): Name of the tool.

        Returns:
            str: The type of the tool.

        Raises:
            KeyError: If the tool name is not found in loaded tools.
        """
        return self.all_tool_dict[tool_name]["type"]

    def call_id_gen(self):
        """
        Generate a random call ID for function calls.

        Returns:
            str: A random 9-character string composed of letters and digits.
        """
        return "".join(random.choices(string.ascii_letters + string.digits, k=9))

    def tool_to_str(self, tool_list):
        """
        Convert a list of tool configurations to a formatted string.

        Args:
            tool_list (list): List of tool configuration dictionaries.

        Returns:
            str: JSON-formatted string representation of the tools, with each tool
                 separated by double newlines.
        """
        return "\n\n".join(json.dumps(obj, indent=4) for obj in tool_list)

    def extract_function_call_json(
        self, lst, return_message=False, verbose=True, format="llama"
    ):
        """
        Extract function call JSON from input data.

        This method delegates to the utility function extract_function_call_json.

        Args:
            lst: Input data containing function call information.
            return_message (bool, optional): Whether to return message along with JSON. Defaults to False.
            verbose (bool, optional): Whether to enable verbose output. Defaults to True.
            format (str, optional): Format type for extraction. Defaults to 'llama'.

        Returns:
            dict or tuple: Function call JSON, optionally with message if return_message is True.
        """
        return extract_function_call_json(
            lst, return_message=return_message, verbose=verbose, format=format
        )

    def return_all_loaded_tools(self, copy_tools=True):
        """
        Return all loaded tools.

        Args:
            copy_tools (bool): When True (the default) return a deep copy, so callers
                cannot modify the live catalogue. Callers on a request path that only
                read the configurations should pass False: the deep copy walks every
                tool's parameter schema, which costs hundreds of milliseconds once the
                catalogue holds a few thousand tools, and it is paid again on every
                call.

        Returns:
            list: The loaded tool configurations. With ``copy_tools=False`` the list is
                a fresh list but the dictionaries in it are the live ones, so they must
                be treated as read-only.
        """
        if not copy_tools:
            return list(self.all_tools)
        return copy.deepcopy(self.all_tools)

    def _execute_function_call_list(
        self,
        function_calls: List[Dict[str, Any]],
        stream_callback=None,
        use_cache: bool = False,
        max_workers: Optional[int] = None,
    ) -> List[Any]:
        """Execute a list of function calls, optionally in parallel.

        Args:
            function_calls: Ordered list of function call dictionaries.
            stream_callback: Optional streaming callback.
            use_cache: Whether to enable cache lookups for each call.
            max_workers: Maximum parallel workers; values <=1 fall back to sequential execution.

        Returns:
            List of results aligned with ``function_calls`` order.
        """

        if not function_calls:
            return []

        if stream_callback is not None and max_workers and max_workers > 1:
            # Streaming multiple calls concurrently is ambiguous; fall back to sequential execution.
            self.logger.warning(
                "stream_callback is not supported with parallel batch execution; falling back to sequential mode"
            )
            max_workers = 1

        jobs = self._build_batch_jobs(function_calls)
        results: List[Any] = [None] * len(function_calls)

        jobs_to_run = self._prime_batch_cache(jobs, use_cache, results)
        if not jobs_to_run:
            return results

        self._execute_batch_jobs(
            jobs_to_run,
            results,
            stream_callback=stream_callback,
            use_cache=use_cache,
            max_workers=max_workers,
        )

        return results

    def _build_batch_jobs(
        self, function_calls: List[Dict[str, Any]]
    ) -> List[_BatchJob]:
        signature_to_job: Dict[str, _BatchJob] = {}
        jobs: List[_BatchJob] = []

        for idx, call in enumerate(function_calls):
            if function_call_problem(call):
                # run_one_function answers it with an error; nothing to look up or share.
                function_name, arguments = "", {}
                signature = f"malformed call {idx}"
            else:
                function_name = call.get("name", "")
                arguments = call.get("arguments", {})
                if not isinstance(arguments, dict):
                    arguments = {}
                signature = json.dumps(
                    {"name": function_name, "arguments": arguments}, sort_keys=True
                )

            job = signature_to_job.get(signature)
            if job is None:
                job = _BatchJob(
                    signature=signature,
                    call=call,
                    function_name=function_name,
                    arguments=arguments,
                )
                signature_to_job[signature] = job
                jobs.append(job)

            job.indices.append(idx)

        return jobs

    def _prime_batch_cache(
        self,
        jobs: List[_BatchJob],
        use_cache: bool,
        results: List[Any],
    ) -> List[_BatchJob]:
        if not (
            use_cache
            and not has_credential_context()
            and self.cache_manager is not None
            and self.cache_manager.enabled
        ):
            return jobs

        cache_requests: List[Dict[str, str]] = []
        for job in jobs:
            if not job.function_name:
                continue

            tool_instance = self._ensure_tool_instance(job)
            if (
                not tool_instance
                or not getattr(tool_instance, "supports_caching", lambda: False)()
            ):
                continue

            cache_key = tool_instance.get_cache_key(job.arguments or {})
            cache_info = _BatchCacheInfo(
                namespace=tool_instance.get_cache_namespace(),
                version=tool_instance.get_cache_version(),
                cache_key=cache_key,
            )
            job.cache_info = cache_info
            job.cache_key_composed = self.cache_manager.compose_key(
                cache_info.namespace, cache_info.version, cache_info.cache_key
            )
            cache_requests.append(
                {
                    "namespace": cache_info.namespace,
                    "version": cache_info.version,
                    "cache_key": cache_info.cache_key,
                }
            )

        if cache_requests:
            cache_hits = self.cache_manager.bulk_get(cache_requests)
            if cache_hits:
                for job in jobs:
                    if job.cache_key_composed and job.cache_key_composed in cache_hits:
                        cached_value = cache_hits[job.cache_key_composed]
                        if self._names_a_removed_file(cached_value):
                            continue
                        for idx in job.indices:
                            results[idx] = cached_value
                        job.skip_execution = True

        return [job for job in jobs if not job.skip_execution]

    def _execute_batch_jobs(
        self,
        jobs_to_run: List[_BatchJob],
        results: List[Any],
        *,
        stream_callback,
        use_cache: bool,
        max_workers: Optional[int],
    ) -> None:
        if not jobs_to_run:
            return

        tool_semaphores: Dict[str, Optional[threading.Semaphore]] = {}

        import asyncio

        def run_job(job: _BatchJob):
            semaphore = self._get_tool_semaphore(job, tool_semaphores)
            if semaphore:
                semaphore.acquire()
            try:
                # Check if tool is async
                tool_instance = self._ensure_tool_instance(job)
                if tool_instance and inspect.iscoroutinefunction(tool_instance.run):
                    # Async tool in sync context - use asyncio.run()
                    result = asyncio.run(
                        self.run_one_function_async(
                            job.call,
                            stream_callback=stream_callback,
                            use_cache=use_cache,
                        )
                    )
                else:
                    # Sync tool - use regular execution
                    result = self.run_one_function(
                        job.call,
                        stream_callback=stream_callback,
                        use_cache=use_cache,
                    )
            finally:
                if semaphore:
                    semaphore.release()

            for idx in job.indices:
                results[idx] = result

        if max_workers and max_workers > 1:
            with ContextThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = [executor.submit(run_job, job) for job in jobs_to_run]
                for future in as_completed(futures):
                    future.result()
        else:
            for job in jobs_to_run:
                run_job(job)

    def _ensure_tool_instance(self, job: _BatchJob):
        if job.tool_instance is None and job.function_name:
            job.tool_instance = self._get_tool_instance(job.function_name, cache=True)
        return job.tool_instance

    def _get_tool_semaphore(
        self,
        job: _BatchJob,
        tool_semaphores: Dict[str, Optional[threading.Semaphore]],
    ) -> Optional[threading.Semaphore]:
        if job.function_name not in tool_semaphores:
            tool_instance = self._ensure_tool_instance(job)
            limit = getattr(tool_instance, "get_batch_concurrency_limit", lambda: 0)()
            self.logger.debug("Batch concurrency for %s: %s", job.function_name, limit)
            if limit and limit > 0:
                tool_semaphores[job.function_name] = threading.Semaphore(limit)
            else:
                tool_semaphores[job.function_name] = None

        return tool_semaphores[job.function_name]

    def run(
        self,
        fcall_str,
        return_message=False,
        verbose=True,
        format="llama",
        stream_callback=None,
        use_cache: bool = False,
        max_workers: Optional[int] = None,
    ):
        """
        Context-aware execution - works in both sync and async contexts.

        In sync context:
            result = tu.run(...)  # Returns result directly (may block for async tools)

        In async context:
            result = await tu.run(...)  # Returns coroutine, non-blocking

        This method automatically detects the context and behaves appropriately.

        Args:
            fcall_str: Input string or data containing function call information.
            return_message (bool, optional): Whether to return formatted messages. Defaults to False.
            verbose (bool, optional): Whether to enable verbose output. Defaults to True.
            format (str, optional): Format type for parsing. Defaults to 'llama'.
            stream_callback: Optional callback for streaming responses.
            use_cache (bool, optional): Whether to use result caching. Defaults to False.
            max_workers (Optional[int]): Max workers for parallel batch execution (sync only).

        Returns:
            Result (sync) or coroutine (async) depending on context.
        """
        # Detect if we're in an async context
        import asyncio

        try:
            asyncio.get_running_loop()
            # We're in an async context - return coroutine
            return self._run_async(
                fcall_str,
                return_message=return_message,
                verbose=verbose,
                format=format,
                stream_callback=stream_callback,
                use_cache=use_cache,
            )
        except RuntimeError:
            # Not in async context - run synchronously
            return self._run_sync(
                fcall_str,
                return_message=return_message,
                verbose=verbose,
                format=format,
                stream_callback=stream_callback,
                use_cache=use_cache,
                max_workers=max_workers,
            )

    def _run_sync(
        self,
        fcall_str,
        return_message=False,
        verbose=True,
        format="llama",
        stream_callback=None,
        use_cache=False,
        max_workers=None,
    ):
        """
        Synchronous execution implementation (original run logic).

        For async tools, this will create an event loop if needed.
        """
        if return_message:
            function_call_json, message = self.extract_function_call_json(
                fcall_str, return_message=return_message, verbose=verbose, format=format
            )
        else:
            function_call_json = self.extract_function_call_json(
                fcall_str, return_message=return_message, verbose=verbose, format=format
            )
            message = ""

        if function_call_json is None:
            error("Not a function call")
            return None

        if isinstance(function_call_json, list):
            batch_results = self._execute_function_call_list(
                function_call_json,
                stream_callback=stream_callback,
                use_cache=use_cache,
                max_workers=max_workers,
            )
            if not return_message:
                return batch_results
            return self._format_batch_as_messages(
                batch_results, function_call_json, message
            )

        # Single execution - check if tool is async
        function_name = (
            ""
            if function_call_problem(function_call_json)
            else self._resolve_tool_name(function_call_json.get("name", ""))
        )
        tool_instance = (
            self._get_tool_instance(function_name, cache=True)
            if function_name
            else None
        )

        if tool_instance and inspect.iscoroutinefunction(tool_instance.run):
            self.logger.debug(f"Running async tool '{function_name}' in sync context")
            import asyncio

            try:
                asyncio.get_running_loop()
                raise RuntimeError(
                    f"Tool '{function_name}' is async. You're in an async context - use 'await tu.run(...)' instead."
                )
            except RuntimeError as e:
                if "no running event loop" not in str(e).lower():
                    raise
                return asyncio.run(
                    self.run_one_function_async(
                        function_call_json,
                        stream_callback=stream_callback,
                        use_cache=use_cache,
                    )
                )

        return self.run_one_function(
            function_call_json,
            stream_callback=stream_callback,
            use_cache=use_cache,
        )

    def _format_batch_as_messages(self, batch_results, function_call_json, message):
        """Format batch results as tool/assistant message dicts for return_message mode."""
        call_results = []
        for idx, call_result in enumerate(batch_results):
            call_id = self.call_id_gen()
            if isinstance(function_call_json[idx], dict):
                function_call_json[idx]["call_id"] = call_id
            call_results.append(
                {
                    "role": "tool",
                    "content": json.dumps({"content": call_result, "call_id": call_id}),
                }
            )
        return [
            {
                "role": "assistant",
                "content": message,
                "tool_calls": json.dumps(function_call_json),
            }
        ] + call_results

    async def _run_async(
        self,
        fcall_str,
        return_message=False,
        verbose=True,
        format="llama",
        stream_callback=None,
        use_cache=False,
    ):
        """
        Asynchronous execution implementation (non-blocking).

        Handles both sync and async tools in async context.
        """
        if return_message:
            function_call_json, message = self.extract_function_call_json(
                fcall_str, return_message=return_message, verbose=verbose, format=format
            )
        else:
            function_call_json = self.extract_function_call_json(
                fcall_str, return_message=return_message, verbose=verbose, format=format
            )
            message = ""

        if function_call_json is None:
            error("Not a function call")
            return None

        if isinstance(function_call_json, list):
            batch_results = await self._execute_function_call_list_async(
                function_call_json,
                stream_callback=stream_callback,
                use_cache=use_cache,
            )
            if not return_message:
                return batch_results
            return self._format_batch_as_messages(
                batch_results, function_call_json, message
            )

        return await self.run_one_function_async(
            function_call_json,
            stream_callback=stream_callback,
            use_cache=use_cache,
        )

    async def _execute_function_call_list_async(
        self,
        function_call_list,
        stream_callback=None,
        use_cache=False,
    ):
        """
        Execute multiple function calls asynchronously and in parallel.

        Uses return_exceptions=True so one failure does not abort others.
        """
        import asyncio

        tasks = [
            self.run_one_function_async(
                call,
                stream_callback=stream_callback,
                use_cache=use_cache,
            )
            for call in function_call_list
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        processed_results = []
        for idx, result in enumerate(results):
            if isinstance(result, Exception):
                function_name = function_call_list[idx].get("name", "unknown")
                arguments = function_call_list[idx].get("arguments", {})
                classified_error = self._classify_exception(
                    result, function_name, arguments
                )
                processed_results.append(
                    self._create_dual_format_error(classified_error)
                )
            else:
                processed_results.append(result)

        return processed_results

    def _resolve_tool_name(self, function_name: str) -> str:
        """
        Resolve tool name to its primary identifier.

        Uses the ToolNameMapper to handle:

        1. Aliases (e.g., old tool names) -> primary name
        2. Original names -> shortened names (if shortening enabled)
        3. Already primary names -> return as-is

        Args:
            function_name: Tool name (can be alias, original, or shortened)

        Returns:
            str: Resolved tool name (primary identifier in all_tool_dict)
        """
        if function_name:
            # Prime before resolving, not after. `resolve()` calls
            # `get_shortened(name)` on a miss, which caches a short name as its
            # own original; the real original then collides on priming and is
            # pushed to a `_2` suffix, so the round trip silently breaks for
            # exactly the names that need it.
            if function_name not in self.all_tool_dict:
                self._prime_name_mapper()
            # Let the mapper handle all resolution (aliases, original->short, etc.)
            resolved = self.name_mapper.resolve(
                function_name, max_length=self.MAX_TOOL_NAME_LENGTH
            )
            # Only return resolved name if it exists in all_tool_dict
            if resolved in self.all_tool_dict:
                return resolved
            # Shortened -> original. `resolve()` covers alias->primary and
            # original->short but never the reverse, and MCP clients only ever
            # see the shortened name, so calling back with it failed with
            # "not found even after loading tools" -- confirmed live for
            # OpenTargets_get_dise_phen_by_targ_ense (shortened form of
            # OpenTargets_get_diseases_phenotypes_by_target_ensembl).
            original = self._resolve_shortened_name(function_name)
            if original:
                return original
        return function_name

    def _prime_name_mapper(self) -> None:
        """Populate the mapper's short->original index from the registry.

        Idempotent and cheap (pure string work, once per instance). Skipped
        entirely until a lookup actually misses.
        """
        if self._name_mapper_primed:
            return
        for name in list(self.all_tool_dict.keys()):
            self.name_mapper.get_shortened(name, self.MAX_TOOL_NAME_LENGTH)
        self._name_mapper_primed = True

    def _resolve_shortened_name(self, function_name: str) -> str | None:
        """Map a shortened tool name back to the registered name, or None.

        Collision suffixes (`_2`, `_3`) are assigned in registry iteration
        order, so a colliding pair could in principle resolve to the other
        member. Names that do not collide -- the overwhelming majority -- round
        trip exactly, and the alternative is the current total failure.
        """
        self._prime_name_mapper()
        original = self.name_mapper.get_original(function_name)
        if original != function_name and original in self.all_tool_dict:
            return original
        return None

    def run_one_function(
        self,
        function_call_json,
        stream_callback=None,
        use_cache=False,
        validate=True,
        credentials=None,
    ):
        """
        Execute a single function call.

        This method validates the function call, initializes the tool if necessary,
        and executes it with the provided arguments. If hooks are enabled, it also
        applies output hooks to process the result.

        Args:
            function_call_json (dict): Dictionary containing function name and arguments.
            stream_callback (callable, optional): Callback for streaming responses.
            use_cache (bool, optional): Whether to use result caching. Defaults to False.
            validate (bool, optional): Whether to validate parameters against schema. Defaults to True.
            credentials (mapping, optional): Request-scoped credentials. Values remain hidden from
                tool schemas/arguments and are restored after this call.

        Returns:
            str or dict: Result from the tool execution, or error message if validation fails.
        """
        if credentials is not None:
            with credential_context(credentials):
                return self.run_one_function(
                    function_call_json,
                    stream_callback=stream_callback,
                    use_cache=use_cache,
                    validate=validate,
                )

        problem = function_call_problem(function_call_json)
        if problem:
            return self._create_dual_format_error(ToolValidationError(problem))

        function_name = function_call_json.get("name", "")
        arguments = function_call_json.get("arguments", {})

        # A tool gated during process startup can be activated by this request's credentials.
        self._activate_credential_tool(function_name)
        # A connected machine that was offline when this process started may be back.
        self._reload_failed_remote_connection(function_name)

        # Resolve original names to shortened names (all_tool_dict uses shortened as keys)
        function_name = self._resolve_tool_name(function_name)

        # Handle malformed queries gracefully
        if not function_name:
            return self._create_dual_format_error(
                ToolValidationError("Missing or empty function name")
            )

        if not isinstance(arguments, dict):
            return self._create_dual_format_error(
                ToolValidationError(
                    f"Arguments must be a dictionary, got {type(arguments).__name__}"
                )
            )

        missing_credentials = self._missing_required_credentials(function_name)
        if missing_credentials:
            how, steps = describe_missing_keys(missing_credentials, "run_one_function")
            return self._create_dual_format_error(
                ToolUnavailableError(
                    f"Tool '{function_name}' requires API key(s): "
                    f"{', '.join(missing_credentials)}. {how}",
                    retriable=False,
                    next_steps=steps,
                )
            )

        alternative_credentials = self._missing_alternative_credentials(function_name)
        if alternative_credentials:
            how, steps = describe_alternative_keys(
                alternative_credentials, "run_one_function"
            )
            return self._create_dual_format_error(
                ToolUnavailableError(
                    f"Tool '{function_name}' requires at least one API key: "
                    f"{', '.join(alternative_credentials)}. {how}",
                    retriable=False,
                    # Without explicit steps, ToolUnavailableError's network-flavoured
                    # defaults ("Check network connection", "Verify service status")
                    # answer a missing LLM key.
                    next_steps=steps,
                )
            )

        tool_instance = None
        cache_namespace = None
        cache_version = None
        cache_key = None
        composed_cache_key = None
        cache_guard = nullcontext()

        # Credential-scoped results must never be reused by another tenant. Disable result caching
        # rather than putting secret material into a cache key.
        cache_enabled = (
            use_cache
            and not has_credential_context()
            and self.cache_manager is not None
            and self.cache_manager.enabled
        )

        if cache_enabled:
            tool_instance = self._get_tool_instance(function_name, cache=True)
            if (
                tool_instance
                and getattr(tool_instance, "supports_caching", lambda: False)()
            ):
                cache_namespace = tool_instance.get_cache_namespace()
                cache_version = tool_instance.get_cache_version()
                cache_key = self._make_cache_key(
                    function_name, arguments, tool_instance
                )
                composed_cache_key = self.cache_manager.compose_key(
                    cache_namespace, cache_version, cache_key
                )
                cached_value = self.cache_manager.get(
                    namespace=cache_namespace,
                    version=cache_version,
                    cache_key=cache_key,
                )
                if self._is_usable_cached(cached_value):
                    self.logger.debug(f"Cache hit for {function_name}")
                    return cached_value
                cache_guard = self.cache_manager.singleflight_guard(composed_cache_key)
            else:
                cache_enabled = False

        with cache_guard:
            if cache_enabled:
                cached_value = self.cache_manager.get(
                    namespace=cache_namespace,
                    version=cache_version,
                    cache_key=cache_key,
                )
                if self._is_usable_cached(cached_value):
                    self.logger.debug(
                        f"Cache hit for {function_name} (after singleflight wait)"
                    )
                    return cached_value

            # Coerce types if lenient coercion is enabled
            if self.lenient_type_coercion:
                arguments = self._coerce_arguments_to_schema(function_name, arguments)
                # Update the original dict so coerced arguments are used
                function_call_json["arguments"] = arguments

            arguments = self._strip_omitted_none_arguments(function_name, arguments)
            self._apply_operation_default(function_name, arguments)
            function_call_json["arguments"] = arguments

            # Validate parameters if requested
            if validate:
                validation_error = self._validate_parameters(function_name, arguments)
                if validation_error:
                    return self._create_dual_format_error(validation_error)
            else:
                # When validate=False, perform lightweight checks:
                # 1. Verify tool exists in all_tool_dict
                # 2. No parameter validation (for performance)
                if function_name not in self.all_tool_dict:
                    return self._create_dual_format_error(
                        ToolValidationError(
                            f"Tool '{function_name}' not found",
                            details={"tool_name": function_name},
                        )
                    )

            # Execute the tool
            tool_arguments = arguments
            try:
                if tool_instance is None:
                    tool_instance = self._get_tool_instance(
                        function_name, cache=not has_credential_context()
                    )

                if tool_instance:
                    result, tool_arguments = self._execute_tool_with_stream(
                        tool_instance, arguments, stream_callback, use_cache, validate
                    )
                else:
                    # Try to auto-load tools if dictionary is empty
                    if not self._auto_load_tools_if_empty(function_name):
                        error_msg = "Failed to auto-load tools"
                        return self._create_dual_format_error(
                            ToolUnavailableError(
                                error_msg,
                                next_steps=[
                                    "Manually run tu.load_tools()",
                                    "Check tool configuration",
                                ],
                            )
                        )

                    # Try to get the tool instance again after loading
                    tool_instance = self._get_tool_instance(
                        function_name, cache=not has_credential_context()
                    )
                    if tool_instance:
                        result, tool_arguments = self._execute_tool_with_stream(
                            tool_instance,
                            arguments,
                            stream_callback,
                            use_cache,
                            validate,
                        )
                    else:
                        _missing_keys = self._excluded_api_key_tools.get(function_name)
                        missing_steps = [
                            "Check tool name spelling",
                            "Verify tool is available in loaded categories",
                        ]
                        if _missing_keys:
                            error_msg = (
                                f"Tool '{function_name}' requires API key(s) not set: "
                                f"{', '.join(_missing_keys)}. "
                                "Set them as environment variables and retry."
                            )
                        else:
                            error_msg, missing_steps = self._missing_tool_error(
                                function_name
                            )
                        return self._create_dual_format_error(
                            ToolUnavailableError(
                                error_msg,
                                retriable=False,
                                next_steps=missing_steps,
                            )
                        )
            except Exception as e:
                # Classify and return structured error
                classified_error = self._classify_exception(e, function_name, arguments)
                return self._create_dual_format_error(classified_error)

            result = with_failure_status(
                with_identifier_advice(
                    self.all_tool_dict.get(function_name), tool_arguments, result
                )
            )
            result = with_undeclared_warning(
                self.all_tool_dict.get(function_name),
                tool_arguments,
                result,
                function_name,
            )

            # Apply output hooks if enabled
            if self.hook_manager:
                result = self._apply_output_hooks(
                    result, function_name, tool_arguments, tool_instance
                )

            # Cache result if enabled
            if (
                cache_enabled
                and tool_instance
                and getattr(tool_instance, "supports_caching", lambda: False)()
                and not self._is_error_result(result)
            ):
                if cache_key is None:
                    cache_key = self._make_cache_key(
                        function_name, arguments, tool_instance
                    )
                if cache_namespace is None:
                    cache_namespace = tool_instance.get_cache_namespace()
                if cache_version is None:
                    cache_version = tool_instance.get_cache_version()
                ttl = tool_instance.get_cache_ttl(result)
                self.cache_manager.set(
                    namespace=cache_namespace,
                    version=cache_version,
                    cache_key=cache_key,
                    value=result,
                    ttl=ttl,
                )

            return result

    async def run_one_function_async(
        self,
        function_call_json,
        stream_callback=None,
        use_cache=False,
        validate=True,
        credentials=None,
    ):
        """
        Async version of run_one_function.

        Execute a single function call asynchronously (non-blocking).
        Handles both sync and async tools intelligently.
        """
        if credentials is not None:
            with credential_context(credentials):
                return await self.run_one_function_async(
                    function_call_json,
                    stream_callback=stream_callback,
                    use_cache=use_cache,
                    validate=validate,
                )

        problem = function_call_problem(function_call_json)
        if problem:
            return self._create_dual_format_error(ToolValidationError(problem))

        function_name = function_call_json.get("name", "")
        arguments = function_call_json.get("arguments", {})

        self._activate_credential_tool(function_name)

        # Resolve original names to shortened names
        function_name = self._resolve_tool_name(function_name)

        # Handle malformed queries gracefully
        if not function_name:
            return self._create_dual_format_error(
                ToolValidationError("Missing or empty function name")
            )

        if not isinstance(arguments, dict):
            return self._create_dual_format_error(
                ToolValidationError(
                    f"Arguments must be a dictionary, got {type(arguments).__name__}"
                )
            )

        missing_credentials = self._missing_required_credentials(function_name)
        if missing_credentials:
            how, steps = describe_missing_keys(
                missing_credentials, "run_one_function_async"
            )
            return self._create_dual_format_error(
                ToolUnavailableError(
                    f"Tool '{function_name}' requires API key(s): "
                    f"{', '.join(missing_credentials)}. {how}",
                    retriable=False,
                    next_steps=steps,
                )
            )
        alternative_credentials = self._missing_alternative_credentials(function_name)
        if alternative_credentials:
            how, steps = describe_alternative_keys(
                alternative_credentials, "run_one_function"
            )
            return self._create_dual_format_error(
                ToolUnavailableError(
                    f"Tool '{function_name}' requires at least one API key: "
                    f"{', '.join(alternative_credentials)}. {how}",
                    retriable=False,
                    # Without explicit steps, ToolUnavailableError's network-flavoured
                    # defaults ("Check network connection", "Verify service status")
                    # answer a missing LLM key.
                    next_steps=steps,
                )
            )

        tool_instance = None
        cache_namespace = None
        cache_version = None
        cache_key = None

        cache_enabled = (
            use_cache
            and not has_credential_context()
            and self.cache_manager is not None
            and self.cache_manager.enabled
        )

        if cache_enabled:
            tool_instance = self._get_tool_instance(function_name, cache=True)
            if (
                tool_instance
                and getattr(tool_instance, "supports_caching", lambda: False)()
            ):
                cache_namespace = tool_instance.get_cache_namespace()
                cache_version = tool_instance.get_cache_version()
                cache_key = self._make_cache_key(
                    function_name, arguments, tool_instance
                )
                cached_value = self.cache_manager.get(
                    namespace=cache_namespace,
                    version=cache_version,
                    cache_key=cache_key,
                )
                if self._is_usable_cached(cached_value):
                    self.logger.debug(f"Cache hit for {function_name}")
                    return cached_value
            else:
                cache_enabled = False

        # Note: cache_guard (singleflight) is not async-compatible, skipping for now
        # In async context, multiple concurrent calls will execute independently

        # Coerce types if lenient coercion is enabled
        if self.lenient_type_coercion:
            arguments = self._coerce_arguments_to_schema(function_name, arguments)
            function_call_json["arguments"] = arguments

        arguments = self._strip_omitted_none_arguments(function_name, arguments)
        self._apply_operation_default(function_name, arguments)
        function_call_json["arguments"] = arguments

        # Validate parameters if requested
        if validate:
            validation_error = self._validate_parameters(function_name, arguments)
            if validation_error:
                return self._create_dual_format_error(validation_error)
        else:
            if function_name not in self.all_tool_dict:
                return self._create_dual_format_error(
                    ToolValidationError(
                        f"Tool '{function_name}' not found",
                        details={"tool_name": function_name},
                    )
                )

        # Execute the tool
        tool_arguments = arguments
        try:
            if tool_instance is None:
                tool_instance = self._get_tool_instance(
                    function_name, cache=not has_credential_context()
                )

            if tool_instance:
                result, tool_arguments = await self._execute_tool_with_stream_async(
                    tool_instance, arguments, stream_callback, use_cache, validate
                )
            else:
                # Try to auto-load tools if dictionary is empty
                if not self._auto_load_tools_if_empty(function_name):
                    error_msg = "Failed to auto-load tools"
                    return self._create_dual_format_error(
                        ToolUnavailableError(
                            error_msg,
                            retriable=False,
                            next_steps=[
                                "Manually run tu.load_tools()",
                                "Check tool configuration",
                            ],
                        )
                    )

                # Try to get the tool instance again after loading
                tool_instance = self._get_tool_instance(
                    function_name, cache=not has_credential_context()
                )
                if tool_instance:
                    result, tool_arguments = await self._execute_tool_with_stream_async(
                        tool_instance,
                        arguments,
                        stream_callback,
                        use_cache,
                        validate,
                    )
                else:
                    _missing_keys = self._excluded_api_key_tools.get(function_name)
                    missing_steps = [
                        "Check tool name spelling",
                        "Verify tool is available in loaded categories",
                    ]
                    if _missing_keys:
                        error_msg = (
                            f"Tool '{function_name}' requires API key(s) not set: "
                            f"{', '.join(_missing_keys)}. "
                            "Set them as environment variables and retry."
                        )
                    else:
                        error_msg, missing_steps = self._missing_tool_error(
                            function_name
                        )
                    return self._create_dual_format_error(
                        ToolUnavailableError(
                            error_msg,
                            retriable=False,
                            next_steps=missing_steps,
                        )
                    )
        except Exception as e:
            # Classify and return structured error
            classified_error = self._classify_exception(e, function_name, arguments)
            return self._create_dual_format_error(classified_error)

        result = await asyncio.to_thread(
            with_identifier_advice,
            self.all_tool_dict.get(function_name),
            tool_arguments,
            result,
        )
        result = with_failure_status(result)
        result = with_undeclared_warning(
            self.all_tool_dict.get(function_name),
            tool_arguments,
            result,
            function_name,
        )

        # Apply output hooks if enabled
        if self.hook_manager:
            result = self._apply_output_hooks(
                result, function_name, tool_arguments, tool_instance
            )

        # Cache result if enabled
        if (
            cache_enabled
            and tool_instance
            and getattr(tool_instance, "supports_caching", lambda: False)()
            and not self._is_error_result(result)
        ):
            if cache_key is None:
                cache_key = self._make_cache_key(
                    function_name, arguments, tool_instance
                )
            if cache_namespace is None:
                cache_namespace = tool_instance.get_cache_namespace()
            if cache_version is None:
                cache_version = tool_instance.get_cache_version()
            ttl = tool_instance.get_cache_ttl(result)
            self.cache_manager.set(
                namespace=cache_namespace,
                version=cache_version,
                cache_key=cache_key,
                value=result,
                ttl=ttl,
            )

        return result

    def _supported_run_kwargs(
        self, tool_instance, stream_callback, use_cache, validate
    ):
        """Which optional parameters this tool's run() declares. Pure inspection.

        Nothing in here can execute the tool, which is the whole point. The
        real call used to sit inside the same `try` as `inspect.signature`,
        under `except (ValueError, TypeError)`: a handler written for a
        callable with no introspectable signature, but unable to tell that
        apart from the tool's own body raising. So a tool whose run() raised
        ValueError or TypeError was executed a second time, with use_cache,
        validate and stream_callback dropped for the retry (#905). ValueError
        covers json.JSONDecodeError, so a REST wrapper that let a response
        parse error escape sent its request twice.

        The retry's other stated purpose -- "tool doesn't accept extra params"
        -- cannot arise once the keyword arguments are built from the
        callable's own declared signature, as they are here. Measured across
        the tree: 838 `def run` definitions, one of them decorated, with
        `@no_type_check`, which does not wrap the function or change its
        signature. An externally registered tool whose signature does lie about
        itself now raises TypeError, which reaches the caller as an error
        result, instead of being retried with its parameters silently removed.
        """
        kwargs = {}
        try:
            params = inspect.signature(tool_instance.run).parameters
        except (ValueError, TypeError) as e:
            # No introspectable signature: C-implemented, or decorated in a way
            # that defeats inspect. This is the case the old handler was for.
            self.logger.debug(
                f"run() has no introspectable signature, passing arguments alone: {e}"
            )
            return kwargs

        if stream_callback is not None and "stream_callback" in params:
            kwargs["stream_callback"] = stream_callback
        if "use_cache" in params:
            kwargs["use_cache"] = use_cache
        if "validate" in params:
            kwargs["validate"] = validate
        return kwargs

    def _execute_tool_with_stream(
        self, tool_instance, arguments, stream_callback, use_cache=False, validate=True
    ):
        """Invoke a tool, forwarding stream callbacks and other parameters when supported."""

        tool_arguments = arguments
        stream_flag_key = (
            getattr(tool_instance, "STREAM_FLAG_KEY", None) if stream_callback else None
        )

        if isinstance(arguments, dict):
            tool_arguments = dict(arguments)

            if (
                stream_callback
                and stream_flag_key
                and stream_flag_key not in tool_arguments
            ):
                tool_arguments[stream_flag_key] = True

        kwargs = self._supported_run_kwargs(
            tool_instance, stream_callback, use_cache, validate
        )

        # One call, outside any ValueError/TypeError handler. Whatever the tool
        # raises belongs to run_one_function's error classifier, not to a retry.
        with _exit_is_an_error():
            result = tool_instance.run(tool_arguments, **kwargs)
            if inspect.iscoroutine(result):
                import asyncio

                result = asyncio.run(result)
        return result, tool_arguments

    async def _invoke_tool_async(self, tool_instance, tool_arguments, **kwargs):
        """Invoke tool.run, using await for async tools or a thread pool for sync tools."""
        import asyncio

        tool_name = getattr(tool_instance, "name", "unknown")
        with _exit_is_an_error():
            if inspect.iscoroutinefunction(tool_instance.run):
                self.logger.debug(f"Executing async tool: {tool_name}")
                return await tool_instance.run(tool_arguments, **kwargs)
            self.logger.debug(f"Executing sync tool in thread pool: {tool_name}")
            return await asyncio.to_thread(tool_instance.run, tool_arguments, **kwargs)

    async def _execute_tool_with_stream_async(
        self, tool_instance, arguments, stream_callback, use_cache=False, validate=True
    ):
        """
        Async version of _execute_tool_with_stream.

        Handles both sync and async tools: async tools are awaited directly,
        sync tools run in a thread pool.
        """
        tool_arguments = arguments
        stream_flag_key = (
            getattr(tool_instance, "STREAM_FLAG_KEY", None) if stream_callback else None
        )

        if isinstance(arguments, dict):
            tool_arguments = dict(arguments)
            if (
                stream_callback
                and stream_flag_key
                and stream_flag_key not in tool_arguments
            ):
                tool_arguments[stream_flag_key] = True

        kwargs = self._supported_run_kwargs(
            tool_instance, stream_callback, use_cache, validate
        )

        # One call, for the reason in the sync twin.
        result = await self._invoke_tool_async(tool_instance, tool_arguments, **kwargs)
        return result, tool_arguments

    def _apply_output_hooks(
        self, result: Any, function_name: str, arguments: Any, tool_instance: Any
    ) -> Any:
        """Pass a result through the hooks; an output they reject is an error result."""
        context = {
            "tool_name": function_name,
            "tool_type": (
                tool_instance.__class__.__name__
                if tool_instance is not None
                else "unknown"
            ),
            "category": self.all_tool_dict.get(function_name, {}).get("category"),
            "execution_time": time.time(),
            "arguments": arguments,
        }
        try:
            return self.hook_manager.apply_hooks(
                result, function_name, arguments, context
            )
        except HookProcessingError as error:
            return self._create_dual_format_error(
                ToolError(
                    f"The output of '{function_name}' was rejected by a hook: {error}",
                    next_steps=[
                        "Check the output against the validation hook's settings",
                        "Set error_action to 'warn' to get the output anyway",
                    ],
                )
            )

    def toggle_hooks(self, enabled: bool):
        """
        Enable or disable output hooks globally.

        This method allows runtime control of the hook system. When enabled,
        it initializes the HookManager if not already present. When disabled,
        it deactivates the HookManager.

        Args:
            enabled (bool): True to enable hooks, False to disable
        """
        self.hooks_enabled = enabled
        if enabled and not self.hook_manager:
            self.hook_manager = HookManager({}, self)
            self.logger.info("Output hooks enabled")
        elif self.hook_manager:
            self.hook_manager.toggle_hooks(enabled)
            self.logger.info(f"Output hooks {'enabled' if enabled else 'disabled'}")
        else:
            self.logger.debug("Output hooks disabled")

    def init_tool(self, tool=None, tool_name=None, add_to_cache=True):
        """
        Initialize a tool instance from configuration or name.

        This method creates a new tool instance using the tool type mappings and
        optionally caches it for future use. It handles special cases like the
        OpentargetToolDrugNameMatch which requires additional dependencies.

        Args:
            tool (dict, optional): Tool configuration dictionary. Either this or tool_name must be provided.
            tool_name (str, optional): Name of the tool type to initialize. Either this or tool must be provided.
            add_to_cache (bool, optional): Whether to cache the initialized tool. Defaults to True.

        Returns:
            object: Initialized tool instance or None if initialization fails.

        Raises:
            KeyError: If the tool type is not found in tool_type_mappings.
        """
        global tool_type_mappings

        try:
            if tool_name is not None:
                # Use lazy loading to get the tool class
                tool_class = get_tool_class_lazy(tool_name)
                if tool_class is None:
                    raise KeyError(f"Tool type '{tool_name}' not found in registry")
                new_tool = tool_class()
            else:
                tool_type = tool["type"]
                tool_name = tool["name"]

                # Use lazy loading to get the tool class
                tool_class = get_tool_class_lazy(tool_type)
                if tool_class is None:
                    # Fallback to old method if lazy loading fails
                    if tool_type not in tool_type_mappings:
                        # Refresh registry and try again
                        tool_type_mappings = get_tool_registry()
                    if tool_type not in tool_type_mappings:
                        raise KeyError(f"Tool type '{tool_type}' not found in registry")
                    tool_class = tool_type_mappings[tool_type]

                if "OpentargetToolDrugNameMatch" == tool_type:
                    if (
                        "FDADrugLabelGetDrugGenericNameTool"
                        not in self.callable_functions
                    ):
                        drug_tool_class = get_tool_class_lazy(
                            "FDADrugLabelGetDrugGenericNameTool"
                        )
                        if drug_tool_class is None:
                            drug_tool_class = tool_type_mappings[
                                "FDADrugLabelGetDrugGenericNameTool"
                            ]
                        self.callable_functions[
                            "FDADrugLabelGetDrugGenericNameTool"
                        ] = drug_tool_class()
                    new_tool = tool_class(
                        tool_config=tool,
                        drug_generic_tool=self.callable_functions[
                            "FDADrugLabelGetDrugGenericNameTool"
                        ],
                    )
                elif tool_type in [
                    "ToolFinderEmbedding",
                    "ComposeTool",
                    "ToolFinderLLM",
                    "ToolFinderKeyword",
                    "ToolFinderJev",
                    "SmolAgentTool",
                    "ListTools",
                    "GrepTools",
                    "GetToolInfo",
                    "ExecuteTool",
                    # The unified-model tools dispatch to other tools, so they
                    # need the live ToolUniverse rather than building their own.
                    # Only the predict tool is declared by a JSON config;
                    # UnifiedModelBenchmarkTool is maintainer-facing and is
                    # constructed directly by scripts/run_model_benchmark.py.
                    "UnifiedModelPredictTool",
                    # So do the gather_* tools and their relatives.
                    "CompoundDiseaseProfileTool",
                    "CompoundDrugProfileTool",
                    "CompoundGeneDiseaseAssociationTool",
                    "CompoundIdentifierResolutionTool",
                    "CompoundTargetProfileTool",
                    "CompoundVariantAnnotationTool",
                ]:
                    # Tool discovery tools need tooluniverse parameter
                    new_tool = tool_class(tool_config=tool, tooluniverse=self)
                else:
                    new_tool = tool_class(tool_config=tool)

            if add_to_cache:
                self.callable_functions[tool_name] = new_tool
            return new_tool

        except Exception as e:
            tool_type = tool_name if tool_name else tool.get("type")
            mark_tool_unavailable(tool_type, e)
            self.logger.warning(f"Failed to initialize '{tool_type}': {e}")
            self.logger.debug("Traceback:", exc_info=True)

            # Hide tools that cannot be initialized (e.g., missing optional deps)
            try:
                # Remove from dictionaries so it doesn't appear in listings
                if tool_name and tool_name in self.all_tool_dict:
                    self.all_tool_dict.pop(tool_name, None)
                elif tool and tool.get("name") in self.all_tool_dict:
                    self.all_tool_dict.pop(tool.get("name"), None)

                # Also remove from category dicts if present
                try:
                    name_to_remove = tool_name or (tool.get("name") if tool else None)
                    if name_to_remove and hasattr(self, "tool_category_dicts"):
                        for _cat, _tools in list(self.tool_category_dicts.items()):
                            self.tool_category_dicts[_cat] = [
                                t for t in _tools if t.get("name") != name_to_remove
                            ]
                except Exception:
                    pass
            except Exception:
                # Best-effort cleanup only
                pass
            return None  # Return None instead of raising

    def _get_tool_instance(self, function_name: str, cache: bool = True):
        """Get or create a tool instance with process or credential-partitioned caching."""
        # Resolve original names to shortened names (all_tool_dict uses shortened as keys)
        function_name = self._resolve_tool_name(function_name)

        scoped_credentials = current_credentials()
        if scoped_credentials is not None and function_name in self.all_tool_dict:
            tool_config = self.all_tool_dict[function_name]
            return self._credential_instance_cache.get_or_create(
                tool_name=function_name,
                config_version=config_version(tool_config),
                credentials=scoped_credentials,
                factory=lambda: self.init_tool(tool_config, add_to_cache=False),
            )

        # Local/single-user execution keeps the original fast process-level instance cache.
        if cache and function_name in self.callable_functions:
            return self.callable_functions[function_name]

        # One initialisation at a time. Callers that asked for the same
        # uninitialised tool concurrently (the HTTP server's thread pool, batch
        # runs) each built their own instance; for a model-backed tool such as
        # Tool_RAG the overlapping loads failed with "Cannot copy out of meta
        # tensor", and init_tool then removed the tool for the rest of the
        # process. A caller that waited finds the instance the first one cached.
        with self._tool_init_lock:
            if cache and function_name in self.callable_functions:
                return self.callable_functions[function_name]

            # Check if known unavailable
            tool_errors = get_tool_errors()
            if function_name in tool_errors:
                self.logger.debug(f"Tool {function_name} is unavailable")
                return None

            # Try to initialize
            if function_name in self.all_tool_dict:
                return self.init_tool(
                    self.all_tool_dict[function_name], add_to_cache=cache
                )

        return None

    def _auto_load_tools_if_empty(self, function_name: str = None) -> bool:
        """
        Automatically load tools if the tools dictionary is empty.

        Args:
            function_name: Optional tool name to check after loading

        Returns:
            bool: True if tools were loaded successfully, False otherwise
        """
        if not self.all_tool_dict:
            self.logger.info(
                "No tools loaded. Automatically running tu.load_tools()..."
            )
            try:
                self.load_tools()
                self.logger.info("Tools loaded successfully.")
                return True
            except Exception as load_error:
                self.logger.error(f"Failed to auto-load tools: {load_error}")
                return False
        return True

    @staticmethod
    def _names_a_removed_file(result: Any) -> bool:
        """Whether FileSaveHook saved this answer in a file that is gone by now."""
        return (
            isinstance(result, dict)
            and "file_kept_until" in result
            and isinstance(result.get("file_path"), str)
            and not os.path.exists(result["file_path"])
        )

    def _is_usable_cached(self, value: Any) -> bool:
        """Whether a cached answer can be returned instead of asking again."""
        return (
            value is not None
            and not self._is_error_result(value)
            and not self._names_a_removed_file(value)
        )

    @staticmethod
    def _is_error_result(result: Any) -> bool:
        """Whether a tool result reports a failure instead of data.

        Tools report a timeout, an HTTP 429 or an upstream outage by returning
        ``{"status": "error", ...}`` (or a bare ``{"error": ...}``) rather than
        raising, and a few, such as the openFDA count tools, return
        ``[{"error": ...}]``. Such a result must not be cached: the default
        cache persists to disk with no TTL, so one transient failure would be
        replayed for the same arguments on every later call, across restarts.

        Reads apply it too: entries written before this check existed are on
        disk with no expiry, and a version upgrade does not clear them -- the
        cache version comes from the tool class. A cached error is treated as
        a miss, and the next good result overwrites it.

        A non-success status that carries an error counts as well. The
        HuggingFace inference tools answer a cold model's 503 with
        ``{"status": "loading", "error": "... Retry shortly ..."}``; cached,
        that retry never reached the model again.
        """
        if isinstance(result, dict):
            status = result.get("status")
            if status == "error":
                return True
            return status != "success" and bool(result.get("error"))
        # Same rule as _tool_error_message in cli.py: an openFDA count row has
        # "term" next to "error", a failure sentinel does not.
        return (
            isinstance(result, list)
            and len(result) > 0
            and isinstance(result[0], dict)
            and "error" in result[0]
            and "term" not in result[0]
        )

    def _make_cache_key(
        self, function_name: str, arguments: dict, tool_instance=None
    ) -> str:
        """Generate cache key by delegating to BaseTool.

        Args:
            function_name: Name of the tool/function
            arguments: Arguments passed to the tool
            tool_instance: Optional pre-fetched tool instance to avoid recreation

        Returns:
            Cache key string
        """
        if tool_instance is None:
            tool_instance = self._get_tool_instance(function_name, cache=True)

        if tool_instance:
            return tool_instance.get_cache_key(arguments)

        # Fallback: simple hash-based key
        serialized = json.dumps(
            {"name": function_name, "args": arguments}, sort_keys=True
        )
        return hashlib.md5(serialized.encode()).hexdigest()

    def _coerce_value_to_type(self, value: Any, schema: dict) -> Any:
        """
        Coerce a value to match the schema's expected type.

        This function attempts to convert string values to integers, floats,
        or booleans when the schema expects those types. This makes the
        system more lenient with user input from LLMs that provide numeric
        values as strings.

        Args:
            value: The value to coerce
            schema: The JSON schema definition for this value

        Returns:
            The coerced value (or original if coercion fails or not applicable)
        """
        # Handle array types. This has to run before the string-only guard
        # below: a list never gets past that guard, so the per-item recursion
        # would never be reached and array elements would stay strings while
        # the same scalar was coerced. As with Fix-R3-06 further down, "type"
        # may be a union such as ["array", "null"], so accept any union that
        # offers "array". A list can only ever satisfy the "array" member, so
        # there is nothing to disambiguate.
        declared_type = schema.get("type")
        if (
            (
                declared_type == "array"
                or (isinstance(declared_type, list) and "array" in declared_type)
            )
            and isinstance(value, list)
            and isinstance(schema.get("items"), dict)
        ):
            # Recursively coerce array items
            items_schema = schema["items"]
            return [self._coerce_value_to_type(item, items_schema) for item in value]

        accepted = _accepted_types(schema)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            # An id is a number to whoever writes the call (gene_id 7157) and
            # text to the tool. Nothing is lost by writing it out.
            if "string" in accepted and not accepted & {"integer", "number"}:
                whole = isinstance(value, float) and value.is_integer()
                return str(int(value) if whole else value)
            return value

        # Only coerce string values
        if not isinstance(value, str):
            return value

        if accepted == {"array"}:
            return self._text_as_list(value, schema)

        def takes_only_a_list(option: Any) -> bool:
            # Skipped where the union takes text as well: text then stays text.
            return "string" in accepted and _accepted_types(option) == {"array"}

        # Handle anyOf/oneOf schemas by recursively trying each option
        if "anyOf" in schema:
            for option in schema["anyOf"]:
                if takes_only_a_list(option):
                    continue
                coerced = self._coerce_value_to_type(value, option)
                if coerced is not value:  # Coercion succeeded
                    return coerced
            return value

        if "oneOf" in schema:
            for option in schema["oneOf"]:
                if takes_only_a_list(option):
                    continue
                coerced = self._coerce_value_to_type(value, option)
                if coerced is not value:  # Coercion succeeded
                    return coerced
            return value

        # Get the expected type. Same lookup as declared_type above, and
        # nothing between them rebinds schema, so reuse that read.
        expected_type = declared_type

        # Fix-R3-06: JSON Schema permits "type" to be a LIST of types, and
        # ["integer", "null"] is this project's own convention for an optional
        # parameter. Every comparison below is against a bare string, so a union
        # type matched nothing and the value stayed a str -- which then failed
        # schema validation. That made the documented `tu run <tool> limit=10`
        # shorthand fail on most tools ("'10' is not of type 'integer', 'null'")
        # while the JSON form worked, and equally affected LLM callers that pass
        # numbers as strings. Try each non-null member of the union instead.
        if isinstance(expected_type, list):
            candidates = [t for t in expected_type if t != "null"]
            # If a string is acceptable, keep it as-is rather than
            # reinterpreting it as some other type.
            if "string" in candidates:
                return value
            for candidate in candidates:
                coerced = self._coerce_value_to_type(
                    value, dict(schema, type=candidate)
                )
                if coerced is not value:
                    return coerced
            return value

        # Don't coerce if schema expects string type
        if expected_type == "string":
            return value

        # Try to coerce based on expected type
        if expected_type == "integer":
            try:
                # Only parse as int if it represents an integer (not a float)
                if "." not in value:
                    return int(value)
            except (ValueError, TypeError):
                # If coercion fails, return the original value as per function design
                pass
        elif expected_type == "number":
            try:
                return float(value)
            except (ValueError, TypeError):
                pass
        elif expected_type == "boolean":
            # Handle common boolean string representations
            lower_value = value.lower().strip()
            if lower_value in ("true", "1", "yes", "on"):
                return True
            elif lower_value in ("false", "0", "no", "off"):
                return False

        return value

    def _text_as_list(self, value: str, schema: dict) -> Any:
        """The list meant by one text where a list is expected.

        ``"EGFR"`` is a list of one; ``'["EGFR", "KRAS"]'`` is a list written as
        JSON. Text that may hold several entries ("EGFR, KRAS", "EGFR KRAS") or
        none ("null") is left for validation to refuse: as one entry it would
        match nothing, silently.
        """
        text = value.strip()
        if text.startswith(("[", '"')):
            try:
                parsed = json.loads(text)
            except ValueError:
                return value
            coerced = self._coerce_value_to_type(parsed, schema)
            return coerced if isinstance(coerced, list) else value
        items = schema.get("items")
        if not isinstance(items, dict) or "string" not in _accepted_types(items):
            return value
        if text.lower() in ("", "null", "none") or re.search(r"[,;|\n\t]", text):
            return value
        words = text.split()
        if len(words) > 1 and all(w.isupper() or re.search(r"\d", w) for w in words):
            return value
        if re.fullmatch(r"[A-Z][A-Z0-9]+(/[A-Z][A-Z0-9]+)+", text):
            return value
        return [value]

    def _strip_omitted_none_arguments(
        self, function_name: str, arguments: dict
    ) -> dict:
        """Drop wrapper-default ``None`` values without deleting valid JSON nulls."""
        config = self.all_tool_dict.get(function_name, {})
        parameter_schema = config.get("parameter", {})
        properties = parameter_schema.get("properties") or {}
        required = set(parameter_schema.get("required") or [])

        def allows_null(schema: dict) -> bool:
            schema_type = schema.get("type")
            if schema_type == "null":
                return True
            if isinstance(schema_type, list) and "null" in schema_type:
                return True
            return any(
                allows_null(option)
                for key in ("oneOf", "anyOf")
                for option in schema.get(key, [])
                if isinstance(option, dict)
            )

        return {
            name: value
            for name, value in arguments.items()
            if value is not None
            or name in required
            or allows_null(properties.get(name, {}))
        }

    def _coerce_arguments_to_schema(self, function_name: str, arguments: dict) -> dict:
        """
        Coerce all arguments for a tool to match their schema expectations.

        Args:
            function_name: Name of the tool
            arguments: Dictionary of arguments to coerce

        Returns:
            New dictionary with coerced arguments
        """
        if function_name not in self.all_tool_dict:
            return arguments

        tool_config = self.all_tool_dict[function_name]
        parameter_schema = tool_config.get("parameter", {})
        properties = parameter_schema.get("properties", {})

        if not properties:
            return arguments

        coerced_args = {}
        for param_name, param_value in arguments.items():
            if param_name in properties:
                param_schema = properties[param_name]
                coerced_value = canonical_spelling(
                    param_name, self._coerce_value_to_type(param_value, param_schema)
                )

                # Log when coercion occurs
                if coerced_value != param_value:
                    self.logger.debug(
                        f"Coerced parameter '{param_name}' from "
                        f"{param_value!r} ({type(param_value).__name__}) "
                        f"to {coerced_value!r} ({type(coerced_value).__name__})"
                    )

                coerced_args[param_name] = coerced_value
            else:
                coerced_args[param_name] = param_value

        return coerced_args

    def _apply_operation_default(self, function_name: str, arguments: dict) -> None:
        """Fill in `operation` for tools that are registered as a single operation.

        Many multi-operation tool classes are registered once per operation
        (``DNA_find_orfs``, ``Epidemiology_nnt``, ...) yet still read
        ``arguments["operation"]``. Callers naturally omit it — the tool name
        already says which operation it is — and previously got a bare parameter
        validation failure, with no signal that the tool was usable at all.

        The tool's own config names the operation (``fields.operation``, else the
        schema default), so supply it here when the caller left it out. An
        explicitly passed ``operation`` always wins. Mutates ``arguments`` in
        place, before validation, so it applies whether or not validation runs.

        The value is resolved through ``resolve_configured_operation`` because
        ``BaseTool.validate_parameters`` needs the same answer to tell an
        auto-supplied ``operation`` apart from a caller-supplied one
        (Feature-26A-8); resolving it in two places would let them drift.
        """
        if "operation" in arguments:
            return
        operation = resolve_configured_operation(self.all_tool_dict.get(function_name))
        if operation:
            arguments["operation"] = operation

    def _validate_parameters(
        self, function_name: str, arguments: dict
    ) -> Optional[ToolError]:
        """Validate parameters by delegating to BaseTool."""
        if function_name not in self.all_tool_dict:
            # Try to auto-load tools if dictionary is empty
            if not self._auto_load_tools_if_empty(function_name):
                return ToolUnavailableError(
                    "Failed to auto-load tools", retriable=False
                )

            # Check again after loading
            if function_name not in self.all_tool_dict:
                missing_keys = self._excluded_api_key_tools.get(function_name)
                # Fix-R3-03: both branches previously omitted next_steps and so
                # inherited ToolUnavailableError's network-flavoured defaults
                # ("Check network connection", "Verify service status") -- wrong
                # and misleading advice for a misspelled tool name or an unset
                # API key. The sibling not-found path in run_one_function already
                # passes tool-discovery steps; match it here so SDK and MCP
                # callers get the same actionable guidance the CLI shows.
                if missing_keys:
                    return ToolUnavailableError(
                        f"Tool '{function_name}' requires API key(s) not set: "
                        f"{', '.join(missing_keys)}. "
                        "Set them as environment variables and retry.",
                        retriable=False,
                        next_steps=[
                            f"Set the environment variable(s): {', '.join(missing_keys)}",
                            "Run `tu status` to check which API keys are configured",
                        ],
                    )
                missing_msg, missing_steps = self._missing_tool_error(function_name)
                return ToolUnavailableError(
                    missing_msg,
                    retriable=False,
                    next_steps=missing_steps,
                )

        tool_instance = self._get_tool_instance(function_name, cache=True)
        if not tool_instance:
            # Check if we have a recorded error for this tool
            tool_errors = get_tool_errors()
            if function_name in tool_errors:
                error_info = tool_errors[function_name]
                return ToolConfigError(
                    f"Failed to initialize tool for validation: {error_info['error']}"
                )
            return ToolConfigError("Failed to initialize tool for validation")

        # Check if tool has validate_parameters method (for backward compatibility)
        if hasattr(tool_instance, "validate_parameters"):
            return tool_instance.validate_parameters(arguments)
        else:
            # Fallback for old-style tools without validate_parameters
            # Just return None (no validation) to maintain backward compatibility
            return None

    def _check_basic_type(self, value: Any, expected_type: str) -> bool:
        """Check if value matches expected basic type."""
        type_mapping = {
            "string": str,
            "integer": int,
            "number": (int, float),
            "boolean": bool,
            "object": dict,
            "array": list,
        }

        if expected_type not in type_mapping:
            return True  # Unknown type, skip validation

        expected_python_type = type_mapping[expected_type]
        return isinstance(value, expected_python_type)

    def _classify_exception(
        self, exception: Exception, function_name: str, arguments: dict
    ) -> ToolError:
        """Classify exception by delegating to BaseTool.

        Not every registered tool subclasses BaseTool (some are plain classes),
        so ``handle_error`` may be absent. Guard for it instead of raising a
        confusing ``AttributeError: ... has no attribute 'handle_error'`` that
        masks the tool's real exception.
        """
        tool_instance = self._get_tool_instance(function_name, cache=True)

        handler = getattr(tool_instance, "handle_error", None)
        if callable(handler):
            return handler(exception)

        # Fallback for tool instance creation failure or non-BaseTool tools -- which includes
        # every @remote_tool function. A ValueError from one is the function refusing its
        # input, as BaseTool.handle_error already treats it. It used to come back as a
        # retriable server error with "Retry the request" and "Check service status", which a
        # caller cannot act on and an assistant would loop on.
        if isinstance(exception, ValueError):
            return ToolValidationError(
                f"{function_name} rejected the input: {exception}"
            )
        return ToolServerError(f"Unexpected error calling {function_name}: {exception}")

    def _create_dual_format_error(self, error: ToolError) -> dict:
        """Create dual-format error response for backward compatibility."""
        return {
            "status": "error",  # Consistent status field
            "error": str(error),  # Backward compatible string
            "error_details": error.to_dict(),  # New structured format
        }

    def refresh_tools(self):
        """Re-scan workspace and reload all tool configurations.

        Picks up new JSON/Python tool files added to the workspace
        ``.tooluniverse/tools/`` directory since startup, and re-discovers
        entry-point plugins installed since the process started. Clears the
        existing tool registry first so the result is always a clean reload.
        """
        self.logger.info("Refreshing tools: clearing registry and reloading...")
        # Force re-scan of entry-point plugins so newly-installed packages
        # (pip-installed after this process started) are picked up.
        from .tool_registry import reset_plugin_discovery

        reset_plugin_discovery()
        self.load_tools()
        self.logger.info(f"Tool refresh completed: {len(self.all_tools)} tools loaded")

    def eager_load_tools(self, names: Optional[List[str]] = None):
        """Pre-instantiate tools to reduce first-call latency."""
        tool_names = names if names is not None else list(self.all_tool_dict.keys())
        self.logger.info(f"Eager loading {len(tool_names)} tools...")

        for tool_name in tool_names:
            if (
                tool_name in self.all_tool_dict
                and tool_name not in self.callable_functions
            ):
                try:
                    self.init_tool(self.all_tool_dict[tool_name], add_to_cache=True)
                    self.logger.debug(f"Eager loaded: {tool_name}")
                except Exception as e:
                    self.logger.warning(f"Failed to eager load {tool_name}: {e}")

        self.logger.info(
            f"Eager loading completed. {len(self.callable_functions)} tools cached."
        )

    @property
    def _cache(self):
        """Access to the internal cache for testing purposes."""
        if self.cache_manager:
            return self.cache_manager.memory
        return {}

    def clear_cache(self):
        """Clear the result cache."""
        if self.cache_manager:
            self.cache_manager.clear()
        self.logger.info("Result cache cleared")

    def clear_tools(self, clear_cache=False):
        """
        Clear all loaded tools from the registry.

        This method resets the tool registry to its initial empty state, allowing you to:

        - Free memory after loading many tools
        - Reset state between different workflows
        - Load a fresh set of tools for a new context
        - Control which tools are visible to tool finder

        Args:
            clear_cache (bool, optional): Whether to also clear the result cache.
                                         Defaults to False.

        Examples:
            # Clear tools but keep cached results
            tu.clear_tools()

            # Clear both tools and cached results
            tu.clear_tools(clear_cache=True)

            # Load specific tools after clearing
            tu.clear_tools()
            tu.load_tools(include_tools=["UniProt_get_entry_by_accession"])

        Note:

            - This clears process-level and credential-partitioned tool instances
            - Subsequent tool access will trigger on-demand loading
            - Use clear_cache=True if you also want to clear result cache
        """
        # Clear tool registry
        self.all_tools = []
        self.all_tool_dict = {}
        self.tool_category_dicts = {}
        self._excluded_api_key_tools = {}
        self._excluded_api_key_tool_configs = {}
        self._excluded_any_api_key_tools = {}
        self._gated_tool_records = {}
        self._excluded_opt_in_tools = {}
        self._credential_instance_cache.clear()

        # Clear instantiated tool instances
        self.callable_functions = {}

        self.logger.info("Tool registry cleared")

        # Optionally clear result cache
        if clear_cache:
            self.clear_cache()

    def get_cache_stats(self) -> Dict[str, Any]:
        """Return cache statistics."""
        if not self.cache_manager:
            return {"enabled": False}
        return self.cache_manager.stats()

    def get_credential_instance_cache_stats(self) -> Dict[str, Any]:
        """Return non-secret BYOK tool-instance cache telemetry."""

        return self._credential_instance_cache.stats()

    def dump_cache(self, namespace: Optional[str] = None):
        """Iterate over cached entries (persistent layer only)."""
        if not self.cache_manager:
            return iter([])
        return self.cache_manager.dump(namespace=namespace)

    def close(self):
        """Release resources."""
        self._credential_instance_cache.clear()
        if self.cache_manager:
            self.cache_manager.close()

    def __del__(self):
        try:
            self._credential_instance_cache.clear()
            if self.cache_manager:
                self.cache_manager.close_without_waiting()
        except Exception:
            pass

    def get_tool_health(self, tool_name: str = None) -> dict:
        """Get health status for tool(s)."""
        tool_errors = get_tool_errors()

        if tool_name:
            if tool_name in tool_errors:
                return tool_errors[tool_name]
            elif tool_name in self.all_tool_dict:
                return {"available": True}
            return {"available": False, "error": "Not found"}

        # Summary for all tools
        return {
            "status": "success",
            "total": len(self.all_tool_dict),
            "available": len(self.all_tool_dict) - len(tool_errors),
            "unavailable": len(tool_errors),
            "unavailable_list": list(tool_errors.keys()),
            "details": tool_errors,
        }

    def check_function_call(self, fcall_str, function_config=None, format="llama"):
        """
        Validate a function call against tool configuration.

        This method checks if a function call is valid by verifying the function name
        exists and the arguments match the expected parameters. A call without
        a function name is invalid.

        Args:
            fcall_str: Function call string or data to validate.
            function_config (dict, optional): Specific function configuration to validate against.
                                            If None, uses the loaded tool configuration.
            format (str, optional): Format type for parsing. Defaults to 'llama'.

        Returns:
            tuple: A tuple of (is_valid, message) where:

                - is_valid (bool): True if the function call is valid, False otherwise
                - message (str): Error message if invalid, empty if valid
        """
        function_call_json = self.extract_function_call_json(fcall_str, format=format)
        if function_call_json is not None:
            if function_config is not None:
                return evaluate_function_call(function_config, function_call_json)
            if not isinstance(function_call_json, dict):
                return False, function_call_problem(function_call_json)
            function_name = function_call_json.get("name")
            if not isinstance(function_name, str):
                return False, "Missing or invalid function name."
            if function_name not in self.all_tool_dict:
                return (
                    False,
                    f"Function name {function_name} not found in loaded tools.",
                )
            return evaluate_function_call(
                self.all_tool_dict[function_name], function_call_json
            )
        else:
            return False, "Invalid JSON string of function call"

    def export_tool_names(self, output_file, category_filter=None):
        """
        Export tool names to a text file (one per line).

        Args:
            output_file (str): Path to the output file
            category_filter (list, optional): List of categories to filter by
        """
        try:
            tools_to_export = []

            if category_filter:
                # Filter by categories
                for category in category_filter:
                    if category in self.tool_category_dicts:
                        tools_to_export.extend(
                            [
                                tool["name"]
                                for tool in self.tool_category_dicts[category]
                            ]
                        )
            else:
                # Export all tools
                tools_to_export = [tool["name"] for tool in self.all_tools]

            # Remove duplicates and sort
            tools_to_export = sorted(set(tools_to_export))

            with open(output_file, "w", encoding="utf-8") as f:
                f.write("# ToolUniverse Tool Names\n")
                f.write(f"# Generated automatically - {len(tools_to_export)} tools\n")
                if category_filter:
                    f.write(f"# Categories: {', '.join(category_filter)}\n")
                f.write("\n")

                for tool_name in tools_to_export:
                    f.write(f"{tool_name}\n")

            self.logger.info(
                f"Exported {len(tools_to_export)} tool names to {output_file}"
            )
            return tools_to_export

        except Exception as e:
            self.logger.error(f"Error exporting tool names to {output_file}: {e}")
            return []

    def filter_tools(
        self,
        include_tools=None,
        exclude_tools=None,
        include_tool_types=None,
        exclude_tool_types=None,
    ):
        """
        Filter tools based on inclusion/exclusion criteria.

        Args:
            include_tools (set, optional): Set of tool names to include
            exclude_tools (set, optional): Set of tool names to exclude
            include_tool_types (set, optional): Set of tool types to include
            exclude_tool_types (set, optional): Set of tool types to exclude

        Returns:
            list: Filtered list of tool configurations
        """
        if not hasattr(self, "all_tools") or not self.all_tools:
            self.logger.warning("No tools loaded. Call load_tools() first.")
            return []

        filtered_tools = []
        for tool in self.all_tools:
            tool_name = tool.get("name", "")
            tool_type = tool.get("type", "")

            # Check inclusion/exclusion criteria
            if include_tools and tool_name not in include_tools:
                continue
            if exclude_tools and tool_name in exclude_tools:
                continue
            if include_tool_types and tool_type not in include_tool_types:
                continue
            if exclude_tool_types and tool_type in exclude_tool_types:
                continue

            filtered_tools.append(tool)

        return filtered_tools

    def get_required_parameters(self, tool_name):
        """
        Get required parameters for a specific tool.

        Args:
            tool_name (str): Name of the tool

        Returns:
            list: List of required parameter names
        """
        if tool_name not in self.all_tool_dict:
            self.logger.warning(f"Tool '{tool_name}' not found")
            return []

        tool_config = self.all_tool_dict[tool_name]
        parameter_schema = tool_config.get("parameter", {})
        return parameter_schema.get("required", [])

    def get_available_tools(self, category_filter=None, name_only=True):
        """
        Get available tools, optionally filtered by category.

        Args:
            category_filter (list, optional): List of categories to filter by
            name_only (bool): If True, return only tool names; if False, return full configs

        Returns:
            list: List of tool names or tool configurations
        """
        if not hasattr(self, "all_tools") or not self.all_tools:
            self.logger.warning("No tools loaded. Call load_tools() first.")
            return []

        if category_filter:
            filtered_tools = []
            for tool in self.all_tools:
                tool_type = tool.get("type", "")
                if tool_type in category_filter:
                    filtered_tools.append(tool)
        else:
            filtered_tools = self.all_tools

        if name_only:
            return [tool["name"] for tool in filtered_tools]
        else:
            return filtered_tools

    def find_tools_by_pattern(self, pattern, search_in="name", case_sensitive=False):
        """
        Find tools matching a pattern in their name or description.

        Args:
            pattern (str): Pattern to search for
            search_in (str): Where to search - 'name', 'description', or 'both'
            case_sensitive (bool): Whether search should be case sensitive

        Returns:
            list: List of matching tool configurations
        """
        if not hasattr(self, "all_tools") or not self.all_tools:
            self.logger.warning("No tools loaded. Call load_tools() first.")
            return []

        # Handle None or empty pattern
        if pattern is None or pattern == "":
            return self.all_tools

        import re

        flags = 0 if case_sensitive else re.IGNORECASE

        matching_tools = []
        for tool in self.all_tools:
            found = False

            if search_in in ["name", "both"]:
                tool_name = tool.get("name", "")
                if re.search(pattern, tool_name, flags):
                    found = True

            if search_in in ["description", "both"] and not found:
                tool_desc = tool.get("description", "")
                if re.search(pattern, tool_desc, flags):
                    found = True

            if found:
                matching_tools.append(tool)

        self.logger.info(
            f"Found {len(matching_tools)} tools matching pattern '{pattern}'"
        )
        return matching_tools

    # ============ DEPRECATED METHODS (Kept for backward compatibility) ============
    # These methods are deprecated and will be removed in v2.0. Use the recommended
    # alternatives instead. All methods below maintain backward compatibility but
    # issue deprecation warnings when called.

    def get_tool_by_name(self, tool_names, format="default"):
        """
        Retrieve tool configurations by their names.

        DEPRECATED: Use tool_specification() instead.

        Args:
            tool_names (list): List of tool names to retrieve.
            format (str, optional): Output format. Options: 'default', 'openai'.
                                   If 'openai', returns OpenAI function calling format. Defaults to 'default'.

        Returns:
            list: List of tool configurations for the specified names.
                 Tools not found will be reported but not included in the result.
        """
        warnings.warn(
            "get_tool_by_name() is deprecated and will be removed in v2.0. "
            "Use tool_specification() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.get_tool_specification_by_names(tool_names, format=format)

    def get_tool_description(self, tool_name):
        """
        Get the description of a tool by its name.

        DEPRECATED: Use tool_specification() instead.

        Args:
            tool_name (str): Name of the tool.

        Returns:
            dict or None: Tool configuration if found, None otherwise.
        """
        warnings.warn(
            "get_tool_description() is deprecated and will be removed in v2.0. "
            "Use tool_specification() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.tool_specification(tool_name)

    def remove_keys(self, tool_list, invalid_keys):
        """
        Remove specified keys from a list of tool configurations.

        DEPRECATED: Use prepare_tool_prompts(mode='custom', valid_keys=...) instead.

        Args:
            tool_list (list): List of tool configuration dictionaries.
            invalid_keys (list): List of keys to remove from each tool configuration.

        Returns:
            list: Deep copy of tool list with specified keys removed.
        """
        warnings.warn(
            "remove_keys() is deprecated and will be removed in v2.0. "
            "Use prepare_tool_prompts(mode='custom', valid_keys=...) instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        copied_list = copy.deepcopy(tool_list)
        for tool in copied_list:
            # Create a list of keys to avoid modifying the dictionary during iteration
            for key in list(tool.keys()):
                if key in invalid_keys:
                    del tool[key]
        return copied_list

    def prepare_tool_examples(self, tool_list):
        """
        Prepare tool configurations for example usage by keeping extended set of keys.

        DEPRECATED: Use prepare_tool_prompts(mode='example') instead.

        Args:
            tool_list (list): List of tool configuration dictionaries.

        Returns:
            list: Deep copy of tool list with only example-relevant keys.
        """
        warnings.warn(
            "prepare_tool_examples() is deprecated and will be removed in v2.0. "
            "Use prepare_tool_prompts(mode='example') instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        return self.prepare_tool_prompts(tool_list, mode="example")

    def select_tools(
        self,
        include_names=None,
        exclude_names=None,
        include_categories=None,
        exclude_categories=None,
    ):
        """
        Select tools based on tool names and/or categories (tool_files keys).

        DEPRECATED: Use filter_tools() instead.

        Args:
            include_names (list, optional): List of tool names to include. If None, include all.
            exclude_names (list, optional): List of tool names to exclude.
            include_categories (list, optional): List of categories (tool_files keys) to include.
                                               If None, include all.
            exclude_categories (list, optional): List of categories (tool_files keys) to exclude.

        Returns:
            list: List of selected tool configurations.
        """
        warnings.warn(
            "select_tools() is deprecated and will be removed in v2.0. "
            "Use filter_tools() instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        selected_tools = []

        # If no category filters are specified, use all_tools directly
        # This ensures we include auto-discovered tools that might not be in tool_category_dicts
        if include_categories is None and exclude_categories is None:
            selected_tools = list(self.all_tools)
        else:
            # If categories are specified, use self.tool_category_dicts to filter
            categories = set(self.tool_category_dicts.keys())
            if include_categories is not None:
                categories &= set(include_categories)
            if exclude_categories is not None:
                categories -= set(exclude_categories)
            # Gather tools from selected categories
            for cat in categories:
                selected_tools.extend(self.tool_category_dicts[cat])
        # Further filter by names if needed
        if include_names is not None:
            selected_tools = [
                tool for tool in selected_tools if tool["name"] in include_names
            ]
        if exclude_names is not None:
            selected_tools = [
                tool for tool in selected_tools if tool["name"] not in exclude_names
            ]
        return selected_tools

    def filter_tool_lists(
        self,
        tool_name_list,
        tool_desc_list,
        include_names=None,
        exclude_names=None,
        include_categories=None,
        exclude_categories=None,
    ):
        """
        Directly filter tool name and description lists based on names and/or categories.

        DEPRECATED: Use filter_tools() and manual list filtering instead.

        Args:
            tool_name_list (list): List of tool names to filter.
            tool_desc_list (list): List of tool descriptions to filter (must correspond to tool_name_list).
            include_names (list, optional): List of tool names to include.
            exclude_names (list, optional): List of tool names to exclude.
            include_categories (list, optional): List of categories to include.
            exclude_categories (list, optional): List of categories to exclude.

        Returns:
            tuple: A tuple containing (filtered_tool_name_list, filtered_tool_desc_list).
        """
        warnings.warn(
            "filter_tool_lists() is deprecated and will be removed in v2.0. "
            "Use filter_tools() and manual list filtering instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        # Build a set of allowed tool names using filter_tools + category filtering
        allowed_names = set()
        if any([include_names, exclude_names, include_categories, exclude_categories]):
            # Start with all tools, then apply category and name filters
            candidate_tools = list(self.all_tools)
            if include_categories is not None:
                include_cat_set = set(include_categories)
                candidate_tools = [
                    t for t in candidate_tools if t.get("category") in include_cat_set
                ]
            if exclude_categories is not None:
                exclude_cat_set = set(exclude_categories)
                candidate_tools = [
                    t
                    for t in candidate_tools
                    if t.get("category") not in exclude_cat_set
                ]
            filtered_tools = self.filter_tools(
                include_tools=set(include_names) if include_names else None,
                exclude_tools=set(exclude_names) if exclude_names else None,
            )
            # Intersect category-filtered and name-filtered results
            name_filtered = {t["name"] for t in filtered_tools}
            cat_filtered = {t["name"] for t in candidate_tools}
            allowed_names = name_filtered & cat_filtered
        else:
            allowed_names = set(tool_name_list)

        # Filter lists by allowed_names
        filtered_tool_name_list = []
        filtered_tool_desc_list = []
        for name, desc in zip(tool_name_list, tool_desc_list):
            if name in allowed_names:
                filtered_tool_name_list.append(name)
                filtered_tool_desc_list.append(desc)
        return filtered_tool_name_list, filtered_tool_desc_list

    def load_tools_from_names_list(self, tool_names, clear_existing=True):
        """
        Load only specific tools by their names.

        DEPRECATED: Use ``load_tools(include_tools=..., clear_existing=...)``
        instead, which now takes the same ``clear_existing`` this one has always
        had.

        Args:
            tool_names (list): List of tool names to load
            clear_existing (bool): Whether to clear existing tools first

        Returns:
            int: Number of tools successfully loaded
        """
        warnings.warn(
            "load_tools_from_names_list() is deprecated and will be removed in v2.0. "
            "Use load_tools(include_tools=...) instead.",
            DeprecationWarning,
            stacklevel=2,
        )
        # load_tools does the clearing now, and it clears more than the three
        # dicts this method used to: the excluded-API-key bookkeeping was left
        # behind here, which is the kind of drift that comes of two places
        # doing the same job.
        original_count = 0 if clear_existing else len(self.all_tools)
        self.load_tools(include_tools=tool_names, clear_existing=clear_existing)
        return len(self.all_tools) - original_count

    def load_profile(
        self, uri: str, _merge_workspace: bool = True, **kwargs
    ) -> Dict[str, Any]:
        """
        Load Profile configuration and apply it to the ToolUniverse instance.

        This is a high-level method that loads a Profile configuration from various
        sources (HuggingFace, local files, HTTP URLs) and applies the tool settings
        to the current instance.

        When a workspace ``profile.yaml`` exists and ``_merge_workspace=True`` (the
        default), the workspace config is used as the base and the loaded config is
        deep-merged on top — so any key in the loaded config overrides the workspace
        default.

        Args:
            uri: Profile URI (e.g., "hf:user/repo", "./config.yaml", "https://example.com/config.yaml")
            _merge_workspace: Whether to merge the workspace profile.yaml as a base config.
                              Set to False when auto-applying the workspace yaml itself.
            **kwargs: Tool filters. ``tool_type`` (categories), ``include_tools`` and
                     ``include_tool_types`` replace the Profile's own; ``exclude_tools``,
                     ``exclude_categories`` and ``exclude_tool_types`` are added to them.

        Returns:
            dict: The loaded (and possibly merged) Profile configuration

        Examples:
            # Load from HuggingFace
            config = tu.load_profile("hf:community/proteomics-toolkit")

            # Load local file with overrides
            config = tu.load_profile("./my-config.yaml", exclude_tools=["slow_tool"])

            # Load from HTTP URL
            config = tu.load_profile("https://example.com/config.yaml")
        """
        # Lazy import to avoid circular import issues
        from .profile import ProfileLoader
        from .profile.validator import validate_with_schema
        import yaml as _yaml

        loader = ProfileLoader()

        # If workspace has a profile.yaml and merging is requested, use it as the base
        # config and deep-merge the explicit URI on top (override wins for same keys).
        if _merge_workspace and self._workspace_profile_config:
            raw_config = loader._load_raw(uri)
            raw_config = loader._resolve_extends(raw_config)
            merged_raw = ProfileLoader._deep_merge(
                self._workspace_profile_config, raw_config
            )
            yaml_content = _yaml.dump(
                merged_raw, default_flow_style=False, allow_unicode=True
            )
            is_valid, errors, config = validate_with_schema(
                yaml_content, fill_defaults_flag=True
            )
            if not is_valid:
                error_msg = (
                    "Merged Profile configuration validation failed:\n"
                    + "\n".join(f"  - {e}" for e in errors)
                )
                raise ValueError(error_msg)
            self.logger.debug(f"Profile '{uri}' merged with workspace profile.yaml")
        else:
            # Load Profile configuration normally
            config = loader.load(uri)

        # Extract tool configuration
        tools_config = config.get("tools", {})

        # Handle tools_file parameter
        tools_file_param = kwargs.get("tools_file")

        # Merge with override parameters
        # Profile YAML convention: categories: [] means "all categories" (same as omitting
        # the key).  Convert empty list to None so load_tools() loads everything.
        _categories_raw = tools_config.get("categories")
        tool_type = kwargs.get("tool_type") or (
            _categories_raw if _categories_raw else None
        )

        def excluded(kind):
            """What either side excludes stays out."""
            return [*(tools_config.get(kind) or []), *(kwargs.get(kind) or [])]

        exclude_tools = excluded("exclude_tools")
        exclude_categories = excluded("exclude_categories")
        include_tools = kwargs.get("include_tools") or tools_config.get(
            "include_tools", []
        )
        include_tool_types = kwargs.get("include_tool_types") or tools_config.get(
            "include_tool_types", []
        )
        exclude_tool_types = excluded("exclude_tool_types")

        # Loading a Profile selects a complete tool universe.  Clear the previous
        # selection before loading Profile sources so ``include_tools`` merge mode
        # cannot accidentally retain tools selected by an earlier Profile.
        self.all_tools = []
        self.all_tool_dict = {}
        self.tool_category_dicts = {}
        self._excluded_api_key_tools = {}
        self._excluded_api_key_tool_configs = {}
        self._excluded_any_api_key_tools = {}
        self._gated_tool_records = {}
        self._excluded_opt_in_tools = {}
        self.callable_functions = {}
        self._credential_instance_cache.clear()

        # Load tools from external sources declared in the Profile
        sources = config.get("sources", [])
        if sources:
            self._load_tools_from_sources(loader, sources)

        # Load tools with merged configuration
        self.load_tools(
            tool_type=tool_type,
            exclude_tools=exclude_tools,
            exclude_categories=exclude_categories,
            include_tools=include_tools,
            tools_file=tools_file_param,  # KEY FIX: Pass tools_file
            tool_config_files=kwargs.get("tool_config_files"),
            include_tool_types=include_tool_types,
            exclude_tool_types=exclude_tool_types,
            _apply_profile_defaults=False,
        )

        # Store the configuration for reference
        self._current_profile_config = config
        self._current_profile_source = (uri, _merge_workspace)

        # Apply additional configurations (LLM, hooks, etc.)
        try:
            # Apply log level if present
            log_level = config.get("log_level")
            if log_level:
                self._apply_log_level_config(log_level)

            # Apply cache configuration if present
            cache_config = config.get("cache")
            if cache_config:
                self._apply_cache_config(cache_config)

            # Apply LLM configuration if present
            llm_config = config.get("llm_config")
            if llm_config:
                self._apply_llm_config(llm_config)

            # Apply hooks configuration if present
            hooks_config = config.get("hooks")
            if hooks_config:
                self._apply_hooks_config(hooks_config)

            # Store metadata
            self._store_profile_metadata(config)

        except Exception as e:
            # Use print since logging might not be available
            print(f"⚠️  Failed to apply Profile configurations: {e}")

        return config

    def _apply_log_level_config(self, log_level: str):
        """Apply log level from Profile config."""
        try:
            import logging

            logging.getLogger("tooluniverse").setLevel(
                getattr(logging, log_level, logging.INFO)
            )
            self.logger.debug(f"Profile set log level: {log_level}")
        except Exception as e:
            self.logger.warning(f"Failed to apply log_level config: {e}")

    def _apply_cache_config(self, cache_config: Dict[str, Any]):
        """Reconfigure the cache manager from Profile cache settings.

        Only the keys present in cache_config are changed; omitted keys keep
        their current values.
        """
        try:
            current = self.cache_manager
            enabled = cache_config.get("enabled", current.enabled)
            memory_size = cache_config.get("memory_size", current.memory.max_size)
            ttl = cache_config.get("ttl", current.default_ttl)
            ttl = ttl if ttl != 0 else None
            persist = cache_config.get("persist", current.persistent is not None)
            if (enabled, memory_size, ttl, persist) == (
                current.enabled,
                current.memory.max_size,
                current.default_ttl,
                current.persistent is not None,
            ):
                return

            # Determine persistent path — reuse existing path if persist stays on
            if persist:
                persistent_path = (
                    current.persistent.path if current.persistent is not None else None
                )
            else:
                persistent_path = None

            self.cache_manager = ResultCacheManager(
                memory_size=memory_size,
                persistent_path=persistent_path,
                enabled=enabled,
                persistence_enabled=persist,
                singleflight=current.singleflight is not None,
                default_ttl=ttl,
            )
            current.close()
            self.logger.debug(
                f"Cache reconfigured: enabled={enabled}, memory_size={memory_size}, "
                f"ttl={ttl}, persist={persist}"
            )
        except Exception as e:
            self.logger.warning(f"Failed to apply cache config: {e}")

    def _apply_llm_config(self, llm_config: Dict[str, Any]):
        """
        Apply LLM configuration from Profile.

        Args:
            llm_config: LLM configuration dictionary
        """
        try:
            import os

            # Store LLM configuration
            self._profile_llm_config = llm_config

            # Set environment variables for LLM configuration
            # Set configuration mode
            mode = llm_config.get("mode", "default")
            os.environ["TOOLUNIVERSE_LLM_CONFIG_MODE"] = mode

            # Set default provider
            if "default_provider" in llm_config:
                os.environ["TOOLUNIVERSE_LLM_DEFAULT_PROVIDER"] = llm_config[
                    "default_provider"
                ]

            # Set model mappings
            models = llm_config.get("models", {})
            for task, model in models.items():
                env_var = f"TOOLUNIVERSE_LLM_MODEL_{task.upper()}"
                os.environ[env_var] = model

            # Set temperature
            temperature = llm_config.get("temperature")
            if temperature is not None:
                os.environ["TOOLUNIVERSE_LLM_TEMPERATURE"] = str(temperature)

            # Note: max_tokens is handled by LLM client automatically, not needed here

            print(
                f"🤖 LLM configuration applied: {llm_config.get('default_provider', 'unknown')}"
            )

        except Exception as e:
            print(f"⚠️  Failed to apply LLM configuration: {e}")

    def _apply_hooks_config(self, hooks_config: List[Dict[str, Any]]):
        """
        Apply hooks configuration from Profile.

        Args:
            hooks_config: Hooks configuration list
        """
        try:
            # A Profile calls a hook's settings `config`; HookManager, `hook_config`
            hook_config = {
                "hooks": [
                    {**hook, "hook_config": hook["config"]}
                    if "config" in hook and "hook_config" not in hook
                    else hook
                    for hook in hooks_config
                ]
            }

            self.hook_manager = HookManager(hook_config, self)
            self.hooks_enabled = True
            print(f"🔗 Hooks configuration applied: {len(hooks_config)} hooks")

        except Exception as e:
            print(f"⚠️  Failed to apply hooks configuration: {e}")

    def _store_profile_metadata(self, config: Dict[str, Any]):
        """
        Store Profile metadata for reference.

        Args:
            config: Profile configuration dictionary
        """
        try:
            # Store metadata
            self._profile_metadata = {
                "name": config.get("name"),
                "version": config.get("version"),
                "description": config.get("description"),
                "tags": config.get("tags", []),
                "required_env": config.get("required_env", []),
            }

            # Check for missing environment variables
            if config.get("required_env"):
                missing_env = [
                    env for env in config["required_env"] if not os.getenv(env)
                ]
                if missing_env:
                    print(f"⚠️  Missing environment variables: {', '.join(missing_env)}")

        except Exception as e:
            print(f"⚠️  Failed to store Profile metadata: {e}")

    def get_profile_llm_config(self) -> Optional[Dict[str, Any]]:
        """
        Get the current Profile LLM configuration.

        Returns:
            LLM configuration dictionary or None if not set
        """
        return getattr(self, "_profile_llm_config", None)

    def get_profile_metadata(self) -> Optional[Dict[str, Any]]:
        """
        Get the current Profile metadata.

        Returns:
            Profile metadata dictionary or None if not set
        """
        return getattr(self, "_profile_metadata", None)
