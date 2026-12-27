"""Simplified tool registry for automatic tool discovery and registration."""

import importlib
import sys
import pkgutil
import os
import logging
import re
from pathlib import Path
from typing import Dict, Optional

# Initialize logger for this module
logger = logging.getLogger("ToolRegistry")

# Detect this module's package prefix (e.g. "tooluniverse" or "src.tooluniverse")
# so that lazy imports use the same namespace as the running code.
_PKG = __name__.rsplit(".", 1)[0]

# Global registries
_tool_registry = {}
_config_registry = {}
_list_config_registry: list = []  # Flat list of configs from sub-packages
_lazy_registry: Dict[str, str] = {}  # Maps tool names to module names
_discovery_completed = False
_lazy_cache = {}
# Names that no tool module defines; see _import_modules_defining().
_names_not_found: set = set()

# Global error tracking
_TOOL_ERRORS = {}

# Tracks which entry-point plugins have already been fully processed so that
# _discover_entry_point_plugins() is idempotent even if called multiple times.
_discovered_plugin_names: set = set()


def _extract_missing_package(error_msg: str) -> Optional[str]:
    """Extract package name from ImportError."""
    match = re.search(r"No module named ['\"]([^'\"]+)['\"]", error_msg)
    if match:
        return match.group(1).split(".")[0]
    return None


def mark_tool_unavailable(tool_name: str, error: Exception, module: str = None):
    """Record tool failure."""
    _TOOL_ERRORS[tool_name] = {
        "error": str(error),
        "error_type": type(error).__name__,
        "module": module,
        "missing_package": _extract_missing_package(str(error)),
    }


def get_tool_errors() -> dict:
    """Get all tool errors."""
    return _TOOL_ERRORS.copy()


# Fields load_tools() reads from every config: accepted types, and whether null is
# read as "not given". A value outside these used to end the whole load.
_SCALAR = (str, int, float)
_STRINGS = (list, tuple, set, str)
_CONFIG_FIELDS = {
    "original_name": (str, False),
    "type": (_SCALAR, True),
    "category": (_SCALAR, True),
    "source_file": (str, True),
    "opt_in_env": (str, True),
    "mcp_annotations": (dict, False),
    "aliases": (_STRINGS, True),
    "required_api_keys": (_STRINGS, False),
    "optional_api_keys": (_STRINGS, True),
}


def _config_problem(config) -> Optional[str]:
    """Say why ``config`` cannot be in the catalogue, or None when it can."""
    if not isinstance(config, dict):
        return f"is not an object but {type(config).__name__}"
    for field in ("name", "description"):
        if field not in config:
            return f'has no "{field}"'
        if not isinstance(config[field], str):
            return f'has a "{field}" that is not a string but {type(config[field]).__name__}'
    if not config["name"].strip():
        return 'has an empty "name"'
    for field, (types, null_ok) in _CONFIG_FIELDS.items():
        if field not in config or (null_ok and config[field] is None):
            continue
        value = config[field]
        if not isinstance(value, types):
            return f'has "{field}" of the wrong type ({type(value).__name__})'
        if types is _STRINGS and not all(isinstance(item, str) for item in value):
            return f'has "{field}" with entries that are not strings'
    return None


def usable_tool_configs(configs, source, log=logger) -> list:
    """
    Return the tool configs of one user file that the catalogue can hold.

    ``configs`` is what the file contains: one config or a list of them. The rest is
    skipped with one warning that names ``source``, so that a mistake in one user
    file costs only the tools it describes and not the whole catalogue.
    """
    if isinstance(configs, dict):
        configs = [configs]
    if not isinstance(configs, (list, tuple)):
        log.warning(
            f"Skipped {source}: expected a tool config or a list of them, "
            f"found {type(configs).__name__}"
        )
        return []
    usable, problems = [], []
    for number, config in enumerate(configs, 1):
        if isinstance(config, dict) and "name" not in config and "tool_name" in config:
            config["name"] = config.pop("tool_name")
        problem = _config_problem(config)
        if problem is None:
            usable.append(config)
            continue
        name = config.get("name") if isinstance(config, dict) else None
        label = f" ('{name}')" if name and isinstance(name, str) else ""
        problems.append(f"entry {number}{label} {problem}")
    if problems:
        more = f"; and {len(problems) - 5} more" if len(problems) > 5 else ""
        log.warning(
            f"Skipped {len(problems)} of {len(configs)} tool config(s) in {source}: "
            f"{'; '.join(problems[:5])}{more}"
        )
    return usable


def register_tool(tool_type_name=None, config=None):
    """
    Decorator to automatically register tool classes and their configs.

    Usage:
        @register_tool('CustomToolName', config={...})
        class MyTool:
            pass
    """

    def decorator(cls):
        name = tool_type_name or cls.__name__
        _tool_registry[name] = cls

        if config is not None and usable_tool_configs(
            config,
            getattr(sys.modules.get(cls.__module__), "__file__", cls.__module__),
        ):
            # Add MCP annotations to config if it's a dict
            if isinstance(config, dict):
                from .tool_defaults import add_annotations_to_tool_config

                # Ensure config has type field for annotation calculation
                if "type" not in config:
                    config["type"] = name
                add_annotations_to_tool_config(config)

            _config_registry[name] = config
            logger.info(f"Registered tool with config: {name}")
        else:
            logger.debug(f"Registered tool: {name} -> {cls.__name__}")

        return cls

    return decorator


def register_external_tool(tool_name, tool_class):
    """Allow external registration of tool classes."""
    _tool_registry[tool_name] = tool_class
    logger.info(f"Externally registered tool: {tool_name}")


def register_config(tool_type_name, config):
    """Register a config for a tool type."""
    if not usable_tool_configs(config, f"the config for tool type '{tool_type_name}'"):
        return
    # Add MCP annotations to config if it's a dict
    if isinstance(config, dict):
        from .tool_defaults import add_annotations_to_tool_config

        # Ensure config has type field for annotation calculation
        if "type" not in config:
            config["type"] = tool_type_name
        add_annotations_to_tool_config(config)

    _config_registry[tool_type_name] = config
    logger.info(f"Registered config for: {tool_type_name}")


def get_tool_registry():
    """Get a copy of the current tool registry."""
    return _tool_registry.copy()


def get_config_registry():
    """Get a copy of the current config registry."""
    return _config_registry.copy()


def register_tool_configs(configs: list):
    """
    Register a list of tool configs from a sub-package (e.g. tooluniverse-circuit).

    Sub-package ``__init__.py`` files call this to make their JSON configs
    discoverable by ``ToolUniverse.load_tools()`` without requiring any
    entries in ``default_config.py``.

    Args:
        configs: List of tool config dicts, each containing at least a ``name`` key.
    """
    from .tool_defaults import add_annotations_to_tool_config

    source = sys._getframe(1).f_globals.get("__file__", "register_tool_configs()")
    configs = usable_tool_configs(configs, source)
    for config in configs:
        add_annotations_to_tool_config(config)
        _list_config_registry.append(config)
    logger.info(f"Registered {len(configs)} sub-package tool configs")


def get_list_config_registry() -> list:
    """Return the flat list of configs registered by sub-packages."""
    return _list_config_registry.copy()


def clear_lazy_cache():
    """Clear the module-level lazy import cache.

    Built-in tool modules (in ``src/tooluniverse/tools/``) are cached after
    their first import.  Call this function in development environments when
    you have edited a built-in tool module and want the changes to take effect
    without restarting the process.  After calling this, the next access to the
    tool will re-import its module from disk.

    Note: this does NOT affect workspace user tool files; those are handled
    separately via mtime tracking in ``_import_user_python_tools()``.

    Example::

        from tooluniverse.tool_registry import clear_lazy_cache
        clear_lazy_cache()
        tu.refresh_tools()
    """
    _lazy_cache.clear()
    _names_not_found.clear()
    logger.debug(
        "Lazy import cache cleared; built-in tool modules will be re-imported on next access."
    )


def lazy_import_tool(tool_name):
    """
    Lazily import a tool by name without importing all tool modules.
    Only imports the specific module containing the requested tool.
    """
    global _tool_registry, _lazy_registry, _lazy_cache  # noqa: PLW0603

    # If tool is already in registry, return it
    if tool_name in _tool_registry:
        return _tool_registry[tool_name]

    # If we have a lazy mapping for this tool, import its module
    if tool_name in _lazy_registry:
        module_name = _lazy_registry[tool_name]

        # Ensure we have the full module path using the same package prefix
        # as this registry module itself (handles both "tooluniverse." and
        # "src.tooluniverse." namespaces in editable/dev installs).
        if not module_name.startswith(_PKG + "."):
            full_module_name = f"{_PKG}.{module_name}"
        else:
            full_module_name = module_name

        # Only import if we haven't cached this module yet
        module = _lazy_cache.get(full_module_name)
        if module is None:
            try:
                logger.debug(
                    f"Lazy importing module: {full_module_name} for tool: {tool_name}"
                )
                module = importlib.import_module(full_module_name)
                _lazy_cache[full_module_name] = module
                logger.debug(f"Successfully imported module: {full_module_name}")

            except ImportError as e:
                logger.warning(f"Failed to lazy import {full_module_name}: {e}")
                mark_tool_unavailable(tool_name, e, full_module_name)
                # Remove this bad mapping so we don't try again
                del _lazy_registry[tool_name]
                return None
            except Exception as e:
                logger.warning(f"Failed to load {full_module_name}: {e}")
                mark_tool_unavailable(tool_name, e, full_module_name)
                del _lazy_registry[tool_name]
                return None

        # Check if the tool is in the registry
        if tool_name in _tool_registry:
            return _tool_registry[tool_name]

        # Fallback: Check if the tool class exists directly in the module
        # This handles cases where @register_tool("Alias") is used, but we are looking
        # for the class name itself (e.g. MonarchTool vs Monarch), which AST discovery found.
        if hasattr(module, tool_name):
            tool_class = getattr(module, tool_name)
            # Optionally cache it in registry for next time?
            # _tool_registry[tool_name] = tool_class
            return tool_class

        logger.warning(
            f"Tool {tool_name} not found in module {full_module_name} (registry or attribute)"
        )

    # If still not found after lazy loading attempt, return None
    # Don't fall back to full discovery as that defeats the purpose of lazy loading
    logger.debug(f"Tool {tool_name} not found in lazy registry")
    return None


# Directories and files skipped during AST-based tool discovery. Defined at
# module scope so the discovery scan and its cache fingerprint iterate over
# exactly the same set of files and can never drift apart.
_AST_EXCLUDED_DIRS = {
    "tools",
    "space",
    "data",
    "compose_scripts",
    "cache",
    "remote",
    "scripts",
    "__pycache__",
    "tests",
    "venv",
    "build",
    "dist",
    ".git",
    ".idea",
    ".vscode",
}
_AST_SKIP_FILES = {
    "__init__.py",
    "main.py",
    "generate_tools.py",
    "conftest.py",
    "setup.py",
}

# Bump when the discovery logic below changes, so an older process's cache
# entry (keyed by this value) is treated as a miss instead of trusted.
_AST_CACHE_FORMAT = "1"
_AST_CACHE_DISABLED = os.getenv(
    "TOOLUNIVERSE_DISABLE_AST_CACHE", "false"
).strip().lower() in {"true", "1", "yes"}


def _iter_ast_candidate_files(package_path):
    """Yield absolute paths of the ``.py`` files AST discovery inspects.

    The scan and its cache fingerprint share this generator, so a change to the
    file-selection rules updates both at once. Iteration follows ``os.walk``
    order, which the scan relies on for its last-file-wins tie-break between two
    files that define the same tool name.
    """
    for root, dirs, files in os.walk(package_path):
        # Modify dirs in-place to skip excluded directories
        dirs[:] = [d for d in dirs if d not in _AST_EXCLUDED_DIRS]
        for file in files:
            if not file.endswith(".py"):
                continue
            if file in _AST_SKIP_FILES:
                continue
            yield os.path.join(root, file)


def _discover_from_ast():
    """
    Discover tools by parsing AST of files in the package.
    Returns: Dict[tool_name, module_name]
    """
    import ast
    import tooluniverse

    mapping = {}
    try:
        package_path = tooluniverse.__path__[0]
    except (ImportError, AttributeError):
        logger.warning("Cannot import tooluniverse package for AST discovery")
        return {}

    logger.debug(f"AST scanning directory: {package_path}")

    for file_path in _iter_ast_candidate_files(package_path):
        file = os.path.basename(file_path)

        # Determine if this is an explicit tool file (legacy naming convention)
        is_explicit_tool_file = (
            file.endswith("_tool.py")
            or file.endswith("_tools.py")
            or file in ["compose_tool.py", "agentic_tool.py"]
        )

        # Determine module name relative to tooluniverse package
        rel_path = os.path.relpath(file_path, package_path)
        module_name = os.path.splitext(rel_path)[0].replace(os.sep, ".")

        try:
            with open(file_path, "r", encoding="utf-8") as f:
                try:
                    node = ast.parse(f.read())
                    for n in node.body:
                        if isinstance(n, ast.ClassDef):
                            # Skip private classes
                            if n.name.startswith("_"):
                                continue

                            has_registered_alias = False

                            for decorator in n.decorator_list:
                                if not isinstance(decorator, ast.Call):
                                    continue
                                func = decorator.func
                                is_register_tool = (
                                    isinstance(func, ast.Name)
                                    and func.id == "register_tool"
                                ) or (
                                    isinstance(func, ast.Attribute)
                                    and func.attr == "register_tool"
                                )
                                if not is_register_tool:
                                    continue
                                has_registered_alias = True
                                if decorator.args:
                                    arg = decorator.args[0]
                                    if isinstance(arg, ast.Constant) and isinstance(
                                        arg.value, str
                                    ):
                                        mapping[arg.value] = module_name

                            if has_registered_alias or is_explicit_tool_file:
                                mapping[n.name] = module_name

                except SyntaxError:
                    logger.warning(f"Syntax error parsing {file_path}")
        except Exception as e:
            logger.warning(f"Error reading {file_path}: {e}")

    return mapping


def _ast_cache_fingerprint(package_path):
    """Return a content hash of every file AST discovery reads, or ``None``.

    Byte-for-byte identical candidate files guarantee an identical parse and so
    an identical discovery mapping; keying the cache on this hash makes a hit
    indistinguishable from re-running the scan, unlike an mtime/size heuristic.
    Returns ``None`` -- forcing an uncached scan -- if any file cannot be read.
    """
    import hashlib

    try:
        paths = sorted(_iter_ast_candidate_files(package_path))
    except OSError:
        return None
    digest = hashlib.blake2b()
    digest.update(_AST_CACHE_FORMAT.encode())
    digest.update(b"\0")
    try:
        for path in paths:
            with open(path, "rb") as f:
                data = f.read()
            rel = os.path.relpath(path, package_path)
            digest.update(rel.encode("utf-8", "surrogatepass"))
            digest.update(b"\0")
            digest.update(hashlib.blake2b(data).digest())
            digest.update(b"\0")
    except OSError:
        return None
    return digest.hexdigest()


def _ast_stat_signature(package_path):
    """Return a hash of the names, times and sizes of the files, or ``None``.

    Ten times cheaper than the content hash, which it stands in for while no
    file was touched. ``None`` means "compare the contents": a file cannot be
    read, or changed so recently that a second change could leave the same times.
    """
    import hashlib
    import time

    found = []
    newest = 0
    try:
        for path in _iter_ast_candidate_files(package_path):
            st = os.stat(path)
            newest = max(newest, st.st_mtime_ns, st.st_ctime_ns)
            rel = os.path.relpath(path, package_path)
            found.append((rel, st.st_mtime_ns, st.st_ctime_ns, st.st_size))
    except OSError:
        return None
    if newest > time.time_ns() - 2_000_000_000:
        return None
    found.sort()
    text = _AST_CACHE_FORMAT + repr(found)
    return hashlib.blake2b(text.encode("utf-8", "surrogatepass")).hexdigest()


def _ast_cache_file(package_path):
    """Path of the discovery-cache file for this package location."""
    import hashlib
    from .utils import get_user_cache_dir

    key = hashlib.blake2b(
        os.path.realpath(package_path).encode("utf-8", "surrogatepass")
    ).hexdigest()[:16]
    return os.path.join(get_user_cache_dir(), "discovery", f"ast_{key}.json")


def _load_ast_cache(package_path, fingerprint, key="fingerprint"):
    """Return the cached mapping iff it was written for ``fingerprint``.

    ``key="stat"`` compares the stat signature instead of the content hash.
    """
    import json

    path = _ast_cache_file(package_path)
    try:
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get(key) != fingerprint:
        return None
    mapping = payload.get("mapping")
    if not isinstance(mapping, dict):
        return None
    # Guard against a hand-edited or corrupt file: values must be the
    # module-name strings _discover_from_ast produces.
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in mapping.items()):
        return None
    return mapping


def _store_ast_cache(package_path, fingerprint, mapping, stat_signature=None):
    """Write the mapping atomically; a filesystem failure is non-fatal."""
    import json
    import tempfile

    path = _ast_cache_file(package_path)
    directory = os.path.dirname(path)
    try:
        os.makedirs(directory, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix="ast_", suffix=".tmp", dir=directory)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                payload = {"fingerprint": fingerprint, "mapping": mapping}
                if stat_signature is not None:
                    payload["stat"] = stat_signature
                json.dump(payload, f)
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
    except OSError as exc:
        logger.debug(f"Could not write AST discovery cache: {exc}")


def _discover_from_ast_cached():
    """``_discover_from_ast`` with a cross-process, content-addressed cache.

    A cached mapping is returned when no candidate file was touched since the
    cache was written (names, times and sizes), or else when every one is still
    byte-for-byte the same: an install that was copied keeps its cache. Any
    missing, stale, corrupt or unwritable cache transparently falls back to the
    uncached scan. Set ``TOOLUNIVERSE_DISABLE_AST_CACHE=1`` to always scan.
    """
    if _AST_CACHE_DISABLED:
        return _discover_from_ast()

    import tooluniverse

    try:
        package_path = tooluniverse.__path__[0]
    except (ImportError, AttributeError):
        return _discover_from_ast()

    # Taken before the files are read, so a change made meanwhile is noticed.
    stat_signature = _ast_stat_signature(package_path)
    if stat_signature is not None:
        cached = _load_ast_cache(package_path, stat_signature, key="stat")
        if cached is not None:
            return cached

    fingerprint = _ast_cache_fingerprint(package_path)
    if fingerprint is None:
        return _discover_from_ast()

    cached = _load_ast_cache(package_path, fingerprint)
    if cached is not None:
        logger.debug("AST discovery cache hit; skipping per-file parse.")
        if stat_signature is not None:
            _store_ast_cache(package_path, fingerprint, cached, stat_signature)
        return cached

    mapping = _discover_from_ast()
    _store_ast_cache(package_path, fingerprint, mapping, stat_signature)
    return mapping


def build_lazy_registry(package_name=None):
    """
    Build a mapping of tool names to module names.
    Prioritizes pre-computed static registry (for bundles/frozen envs).
    Falls back to AST analysis if static registry is missing.
    """
    global _lazy_registry  # noqa: PLW0603

    if package_name is None:
        package_name = "tooluniverse"

    # 1. Try to load pre-computed static registry (for frozen environments)
    try:
        from tooluniverse._lazy_registry_static import STATIC_LAZY_REGISTRY

        logger.debug(
            f"Loaded static lazy registry with {len(STATIC_LAZY_REGISTRY)} classes."
        )
        _lazy_registry.update(STATIC_LAZY_REGISTRY)

        # Supplement with AST discovery so newly-added tool files (not yet in the
        # static registry) are automatically found without requiring a manual rebuild.
        ast_mappings = _discover_from_ast_cached()
        new_from_ast = 0
        for tool_name, module_name in ast_mappings.items():
            if tool_name not in _lazy_registry:
                _lazy_registry[tool_name] = module_name
                new_from_ast += 1
        if new_from_ast:
            logger.debug(
                f"AST discovery added {new_from_ast} tool(s) not in static registry."
            )

        # Still auto-import sub-packages so their __init__.py files can register
        # configs even when the static registry is used (e.g. tooluniverse[circuit]).
        _auto_import_subpackages(package_name)
        # Discover entry-point plugins (new-style external packages).
        _discover_entry_point_plugins()
        return _lazy_registry.copy()
    except ImportError:
        logger.debug("No static lazy registry found. Proceeding with AST discovery.")

    logger.debug(f"Building lazy registry using AST for package: {package_name}")

    # 2. Use AST-based discovery as the primary source of truth (dev environment)
    ast_mappings = _discover_from_ast_cached()

    for tool_name, module_name in ast_mappings.items():
        _lazy_registry[tool_name] = module_name

    # 3. Auto-import installed tooluniverse sub-packages so their __init__.py
    #    files can call register_tool_configs() and populate _list_config_registry.
    #    We import them here (after AST scan) to avoid circular imports during scan.
    _auto_import_subpackages(package_name)

    # 4. Discover entry-point plugins (new-style flat packages).
    _discover_entry_point_plugins()

    logger.info(
        f"Built lazy registry: {len(_lazy_registry)} classes discovered via AST (no modules imported)"
    )
    return _lazy_registry.copy()


def _read_profile_yaml(directory, context: str = "") -> dict:
    """
    Read ``profile.yaml`` from *directory* if it exists.

    Logs the pack name/description at INFO level so users can see which
    tool packs were loaded.  Also logs a WARNING for any ``required_env``
    variables that are missing from the environment — this is the earliest
    point at which a user can be told "you need DIGIKEY_CLIENT_ID".

    Returns the parsed config dict (empty dict if no file or parse error).
    """
    profile_file = Path(directory) / "profile.yaml"
    if not profile_file.exists():
        return {}

    try:
        import yaml

        with open(profile_file, "r", encoding="utf-8") as _f:
            config = yaml.safe_load(_f) or {}
        if not isinstance(config, dict):
            raise ValueError(f"expected a mapping, found {type(config).__name__}")
    except Exception as exc:
        logger.debug(f"{context}: could not read profile.yaml: {exc}")
        return {}

    # Only read for the log lines below; load_profile() reports what is wrong here.
    name = config.get("name", "")
    description = str(config.get("description") or "").strip()
    label = f"{name} — {description}" if description else name
    if label:
        logger.info(f"Tool pack loaded: {label} ({context})")

    required_env = config.get("required_env")
    if not isinstance(required_env, list):
        required_env = []
    missing = [str(var) for var in required_env if not os.environ.get(str(var))]
    if missing:
        # Feature-23B-06: downgrade to DEBUG so the circuit/plugin env-var notice
        # does not spam every `tu` invocation (including `tu --help`).
        # The tools affected are already excluded from the loaded registry;
        # a summary INFO-level message is emitted by execute_function.py.
        logger.debug(f"{context} requires env var(s) not set: {', '.join(missing)}")

    return config


def reset_plugin_discovery():
    """Clear the set of already-discovered plugin names.

    Call this before ``build_lazy_registry()`` (or ``refresh_tools()``) when a
    new plugin package has been installed in the current process and you want
    ``_discover_entry_point_plugins()`` to pick it up without restarting.
    """
    _discovered_plugin_names.clear()
    logger.debug(
        "Plugin discovery cache cleared; next scan will re-discover all plugins."
    )


def _discover_entry_point_plugins(force: bool = False):
    """
    Discover and eagerly load installed tooluniverse plugins registered via
    the ``tooluniverse.plugins`` entry point group.

    Plugin packages declare themselves in ``pyproject.toml``::

        [project.entry-points."tooluniverse.plugins"]
        my-tools = "my_tools_package"

    The entry point value must be an importable Python package.  When
    discovered, every ``.py`` file in the package directory (excluding
    ``__init__.py``) is imported so that ``@register_tool`` decorators fire
    and the tool classes land in ``_tool_registry``.  JSON config files
    inside ``data/`` and the package root are loaded into
    ``_list_config_registry``.

    This allows external plugin packages to have exactly the same directory
    layout as a local workspace (``data/``, tool ``.py`` files, optional
    ``profile.yaml``) — the only extra piece needed for a distributable
    package is the ``pyproject.toml`` entry point declaration.
    """
    import json as _json

    try:
        from importlib.metadata import entry_points

        eps = entry_points(group="tooluniverse.plugins")
    except Exception as exc:
        logger.debug(f"Could not read tooluniverse.plugins entry points: {exc}")
        return

    for ep in eps:
        # Skip plugins already processed in a previous call (idempotency guard).
        # The guard is bypassed when force=True (e.g. after a new pip install).
        if not force and ep.name in _discovered_plugin_names:
            logger.debug(f"Plugin '{ep.name}': already loaded, skipping")
            continue
        # Remove from processed set so the plugin is fully re-scanned below.
        _discovered_plugin_names.discard(ep.name)

        try:
            plugin_module = ep.load()
        except Exception as exc:
            logger.debug(f"Plugin '{ep.name}': failed to load '{ep.value}': {exc}")
            continue

        if not hasattr(plugin_module, "__file__") or plugin_module.__file__ is None:
            logger.debug(f"Plugin '{ep.name}': no __file__, skipping")
            continue

        plugin_dir = Path(plugin_module.__file__).parent
        pkg_name = getattr(plugin_module, "__name__", None)
        if not pkg_name:
            continue

        # Read profile.yaml if present — log pack identity and check required_env
        _read_profile_yaml(plugin_dir, context=f"plugin '{ep.name}'")

        logger.debug(f"Plugin '{ep.name}' at {plugin_dir} (package={pkg_name})")

        # Import .py tool files so @register_tool decorators fire
        _SKIP = {"__init__.py", "setup.py", "conftest.py"}
        imported = 0
        for py_file in sorted(plugin_dir.glob("*.py")):
            if py_file.name in _SKIP:
                continue
            mod_name = f"{pkg_name}.{py_file.stem}"
            try:
                importlib.import_module(mod_name)
                imported += 1
                logger.debug(f"  Plugin '{ep.name}': imported {mod_name}")
            except Exception as exc:
                mark_tool_unavailable(py_file.stem, exc, mod_name)
                logger.debug(
                    f"  Plugin '{ep.name}': could not import {mod_name}: {exc}"
                )

        # Load JSON configs from data/ sub-directory and flat package root
        configs = []
        for search_dir in [plugin_dir / "data", plugin_dir]:
            if not search_dir.is_dir():
                continue
            for json_file in sorted(search_dir.glob("*.json")):
                try:
                    with open(json_file, "r", encoding="utf-8") as _f:
                        data = _json.load(_f)
                    # An object without a name is a data file of the plugin's own.
                    if not isinstance(data, dict) or "name" in data:
                        configs.extend(usable_tool_configs(data, json_file))
                except Exception as exc:
                    logger.warning(
                        f"  Plugin '{ep.name}': could not load {json_file}: {exc}"
                    )

        if configs:
            from .tool_defaults import add_annotations_to_tool_config

            for cfg in configs:
                add_annotations_to_tool_config(cfg)
                _list_config_registry.append(cfg)
            logger.info(
                f"Plugin '{ep.name}': {len(configs)} tool configs loaded, "
                f"{imported} modules imported from {plugin_dir}"
            )
        else:
            if imported:
                logger.debug(
                    f"Plugin '{ep.name}': {imported} modules imported, no JSON configs"
                )

        # Mark this plugin as fully processed so re-calls are no-ops
        _discovered_plugin_names.add(ep.name)


def _auto_import_subpackages(package_name: str = "tooluniverse"):
    """
    Import all installed sub-packages of ``package_name`` so their
    ``__init__.py`` files run and can self-register configs/tools.

    The package's own source directory is skipped: importing built-in package
    initializers defeats lazy discovery and can load optional native libraries
    such as FAISS during a basic ``import tooluniverse``. Additional namespace
    paths contributed by separately installed packages are still scanned.
    Errors are logged but never propagated — a broken external sub-package
    must not prevent the main package from starting.
    """
    try:
        pkg = importlib.import_module(package_name)
    except ImportError:
        return

    package_file = getattr(pkg, "__file__", None)
    main_package_dir = (
        Path(package_file).resolve().parent if package_file is not None else None
    )

    for pkg_dir in pkg.__path__:
        try:
            base = Path(pkg_dir).resolve()
        except Exception:
            continue
        is_main_source = (
            main_package_dir is not None and base == main_package_dir
        ) or (
            (base / "execute_function.py").is_file()
            and (base / "tool_registry.py").is_file()
        )
        if is_main_source:
            continue
        for subpkg in sorted(base.iterdir()):
            if not subpkg.is_dir():
                continue
            if not (subpkg / "__init__.py").exists():
                continue
            full_mod = f"{package_name}.{subpkg.name}"
            if full_mod in sys.modules:
                continue
            try:
                importlib.import_module(full_mod)
                logger.debug(f"Auto-imported sub-package: {full_mod}")
            except Exception as exc:
                logger.debug(f"Could not auto-import sub-package {full_mod}: {exc}")


def _iter_tool_modules(package_path):
    """Yield (module name, source file) of the modules full discovery imports.

    The source file need not exist: a frozen bundle has modules without one.
    """
    for finder, modname, ispkg in pkgutil.iter_modules(package_path):
        if "_tool" not in modname or modname == "generate_tools":
            continue
        file = os.path.join(modname, "__init__.py") if ispkg else f"{modname}.py"
        yield modname, os.path.join(getattr(finder, "path", ""), file)


def _import_modules_defining(tool_name) -> bool:
    """Import the tool modules whose source defines or registers ``tool_name``.

    Finds what the lazy map does not know: a module written or changed after
    the map was built, a module that another distribution adds to this package,
    a name passed to ``register_tool`` as a keyword or through a constant.
    Importing every module to look for one name costs seconds and 150 MB, so
    only the modules that mention it that way are imported.

    Returns False if a module has no readable source, as in a frozen bundle:
    then only importing can tell.
    """
    import tooluniverse

    plain = tool_name.encode("utf-8", "surrogatepass")
    defines = re.compile(
        rb"^\s*class\s+%(name)s\b"
        rb"|register\w*\([^)]*?['\"]%(name)s['\"]"
        rb"|^\w+\s*=\s*['\"]%(name)s['\"]" % {b"name": re.escape(plain)},
        re.MULTILINE,
    )
    found = []
    for modname, source in _iter_tool_modules(tooluniverse.__path__):
        full_name = f"tooluniverse.{modname}"
        if full_name in sys.modules:
            continue
        try:
            with open(source, "rb") as f:
                text = f.read()
        except OSError:
            return False
        # The plain search is much faster and rules out almost every file.
        if plain in text and defines.search(text):
            found.append(full_name)

    for full_name in found:
        try:
            importlib.import_module(full_name)
        except Exception as e:
            logger.warning(f"Could not import {full_name}: {type(e).__name__}: {e}")
    return True


def auto_discover_tools(package_name=None, lazy=True):
    """
    Automatically discover and import all tool modules.
    If lazy=True, only builds the mapping without importing any modules.
    If lazy=False, imports all tool modules immediately.
    """
    global _discovery_completed

    if package_name is None:
        package_name = "tooluniverse"

    # In lazy mode, just build the registry without importing anything
    if lazy:
        if not _lazy_registry:
            build_lazy_registry(package_name)

            # CRITICAL FIX FOR FROZEN/BUNDLED ENVIRONMENTS:
            # If AST discovery yielded 0 results (e.g. no .py files found in Nuitka/PyInstaller bundle),
            # we MUST fallback to eager loading using pkgutil/importlib.
            # Otherwise, the server will start but have 0 tools, causing client timeouts/errors.
            if not _lazy_registry:
                logger.warning(
                    "Lazy discovery returned 0 tools (likely frozen/bundled environment). "
                    "Falling back to eager loading."
                )
                return auto_discover_tools(package_name, lazy=False)

            logger.debug(
                f"Lazy discovery complete. Registry contains {len(_lazy_registry)} tool mappings (no modules imported)"
            )
        return _lazy_registry.copy()

    # Return cached registry if full discovery already done
    if _discovery_completed:
        return _tool_registry.copy()

    try:
        package = importlib.import_module(package_name)
        package_path = package.__path__
    except (ImportError, AttributeError):
        logger.warning(f"Could not import package {package_name}")
        return _tool_registry.copy()

    logger.info(
        f"Auto-discovering tools in package: {package_name} (lazy={lazy}) - importing ALL modules"
    )

    # Import all tool modules (non-lazy mode)
    imported_count = 0
    for modname, _source in _iter_tool_modules(package_path):
        try:
            importlib.import_module(f"{package_name}.{modname}")
            logger.debug(f"Imported tool module: {modname}")
            imported_count += 1
        except Exception as e:
            logger.warning(f"Could not import {modname}: {type(e).__name__}: {e}")

    # Discover entry-point plugins (not in tooluniverse.* namespace, so pkgutil
    # won't find them above — must be discovered explicitly).
    _discover_entry_point_plugins()

    _discovery_completed = True
    logger.info(
        f"Full discovery complete. Imported {imported_count} modules, registered {len(_tool_registry)} tools"
    )
    return _tool_registry.copy()


def get_tool_class_lazy(tool_name):
    """
    Get a tool class by name, using lazy loading if possible.
    Only imports the specific module needed, not all modules.
    """
    # First try lazy import
    tool_class = lazy_import_tool(tool_name)
    if tool_class:
        return tool_class

    # If lazy loading fails and we haven't done full discovery yet,
    # check if the tool exists in the current registry
    if tool_name in _tool_registry:
        return _tool_registry[tool_name]

    if _discovery_completed or tool_name in _names_not_found:
        return None
    if not isinstance(tool_name, str) or not tool_name:
        return None

    # Light imports (TOOLUNIVERSE_LIGHT_IMPORT) leave the map unbuilt. Building
    # it falls back to full discovery by itself if it stays empty.
    if not _lazy_registry:
        auto_discover_tools(lazy=True)
        tool_class = lazy_import_tool(tool_name)
        if tool_class or _discovery_completed:
            return tool_class

    # The lazy map can lack a tool (see _import_modules_defining), so look for
    # it in the modules themselves before giving up. Most names that get here
    # are no tools at all: a typing mistake, or a program that probes the
    # package for an optional attribute.
    _discover_entry_point_plugins()
    if tool_name in _tool_registry or _import_modules_defining(tool_name):
        if tool_name not in _tool_registry:
            _names_not_found.add(tool_name)
        return _tool_registry.get(tool_name)

    # There are modules whose source cannot be read: import them all.
    logger.warning(
        f"Tool {tool_name} not found in lazy registry, falling back to full discovery"
    )
    auto_discover_tools(lazy=False)
    return _tool_registry.get(tool_name)
