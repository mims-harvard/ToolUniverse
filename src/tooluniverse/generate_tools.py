#!/usr/bin/env python3
"""Minimal tools generator - one tool, one file."""

import keyword
import os
import re
import shutil
import sys
import subprocess
from pathlib import Path
from typing import Dict, Any, Optional, List, Tuple


# Keyword-only parameters the generator injects into every wrapper signature.
# A tool whose own parameter sanitizes to one of these would otherwise emit a
# duplicate argument (e.g. "duplicate argument 'use_cache'") — a hard
# SyntaxError that breaks importing the entire tools package.
_INJECTED_PARAM_NAMES = frozenset({"stream_callback", "use_cache", "validate"})


def sanitize_param_name(name: str) -> str:
    """Convert an API parameter name to a valid Python identifier.

    Handles dots (query.cond -> query_cond), hyphens (from-date -> from_date),
    Python reserved keywords (for -> for_, in -> in_), and collisions with the
    generator's injected keyword-only params (use_cache -> use_cache_).
    """
    sanitized = re.sub(r"[.\-]", "_", name)
    if (
        keyword.iskeyword(sanitized)
        or keyword.issoftkeyword(sanitized)
        or sanitized in _INJECTED_PARAM_NAMES
    ):
        sanitized = sanitized + "_"
    return sanitized


def json_type_to_python(json_type: str | list) -> str:
    """Convert JSON type to Python type.

    Args:
        json_type: JSON type as string or list of types (e.g., ["array", "null"])

    Returns:
        Python type annotation
    """
    # Handle list of types (union types)
    if isinstance(json_type, list):
        # Filter out null types and convert to Python types
        types = []
        has_null = "null" in json_type
        for t in json_type:
            if t == "null":
                continue
            py_type = {
                "string": "str",
                "integer": "int",
                "number": "float",
                "boolean": "bool",
                "array": "list[Any]",
                "object": "dict[str, Any]",
            }.get(t)
            if py_type and py_type not in types:
                types.append(py_type)

        if not types:
            return "Any"
        elif len(types) == 1:
            return f"Optional[{types[0]}]" if has_null else types[0]
        else:
            # Multiple non-null types - return the most general
            return "Any"

    # Handle single type string
    return {
        "string": "str",
        "integer": "int",
        "number": "float",
        "boolean": "bool",
        "array": "list[Any]",
        "object": "dict[str, Any]",
    }.get(json_type, "Any")


def _return_type_for(return_schema: Dict[str, Any]) -> str:
    """Python type for a return_schema, including the `oneOf` form.

    A schema that lists alternatives has no top-level ``type``, so asking for
    one yields ``""`` and every such tool was annotated ``Any`` -- 1,594 of
    them, over half the generated wrappers. The branches do carry types, and a
    union of them says more than ``Any``: a result that is an object on
    success and an object on failure is ``dict[str, Any]`` either way, and one
    that is a list or an error envelope is ``list[Any] | dict[str, Any]``.

    Nullability is collected across the branches and applied once, so a
    nullable branch beside a non-nullable one of the same type gives
    ``Optional[dict[str, Any]]`` rather than
    ``Optional[dict[str, Any]] | dict[str, Any]``.

    Falls back to ``Any`` when any branch declares no type, which is the
    honest answer rather than a guess.
    """
    declared = return_schema.get("type")
    if declared:
        return json_type_to_python(declared)

    branches = return_schema.get("oneOf") or return_schema.get("anyOf")
    if not isinstance(branches, list) or not branches:
        return "Any"

    bases: list = []
    has_null = False
    for branch in branches:
        if not isinstance(branch, dict):
            return "Any"
        branch_type = branch.get("type")
        if not branch_type:
            # a branch constraining only `properties`/`required` is an object
            if branch.get("properties") or branch.get("required"):
                branch_type = "object"
            else:
                return "Any"
        types = [branch_type] if isinstance(branch_type, str) else list(branch_type)
        if "null" in types:
            has_null = True
            types = [t for t in types if t != "null"]
        if not types:
            continue
        rendered = json_type_to_python(types if len(types) > 1 else types[0])
        if rendered == "Any":
            return "Any"
        if rendered not in bases:
            bases.append(rendered)

    if not bases:
        return "Any"
    joined = _deduplicate_types(bases)
    return f"Optional[{joined}]" if has_null else joined


def _wrapper_return_type(return_schema: Dict[str, Any]) -> str:
    """Python type for what a generated wrapper can actually hand back.

    `_return_type_for` answers what the *schema* says. A wrapper returns
    `run_one_function(...)` unchanged, and that call has a failure exit of its
    own: `_create_dual_format_error` answers ``{"status", "error",
    "error_details"}`` -- a dict -- for an unknown tool, a parameter that fails
    validation, a tool that raises, and a timeout. Every wrapper can therefore
    return a dict whatever its schema describes, and an annotation that cannot
    be one is false.

    235 of them could not. 208 said `list[Any]`, 17 `str`, 6 `Optional[str]`
    and 4 `Optional[list[Any]]`, while the tools answer the ``{status, data}``
    envelope of issue #246: a caller writing `for row in Tool(...)` iterates
    the envelope's keys instead, which raises nothing and is simply the wrong
    answer. Checking all 235 live against their own `test_examples` confirmed
    179 wrong, 9 right, and 47 unmeasurable because the tool errored or
    carried no usable example.

    Widening rather than unwrapping is deliberate. Making the wrapper return
    `result["data"]` would make the narrow annotation true, and would break
    every caller that reads `status` or `data` today -- silently, because the
    key would simply be absent rather than raise. Adding a member to the union
    breaks nobody; it is what #856 did for six tools whose schemas already
    declared both shapes.
    """
    rendered = _return_type_for(return_schema)
    if rendered == "Any" or "dict[str, Any]" in rendered:
        return rendered
    optional = re.fullmatch(r"Optional\[(.+)\]", rendered)
    inner = optional.group(1) if optional else rendered
    joined = _deduplicate_types(inner.split(" | ") + ["dict[str, Any]"])
    return f"Optional[{joined}]" if optional else joined


def _deduplicate_types(types: list) -> str:
    """Join a list of Python type strings with '|', removing duplicates while preserving order."""
    if not types:
        return "Any"
    if len(types) == 1:
        return types[0]
    seen = set()
    unique = []
    for t in types:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return " | ".join(unique)


def _resolve_single_type(type_name: str, schema_context: Dict[str, Any] = None) -> str:
    """Convert a single JSON schema type to a Python type string.

    For 'array' types, inspects schema_context['items'] to determine element type.
    """
    if type_name == "string":
        return "str"
    if type_name == "array":
        items = (schema_context or {}).get("items", {})
        if items.get("type") == "string":
            return "list[str]"
        return "list[Any]"
    return json_type_to_python(type_name)


def prop_to_python_type(prop: Dict[str, Any]) -> str:
    """Convert a JSON schema property to Python type, handling oneOf schemas.

    Args:
        prop: JSON schema property dictionary

    Returns:
        Python type annotation as string (e.g., "str", "str | list[str]")
    """
    # Handle oneOf schemas (e.g., string or array). Drop "null" entries: a
    # nullable field's optionality is already conveyed by the Optional[...]
    # wrapper, so keeping "null" only yielded noise like Optional[str | Any].
    if "oneOf" in prop:
        types = [
            _resolve_single_type(item.get("type", ""), item)
            for item in prop["oneOf"]
            if item.get("type") and item.get("type") != "null"
        ]
        return _deduplicate_types(types)

    # Fall back to regular type handling
    json_type = prop.get("type", "string")

    # Handle when type is a list (e.g., ["string", "array"], ["string", "null"]).
    # Exclude "null" for the same reason as above — ["string", "null"] is a
    # nullable string and should annotate as str, not "str | Any".
    if isinstance(json_type, list):
        types = [_resolve_single_type(t, prop) for t in json_type if t and t != "null"]
        return _deduplicate_types(types)

    if json_type == "array":
        return _resolve_single_type("array", prop)

    return json_type_to_python(json_type)


def validate_generated_code(
    tool_name: str, tool_config: Dict[str, Any], generated_file: Path
) -> Tuple[bool, list]:
    """Validate that generated code matches the tool configuration.

    Args:
        tool_name: Name of the tool
        tool_config: Original tool configuration
        generated_file: Path to the generated Python file

    Returns:
        Tuple of (is_valid, list_of_issues)
    """
    issues = []

    if not generated_file.exists():
        return False, [f"Generated file does not exist: {generated_file}"]

    try:
        content = generated_file.read_text(encoding="utf-8")

        # Check that function name matches tool name
        if f"def {tool_name}(" not in content:
            issues.append(f"Function definition not found for {tool_name}")

        # Check that all required parameters are present
        schema = tool_config.get("parameter", {}) or {}
        properties = schema.get("properties", {}) or {}
        required = schema.get("required", []) or []

        for param_name in required:
            # Check if parameter appears in function signature (use sanitized name)
            py_param_name = sanitize_param_name(param_name)
            if f"{py_param_name}:" not in content:
                issues.append(
                    f"Required parameter '{param_name}' missing from function signature"
                )

        # Check that all parameters in config appear in generated code
        for param_name in properties.keys():
            py_param_name = sanitize_param_name(param_name)
            # Parameter should appear either in signature (sanitized) or in kwargs (original)
            if f'"{param_name}"' not in content and f"{py_param_name}:" not in content:
                issues.append(f"Parameter '{param_name}' missing from generated code")

    except Exception as e:
        issues.append(f"Error reading generated file: {e}")

    return len(issues) == 0, issues


def generate_tool_file(
    tool_name: str,
    tool_config: Dict[str, Any],
    output_dir: Path,
) -> Path:
    """Generate one file for one tool."""
    schema = tool_config.get("parameter", {}) or {}
    description = tool_config.get("description", f"Execute {tool_name}")
    # Wrap long descriptions
    if len(description) > 100:
        description = description[:97] + "..."
    # Escape backslashes in description to avoid Unicode escape errors
    description = description.replace("\\", "\\\\")
    properties = schema.get("properties", {}) or {}
    required = schema.get("required", []) or []

    # Build parameters - required first, then optional
    required_params = []
    optional_params = []
    kwargs = []
    doc_params = []
    mutable_defaults_code = []

    for name, prop in properties.items():
        py_type = prop_to_python_type(prop)
        desc = prop.get("description", "")
        # Sanitize parameter name to be a valid Python identifier
        py_name = sanitize_param_name(name)

        if name in required:
            required_params.append(f"{py_name}: {py_type}")
        else:
            default = prop.get("default")
            if default is not None:
                # Handle mutable defaults to avoid B006 linting error
                if isinstance(default, (list, dict)):
                    # Use None as default and handle in function body
                    optional_params.append(f"{py_name}: Optional[{py_type}] = None")
                    mutable_defaults_code.append(
                        ("    if {n} is None:\n        {n} = {d}").format(
                            n=py_name, d=repr(default)
                        )
                    )
                else:
                    optional_params.append(
                        f"{py_name}: Optional[{py_type}] = {repr(default)}"
                    )
            else:
                optional_params.append(f"{py_name}: Optional[{py_type}] = None")

        # Use original name as the API key, but sanitized py_name as the variable
        kwargs.append(f'"{name}": {py_name}')
        # Wrap long descriptions. Truncate the raw text FIRST, then escape
        # backslashes: escaping first can leave a truncation boundary in the
        # middle of an escaped "\\" pair, emitting a lone trailing backslash
        # that Python reads as an invalid escape sequence in the docstring
        # (e.g. a FASTA example "...'>seq1\n..." truncated to "...'>seq1\..."
        # made `import tooluniverse.tools` print a SyntaxWarning).
        if len(desc) > 80:
            desc = desc[:77] + "..."
        # Escape backslashes to avoid Unicode escape errors in docstrings
        desc = desc.replace("\\", "\\\\")
        doc_params.append(f"    {py_name} : {py_type}\n        {desc}")

    # Combine required and optional parameters
    params = required_params + optional_params

    params_str = ",\n    ".join(params) if params else ""
    kwargs_str = ",\n                ".join(kwargs) if kwargs else ""
    doc_params_str = "\n".join(doc_params) if doc_params else "    No parameters"
    mutable_defaults_str = (
        "\n".join(mutable_defaults_code) if mutable_defaults_code else ""
    )

    # Infer return type
    return_schema = tool_config.get("return_schema", {})
    if return_schema:
        return_type = _wrapper_return_type(return_schema)
    else:
        return_type = "Any"

    content = f'''"""
{tool_name}

{description}
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def {tool_name}(
    {params_str}{"," if params_str else ""}
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> {return_type}:
    """
    {description}

    Parameters
    ----------
{doc_params_str}
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    {return_type}
    """
    # Handle mutable defaults to avoid B006 linting error
{mutable_defaults_str}
    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {{k: v for k, v in {{
        {kwargs_str}
    }}.items() if v is not None}}
    return get_shared_client().run_one_function(
        {{
            "name": "{tool_name}",
            "arguments": _args,
        }},
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate
    )


__all__ = ["{tool_name}"]
'''

    output_path = output_dir / f"{tool_name}.py"
    output_path.write_text(content)
    return output_path


def generate_init(tool_names: list, output_dir: Path) -> Path:
    """Generate __init__.py, which imports each wrapper when it is first used.

    The import lines stay, under ``TYPE_CHECKING``, for editors and type
    checkers. Running all of them cost every ``from tooluniverse.tools import X``
    about 3,000 module imports.
    """
    imports = [f"    from .{name} import {name}" for name in sorted(tool_names)]

    # Generate the content without f-string escape sequences
    all_names = ",\n    ".join(f'"{name}"' for name in sorted(tool_names))
    content = f'''"""
ToolUniverse Tools

Type-safe Python interface to {len(tool_names)} scientific tools.
Each tool is in its own module for minimal import overhead.

Usage:
    from tooluniverse.tools import ArXiv_search_papers
    result = ArXiv_search_papers(query="machine learning")
"""

import sys as _sys
from importlib import import_module as _import_module
from types import ModuleType as _ModuleType
from typing import TYPE_CHECKING

# Import exceptions from main package
from tooluniverse.exceptions import (
    ToolError,
    ToolAuthError,
    ToolUnavailableError,
    ToolRateLimitError,
    ToolValidationError,
    ToolConfigError,
    ToolDependencyError,
    ToolServerError,
)

# Import shared client utilities
from ._shared_client import get_shared_client, reset_shared_client

# Editors and type checkers read these; at run time _ToolsPackage loads a tool
# when its name is first asked for.
# Newer versions of ruff would move the imports back out of this block (TC004).
# ruff: noqa: TC004
if TYPE_CHECKING:
{chr(10).join(imports) or "    pass"}

__all__ = [
    "get_shared_client",
    "reset_shared_client",
    {all_names}
]

_TOOL_NAMES = frozenset(__all__) - {{"get_shared_client", "reset_shared_client"}}


class _ToolsPackage(_ModuleType):
    """This package's type: imports a tool's module when the tool is first used."""

    def __getattr__(self, name):
        if name not in _TOOL_NAMES:
            raise AttributeError(f"module {{__name__!r}} has no attribute {{name!r}}")
        module = _import_module(f"{{__name__}}.{{name}}")
        try:
            tool = getattr(module, name)
        except AttributeError as exc:
            # Not AttributeError: `from tooluniverse.tools import X` would then
            # quietly hand back the module instead of the tool.
            raise ImportError(
                f"cannot import name {{name!r}} from {{module.__name__!r}}",
                name=module.__name__,
            ) from exc
        return self.__dict__.setdefault(name, tool)

    def __setattr__(self, name, value):
        # Importing tooluniverse.tools.X makes Python set X on this package to
        # the submodule; the name has to stay the tool itself.
        if name in _TOOL_NAMES and type(value) is _ModuleType:
            value = getattr(value, name)
        super().__setattr__(name, value)

    def __dir__(self):
        return sorted(_TOOL_NAMES.union(self.__dict__))


_sys.modules[__name__].__class__ = _ToolsPackage
'''

    init_path = output_dir / "__init__.py"
    init_path.write_text(content)
    return init_path


def _create_shared_client(shared_client_path: Path) -> None:
    """Create _shared_client.py if it doesn't exist."""
    content = '''"""
Shared ToolUniverse client for all tools.

This module provides a singleton ToolUniverse client to avoid reloading
tools multiple times when using different tool functions.

Thread Safety:
    The shared client is thread-safe and uses double-checked locking to
    ensure only one ToolUniverse instance is created even in multi-threaded
    environments.

Configuration:
    You can provide custom configuration parameters that will be used during
    the initial creation of the ToolUniverse instance. These parameters are
    ignored if the client has already been initialized.

Custom Instance:
    You can provide your own ToolUniverse instance to be used instead of
    the shared singleton. This is useful when you need specific configurations
    or want to maintain separate instances.

Examples:
    Basic usage (default behavior):
        from tooluniverse.tools import get_shared_client
        client = get_shared_client()

    With custom configuration (only effective on first call):
        client = get_shared_client(hooks_enabled=True, log_level="INFO")

    Using your own instance:
        my_tu = ToolUniverse(hooks_enabled=True)
        client = get_shared_client(custom_instance=my_tu)

    Reset for testing:
        from tooluniverse.tools import reset_shared_client
        reset_shared_client()
"""

import threading
from typing import Optional
from tooluniverse import ToolUniverse

_client: Optional[ToolUniverse] = None
_client_lock = threading.Lock()


def get_shared_client(
    custom_instance: Optional[ToolUniverse] = None, **config_kwargs
) -> ToolUniverse:
    """
    Get the shared ToolUniverse client instance.

    This function implements a thread-safe singleton pattern with support for
    custom configurations and external instances.

    Args:
        custom_instance: Optional ToolUniverse instance to use instead of
                        the shared singleton. If provided, this instance
                        will be returned directly without any singleton logic.

        **config_kwargs: Optional configuration parameters to pass to
                        ToolUniverse constructor. These are only used during
                        the initial creation of the shared instance. If the
                        shared instance already exists, these parameters are
                        ignored.

    Returns
        ToolUniverse: The client instance to use for tool execution

    Thread Safety:
        This function is thread-safe. Multiple threads can call this function
        concurrently without risk of creating multiple ToolUniverse instances.

    Configuration:
        Configuration parameters are only applied during the initial creation
        of the shared instance. Subsequent calls with different parameters
        will not affect the already-created instance.

    Examples
        # Basic usage
        client = get_shared_client()

        # With custom configuration (only effective on first call)
        client = get_shared_client(hooks_enabled=True, log_level="DEBUG")

        # Using your own instance
        my_tu = ToolUniverse(hooks_enabled=True)
        client = get_shared_client(custom_instance=my_tu)
    """
    # If user provides their own instance, use it directly
    if custom_instance is not None:
        return custom_instance

    global _client

    # Double-checked locking pattern for thread safety
    if _client is None:
        with _client_lock:
            # Check again inside the lock to avoid race conditions
            if _client is None:
                # Create new instance with provided configuration
                if config_kwargs:
                    _client = ToolUniverse(**config_kwargs)
                else:
                    _client = ToolUniverse()
                _client.load_tools()

    return _client


def reset_shared_client():
    """
    Reset the shared client (useful for testing or when you need to reload).

    This function clears the shared client instance, allowing a new instance
    to be created on the next call to get_shared_client(). This is primarily
    useful for testing scenarios where you need to ensure a clean state.

    Thread Safety:
        This function is thread-safe and uses the same lock as
        get_shared_client() to ensure proper synchronization.

    Warning:
        Calling this function while other threads are using the shared client
        may cause unexpected behavior. It's recommended to only call this
        function when you're certain no other threads are accessing the client.

    Examples
        # Reset for testing
        reset_shared_client()

        # Now get_shared_client() will create a new instance
        client = get_shared_client(hooks_enabled=True)
    """
    global _client

    with _client_lock:
        _client = None
'''
    shared_client_path.write_text(content)


def _chunked(sequence: List[str], chunk_size: int) -> List[List[str]]:
    """Yield chunks of the sequence with up to chunk_size elements."""
    if chunk_size <= 0:
        return [sequence]
    return [sequence[i : i + chunk_size] for i in range(0, len(sequence), chunk_size)]


def _format_files(paths: List[str]) -> None:
    """Format files using pre-commit if available, else ruff (format + check).

    Honors TOOLUNIVERSE_SKIP_FORMAT=1 to skip formatting entirely.
    Matches pre-commit configuration: ruff-format and ruff-check with --fix.
    """
    if not paths:
        return
    if os.getenv("TOOLUNIVERSE_SKIP_FORMAT") == "1":
        return

    pre_commit = shutil.which("pre-commit")
    if pre_commit:
        # Run pre-commit on specific files to match repo config filters
        for batch in _chunked(paths, 80):
            try:
                subprocess.run(
                    [pre_commit, "run", "--files", *batch],
                    check=False,
                )
            except Exception:
                # Best-effort; continue to fallback below
                pass
        return

    # Fallback to ruff formatter and linter to match pre-commit hooks
    # Pre-commit uses: ruff-format and ruff-check with --fix
    ruff_cmd = _ruff_command()
    if ruff_cmd is None:
        # Silence here means every generated file is committed unformatted and
        # then rewritten by the next person whose environment does have ruff,
        # so say so rather than producing output that looks fine.
        print(
            "WARNING: neither pre-commit nor ruff is available, so generated "
            "files are NOT formatted. Install the dev extra (pip install -e "
            "'.[dev]') and re-run, or the next formatted build will rewrite "
            "every file.",
            file=sys.stderr,
        )
        return

    # First run ruff format (matches ruff-format hook)
    try:
        subprocess.run([*ruff_cmd, "format", *paths], check=False)
    except Exception:
        pass

    # Then run ruff check with --fix (matches ruff-check hook with --fix)
    try:
        subprocess.run([*ruff_cmd, "check", "--fix", *paths], check=False)
    except Exception:
        pass


def _ruff_command() -> Optional[List[str]]:
    """Locate ruff, preferring PATH but falling back to the running interpreter.

    ruff is a dev dependency, so it is normally importable even when its
    executable is not on PATH -- which is the usual case for a venv invoked by
    absolute path. Looking only at PATH made formatting skip itself silently,
    leaving the committed wrappers and the generator permanently disagreeing.
    """
    found = shutil.which("ruff")
    if found:
        return [found]
    try:
        subprocess.run(
            [sys.executable, "-m", "ruff", "--version"],
            check=True,
            capture_output=True,
        )
    except Exception:
        return None
    return [sys.executable, "-m", "ruff"]


def main(
    format_enabled: Optional[bool] = None,
    force_regenerate: bool = False,
    verbose: bool = False,
    output_dir: Optional[Path] = None,
) -> None:
    """Generate tools and format the generated files if enabled.

    Args:
        format_enabled: If None, decide based on TOOLUNIVERSE_SKIP_FORMAT env var
                       (skip when set to "1").
        force_regenerate: If True, regenerate all tools regardless of changes
        verbose: If True, print detailed change information
        output_dir: Directory to write wrapper files into.  When None the
                    installed package's own ``tools/`` sub-directory is used
                    (``Path(__file__).parent / "tools"``).
    """
    from tooluniverse import ToolUniverse
    from .build_optimizer import cleanup_orphaned_files, get_changed_tools

    print("🔧 Generating tools...")

    tu = ToolUniverse()
    tu.load_tools()

    output = (
        Path(output_dir) if output_dir is not None else Path(__file__).parent / "tools"
    )
    output.mkdir(parents=True, exist_ok=True)
    print(f"   Output → {output}")

    # Cleanup orphaned files.
    # Use ALL tool names from built-in JSON configs (not just those that passed
    # API key filtering) so that wrappers for tools like BRENDA, NvidiaNIM, OMIM,
    # and DisGeNET are never deleted simply because the required API keys are absent
    # in the current environment.
    # Workspace and plugin tools are intentionally excluded: they should not have
    # wrappers in the installed package's tools/ directory.
    from .utils import read_json_list
    from .default_config import default_tool_files as _default_tool_files

    all_config_tool_names: set = set()
    for _path in _default_tool_files.values():
        try:
            for _tool in read_json_list(_path):
                if "name" in _tool:
                    all_config_tool_names.add(_tool["name"])
        except Exception:
            pass

    # Only generate wrappers for built-in tools.  Workspace and plugin tools
    # are loaded at runtime from their own directories; writing their wrappers
    # into the installed package would pollute the package and be wiped on
    # the next `pip install`.
    builtin_tool_dict = {
        name: cfg
        for name, cfg in tu.all_tool_dict.items()
        if name in all_config_tool_names
    }

    cleaned_count = cleanup_orphaned_files(output, all_config_tool_names)
    if cleaned_count > 0:
        print(f"🧹 Removed {cleaned_count} orphaned tool files")

    # Check for changes
    metadata_file = output / ".tool_metadata.json"
    # Allow override via environment variable or function parameter
    force_regenerate = force_regenerate or (
        os.getenv("TOOLUNIVERSE_FORCE_REGENERATE") == "1"
    )
    verbose = verbose or (os.getenv("TOOLUNIVERSE_VERBOSE") == "1")

    new_tools, changed_tools, unchanged_tools, change_details = get_changed_tools(
        builtin_tool_dict,
        metadata_file,
        force_regenerate=force_regenerate,
        verbose=verbose,
        known_tool_names=all_config_tool_names,
    )

    # Check for missing files - tools that exist in config but not as files
    missing_files = []
    for tool_name in builtin_tool_dict.keys():
        tool_file = output / f"{tool_name}.py"
        if not tool_file.exists():
            if tool_name not in new_tools and tool_name not in changed_tools:
                missing_files.append(tool_name)
                changed_tools.append(tool_name)
                change_details[tool_name] = ["missing_file"]
                # Remove from unchanged_tools if present
                if tool_name in unchanged_tools:
                    unchanged_tools.remove(tool_name)

    if missing_files:
        print(f"🔍 Found {len(missing_files)} missing tool files - will regenerate")

    generated_paths: List[str] = []

    # Generate only changed tools if there are changes
    if new_tools or changed_tools:
        total_changed = len(new_tools + changed_tools)
        print(f"🔄 Generating {total_changed} changed tools...")
        if new_tools:
            print(f"  ✨ {len(new_tools)} new tools")
        if changed_tools:
            print(f"  🔄 {len(changed_tools)} modified tools")
            if (
                verbose and len(changed_tools) <= 20
            ):  # Only show details for reasonable number
                for tool_name in changed_tools[:20]:
                    print(f"    - {tool_name}")
                if len(changed_tools) > 20:
                    print(f"    ... and {len(changed_tools) - 20} more")

        validation_errors = []
        for i, (tool_name, tool_config) in enumerate(builtin_tool_dict.items(), 1):
            if tool_name in new_tools or tool_name in changed_tools:
                path = generate_tool_file(tool_name, tool_config, output)
                generated_paths.append(str(path))

                # Validate generated code matches configuration
                is_valid, issues = validate_generated_code(tool_name, tool_config, path)
                if not is_valid:
                    validation_errors.extend([(tool_name, issue) for issue in issues])
                    if verbose:
                        print(f"  ⚠️  Validation issues for {tool_name}:")
                        for issue in issues:
                            print(f"      - {issue}")

            if i % 50 == 0:
                print(f"  Processed {i}/{len(builtin_tool_dict)} tools...")

        if validation_errors:
            print(f"\n⚠️  Found {len(validation_errors)} validation issue(s):")
            for tool_name, issue in validation_errors[:10]:  # Show first 10
                print(f"  - {tool_name}: {issue}")
            if len(validation_errors) > 10:
                print(f"  ... and {len(validation_errors) - 10} more issues")
    else:
        print("✨ No changes detected, skipping tool generation")
        print(f"  📊 Status: {len(unchanged_tools)} tools unchanged")

    # Regenerate __init__.py only when writing to the built-in package directory.
    # For a user-specified output_dir (e.g. .tooluniverse/coding_api/) the
    # __init__.py in that directory is never executed by Python — the installed
    # package's __init__.py already extends __path__ to find wrapper files there.
    if output_dir is None:
        # Export every built-in tool that has a wrapper file, not just the ones
        # this machine could load.
        #
        # cleanup_orphaned_files above already keeps a wrapper whose API key is
        # absent -- the comment there names BRENDA, NvidiaNIM, OMIM and
        # DisGeNET -- but the index was generated from the key-filtered set, so
        # the file stayed and the import line went. 157 wrappers were in that
        # state, and the effect is worse than a missing name: Python falls
        # through to the submodule, so `from tooluniverse.tools import
        # Addgene_get_plasmid` hands back a module that looks importable and
        # is not callable.
        #
        # It also made the committed index depend on which credentials the
        # generating machine held, so regenerating anywhere else produced a
        # diff. Restricted to names that have a file, because an import line
        # for a missing module would break `import *` and that name.
        exportable = sorted(
            name for name in all_config_tool_names if (output / f"{name}.py").exists()
        )
        init_path = generate_init(exportable, output)
        generated_paths.append(str(init_path))

    # Always ensure _shared_client.py exists (wrappers import it at call time)
    shared_client_path = output / "_shared_client.py"
    if not shared_client_path.exists():
        _create_shared_client(shared_client_path)
        generated_paths.append(str(shared_client_path))

    # Determine formatting behavior
    if format_enabled is None:
        # Enabled unless explicitly opted-out via env
        format_enabled = os.getenv("TOOLUNIVERSE_SKIP_FORMAT") != "1"

    if format_enabled:
        _format_files(generated_paths)

    print(f"✅ Generated {len(generated_paths)} files in {output}")


if __name__ == "__main__":
    # Lightweight CLI to allow opting out of formatting when run directly
    import argparse

    parser = argparse.ArgumentParser(description="Generate ToolUniverse tools")
    parser.add_argument(
        "--no-format",
        action="store_true",
        help="Do not run formatters on generated files",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force regeneration of all tools regardless of changes",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Print detailed change information",
    )
    args = parser.parse_args()
    main(
        format_enabled=not args.no_format,
        force_regenerate=args.force,
        verbose=args.verbose,
    )
