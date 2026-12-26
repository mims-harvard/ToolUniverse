from importlib.metadata import version, PackageNotFoundError
import importlib
import importlib.util
import os
from typing import TYPE_CHECKING, Any, Optional, List

_TRUTHY_VALUES = {"true", "1", "yes"}
_LIGHT_IMPORT = (
    os.getenv("TOOLUNIVERSE_LIGHT_IMPORT", "false").lower() in _TRUTHY_VALUES
)

# Configure MPS safeguards before torch is imported anywhere. Individual tools
# select their own explicit device; changing PyTorch's process-wide default here
# can break unrelated CPU/GPU tools sharing the same process.
os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.0")
os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")

# Allow installed sub-packages (e.g. tooluniverse-circuit) to contribute
# modules into the tooluniverse namespace even when the main package is
# installed in editable mode (pip install -e).
from pkgutil import extend_path

__path__ = extend_path(__path__, __name__)

from .credentials import credential_context, current_credentials, get_credential

if not _LIGHT_IMPORT:
    from .execute_function import ToolUniverse
    from .base_tool import BaseTool
    from .default_config import default_tool_files

from .tool_registry import (
    register_tool,
    get_tool_registry,
    get_tool_class_lazy,
    auto_discover_tools,
)
from .mcp_tool_registry import remote_tool, register_remote_tool

# Version information. The MCPB bundle installs as "tooluniverse-mcpb-native"
# (Pattern 2: bundled source, no PyPI dep), and running straight from source
# has no installed metadata at all — so fall back gracefully in both cases.
try:
    __version__ = version("tooluniverse")
except PackageNotFoundError:
    try:
        __version__ = version("tooluniverse-mcpb-native")
    except PackageNotFoundError:
        __version__ = "0.0.0+source"

# Check if lazy loading is enabled
LAZY_LOADING_ENABLED = (
    os.getenv("TOOLUNIVERSE_LAZY_LOADING", "true").lower() in _TRUTHY_VALUES
)

# Import MCP functionality (but don't patch yet to avoid circular imports)
if not _LIGHT_IMPORT:
    try:
        from .mcp_integration import _patch_tooluniverse

        _MCP_PATCH_AVAILABLE = True
    except ImportError:
        # MCP functionality not available
        _MCP_PATCH_AVAILABLE = False
        _patch_tooluniverse = None


if TYPE_CHECKING:
    # Loaded on demand below; type checkers read the names from here.
    from .http_client import ToolUniverseClient
    from .profile import (
        PROFILE_SCHEMA,
        ProfileLoader,
        validate_profile_config,
        validate_with_schema,
        validate_yaml_file_with_schema,
        validate_yaml_format_by_template,
    )
    from .smcp import SMCP, create_smcp_server

# SMCP is the MCP server. Importing it brings in FastMCP and the MCP SDK, about
# half the memory and time of ``import tooluniverse``, which only a process that
# serves MCP needs. ``__getattr__`` below imports it when one of these is asked for.
_SMCP_NAMES = ("SMCP", "create_smcp_server", "_SMCP_AVAILABLE")


def _load_smcp_name(name: str) -> Any:
    """Import the MCP server on first use, or stand in for it without FastMCP."""
    try:
        from .smcp import SMCP, create_smcp_server

        available = True
    except ImportError:
        available = False

        class SMCP:  # type: ignore[no-redef]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                raise ImportError(
                    "SMCP requires FastMCP. Install with: pip install fastmcp"
                )

        def create_smcp_server(
            name: str = "SMCP Server",
            tool_categories: Optional[List[str]] = None,
            search_enabled: bool = True,
            **kwargs: Any,
        ) -> SMCP:
            raise ImportError(
                "SMCP requires FastMCP. Install with: pip install fastmcp"
            )

    # setdefault, so two threads asking at once are given the same objects.
    names = globals()
    names.setdefault("SMCP", SMCP)
    names.setdefault("create_smcp_server", create_smcp_server)
    names.setdefault("_SMCP_AVAILABLE", available)
    return names[name]


# The HTTP client brings in requests, which a process needs only once it calls a
# web service. Served by ``__getattr__`` in the same way.
_HTTP_CLIENT_NAMES = ("ToolUniverseClient", "_HTTP_CLIENT_AVAILABLE")


def _load_http_client_name(name: str) -> Any:
    """Import the HTTP client on first use, or stand in for it without requests."""
    try:
        from .http_client import ToolUniverseClient

        available = True
    except ImportError:
        available = False

        class ToolUniverseClient:  # type: ignore[no-redef]
            def __init__(self, *args: Any, **kwargs: Any) -> None:
                raise ImportError(
                    "HTTP Client requires requests and pydantic. "
                    "Install with: pip install tooluniverse[client]"
                )

    names = globals()
    names.setdefault("ToolUniverseClient", ToolUniverseClient)
    names.setdefault("_HTTP_CLIENT_AVAILABLE", available)
    return names[name]


# Other public names, imported from their module when first asked for. The first
# three are already imported above unless this is a light import.
_LAZY_NAMES = {
    "ToolUniverse": ".execute_function",
    "BaseTool": ".base_tool",
    "default_tool_files": ".default_config",
    "ProfileLoader": ".profile",
    "validate_profile_config": ".profile",
    "validate_with_schema": ".profile",
    "validate_yaml_file_with_schema": ".profile",
    "validate_yaml_format_by_template": ".profile",
    "PROFILE_SCHEMA": ".profile",
}


def _import_own_submodule(name: str) -> Any:
    """
    Resolve ``name`` as a submodule of this package, or return None.

    ``importlib.util.find_spec`` is consulted first so that a module which
    exists but fails to import is told apart from a name that is not a module
    at all: the first re-raises, matching what Python's own import machinery
    would report, and only the second falls through to the tool registry.
    ``find_spec`` searches ``__path__``, so modules contributed by installed
    sub-packages resolve here too.
    """
    if name.startswith("_"):
        return None
    qualified = f"{__name__}.{name}"
    try:
        spec = importlib.util.find_spec(qualified)
    except (ImportError, AttributeError, ValueError):
        return None
    if spec is None:
        return None
    module = importlib.import_module(f".{name}", __name__)
    globals()[name] = module
    return module


def __getattr__(name: str) -> Any:
    """
    Dynamic dispatch for tool classes.
    This replaces the manual _LazyImportProxy list.
    """
    # inspect, doctest, notebooks and others probe any object for optional
    # double-underscore attributes. No tool has such a name.
    if name.startswith("__") and name.endswith("__"):
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

    # Resolve a public symbol from its owning module instead of treating it as a
    # scientific tool and triggering a noisy full-package discovery. Cache it so
    # subsequent imports are ordinary.
    if name in _LAZY_NAMES:
        module = importlib.import_module(_LAZY_NAMES[name], __name__)
        value = getattr(module, name)
        globals()[name] = value
        return value
    if name in _SMCP_NAMES:
        return _load_smcp_name(name)
    if name in _HTTP_CLIENT_NAMES:
        return _load_http_client_name(name)

    # 1. A submodule of this package is a module, not a scientific tool.
    # Resolve it as one before consulting the tool registry. Looking a module
    # name up as a tool name always misses, and get_tool_class_lazy then reads
    # the source of every tool module to be sure. No registered tool name is
    # also a submodule name (tool names are class names, submodules are
    # snake_case), which
    # tests/unit/test_a_submodule_name_is_never_a_tool_name.py asserts, so
    # this cannot shadow a tool.
    module = _import_own_submodule(name)
    if module is not None:
        return module

    # 2. Try to get it from the tool registry (lazy or eager)
    # The registry knows about all tools via AST discovery or manual registration
    tool_class = get_tool_class_lazy(name)
    if tool_class:
        return tool_class

    # 3. If not found, raise AttributeError standard behavior
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> List[str]:
    """
    Dynamic directory listing.
    Includes standard globals plus all available tools.
    """
    global_names = set(globals().keys())
    tool_names = set(auto_discover_tools(lazy=True).keys())
    return sorted(global_names | tool_names | set(__all__))


# If lazy loading is disabled, eagerly import all tool modules so they
# are immediately available via the registry.
if not _LIGHT_IMPORT and not LAZY_LOADING_ENABLED:
    auto_discover_tools(lazy=False)


__all__ = [
    "__version__",
    "ToolUniverse",
    "BaseTool",
    "credential_context",
    "current_credentials",
    "get_credential",
    "register_tool",
    "remote_tool",
    "register_remote_tool",
    "get_tool_registry",
    "SMCP",
    "create_smcp_server",
    "ToolUniverseClient",
    "default_tool_files",
    "ProfileLoader",
    "validate_profile_config",
    "validate_with_schema",
    "validate_yaml_file_with_schema",
    "validate_yaml_format_by_template",
    "PROFILE_SCHEMA",
]


# Add tools to __all__ so `from tooluniverse import *` works
# This requires discovering tools first
if not _LIGHT_IMPORT:
    try:
        # Just get the names without importing modules if possible (lazy)
        _registry = auto_discover_tools(lazy=True)
        __all__.extend(list(_registry.keys()))
    except Exception:
        pass

# Apply MCP patches after all imports are complete to avoid circular imports
if not _LIGHT_IMPORT and _MCP_PATCH_AVAILABLE and _patch_tooluniverse is not None:
    _patch_tooluniverse(ToolUniverse)
