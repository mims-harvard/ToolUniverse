"""Registering ToolUniverse tools with FastMCP when we already hold the JSON Schema.

Two separate jobs:

* ``register_schema_passthrough_tool`` is for tool configs that explicitly opt
  into ``mcp_schema_mode`` ``"passthrough"`` because their authoritative schema
  contains nested unions or discriminators that a Python signature cannot
  represent faithfully.

* ``register_signature_tool`` is for all other tools.  Their listed schema is
  the one FastMCP derives from the generated Python signature, and calls are
  checked against that signature.  FastMCP takes about 2 ms of processor time
  per tool to derive it, which is most of the start of a server that lists every
  tool.  The schemas differ only in descriptions and config fragments, so
  FastMCP is asked once per kind of parameter, with placeholders, and the
  answers are filled in for each tool.
"""

from __future__ import annotations

import functools
import inspect
from copy import deepcopy
from typing import Annotated, Any, Awaitable, Callable, NamedTuple

from jsonschema import Draft202012Validator


def _validate_local_refs(schema: dict[str, Any]) -> None:
    """Reject remote references and malformed local JSON Pointer references."""

    def resolve_pointer(ref: str) -> None:
        if not ref.startswith("#"):
            raise ValueError(
                "MCP passthrough schemas may only contain local $ref values"
            )
        fragment = ref[1:]
        if not fragment:
            return
        if not fragment.startswith("/"):
            raise ValueError(
                "MCP passthrough schemas only support local JSON Pointer $ref values"
            )

        target: Any = schema
        for raw_token in fragment[1:].split("/"):
            token = raw_token.replace("~1", "/").replace("~0", "~")
            if isinstance(target, dict) and token in target:
                target = target[token]
            elif isinstance(target, list) and token.isdigit():
                index = int(token)
                if index >= len(target):
                    raise ValueError(f"Unresolvable local $ref: {ref}")
                target = target[index]
            else:
                raise ValueError(f"Unresolvable local $ref: {ref}")

    def walk(value: Any) -> None:
        if isinstance(value, dict):
            ref = value.get("$ref")
            if ref is not None:
                if not isinstance(ref, str):
                    raise ValueError(
                        "MCP passthrough schema $ref values must be strings"
                    )
                resolve_pointer(ref)
            for child in value.values():
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)

    walk(schema)


def register_schema_passthrough_tool(
    server: Any,
    *,
    name: str,
    description: str,
    parameters: dict[str, Any],
    annotations: Any,
    fn: Callable[..., Awaitable[str]],
) -> None:
    """Register a tool using an explicit Draft 2020-12 input schema.

    FastMCP normally validates calls from the Python signature it inspects.  A
    passthrough tool instead advertises the supplied schema and delegates to the
    existing ToolUniverse wrapper.  ToolUniverse's ``run_one_function`` remains
    the runtime validation boundary before the underlying tool is dispatched.
    """

    if not isinstance(parameters, dict):
        raise TypeError("MCP passthrough parameters must be a JSON Schema object")

    schema = deepcopy(parameters)
    Draft202012Validator.check_schema(schema)
    _validate_local_refs(schema)

    # Import from FastMCP's public tools namespace.  The concrete module path is
    # an implementation detail and may move within the supported 3.x range.
    from fastmcp.tools import FunctionTool

    async def schema_passthrough_function(**kwargs: Any) -> str:
        return await fn(**kwargs)

    schema_passthrough_function.__name__ = name
    schema_passthrough_function.__doc__ = fn.__doc__
    server.add_tool(
        FunctionTool(
            name=name,
            description=description,
            parameters=schema,
            annotations=annotations,
            fn=schema_passthrough_function,
        )
    )


class SignatureParameter(NamedTuple):
    """One parameter of a generated tool function, as its schema needs it."""

    python_type: Any
    required: bool
    description: Any
    schema_extra: dict[str, Any] | None


class _AskFastMCP(Exception):
    """This tool's schema has to come from FastMCP itself."""


_PLACEHOLDER = "tooluniverse-placeholder"


def _probe_tool(parameter: SignatureParameter | None = None) -> Any:
    """What FastMCP makes of a tool function with no parameter, or with this one."""
    from fastmcp.tools import FunctionTool
    from pydantic import Field

    async def probe(**kwargs: Any) -> str:
        return ""

    parameters = []
    if parameter is not None:
        extra = (
            {"json_schema_extra": parameter.schema_extra}
            if parameter.schema_extra
            else {}
        )
        field = Field(description=parameter.description, **extra)
        parameters.append(
            inspect.Parameter(
                "probe",
                inspect.Parameter.POSITIONAL_OR_KEYWORD,
                default=inspect.Parameter.empty if parameter.required else None,
                annotation=Annotated[parameter.python_type, field],
            )
        )
    probe.__signature__ = inspect.Signature(parameters)
    probe.__annotations__ = {
        **{item.name: item.annotation for item in parameters},
        "return": str,
    }
    return FunctionTool.from_function(probe, description=_PLACEHOLDER)


@functools.lru_cache(maxsize=1)
def _tool_without_parameters() -> Any:
    """FastMCP's own tool, or None if building one directly gives another tool.

    ``FunctionTool`` is a public class, but which fields ``from_function`` fills
    in may change between FastMCP versions.
    """
    probe = _probe_tool()
    direct = _function_tool(
        probe,
        name=probe.name,
        description=probe.description,
        parameters=probe.parameters,
        annotations=probe.annotations,
        fn=probe.fn,
    )
    same = all(
        getattr(direct, field) == getattr(probe, field)
        for field in type(probe).model_fields
    )
    return probe if same else None


def _function_tool(like: Any, **fields: Any) -> Any:
    from fastmcp.tools import FunctionTool

    return FunctionTool(
        return_type=like.return_type, output_schema=like.output_schema, **fields
    )


@functools.lru_cache(maxsize=512)
def _schema_with_placeholders(
    _type_repr: str, required: bool, extra_keys: tuple[str, ...], python_type: Any
) -> dict[str, Any] | None:
    """The input schema FastMCP derives for one parameter of this kind.

    ``_type_repr`` is part of the cache key because ``Union[int, str]`` and
    ``Union[str, int]`` are equal but give differently ordered schemas.

    None means that a placeholder did not come back where it was put.
    """
    extra = {key: {_PLACEHOLDER: key} for key in extra_keys}
    schema = _probe_tool(
        SignatureParameter(python_type, required, _PLACEHOLDER, extra)
    ).parameters
    prop = schema["properties"].get("probe", {})
    if (
        list(schema["properties"]) != ["probe"]
        or schema.get("required", []) != (["probe"] if required else [])
        or prop.get("description") != _PLACEHOLDER
        or any(prop.get(key) != value for key, value in extra.items())
    ):
        return None
    return schema


def _normalized(value: Any, parent_key: str | None = None) -> Any:
    """Copy a schema fragment with its keys in the order pydantic writes them.

    FastMCP also removes titles and resolves references; fragments that have any
    are left to it.
    """
    if isinstance(value, dict):
        if isinstance(value.get("title"), str) or "$ref" in value or "$defs" in value:
            raise _AskFastMCP
        keys = value if parent_key in ("properties", "default") else sorted(value)
        return {key: _normalized(value[key], key) for key in keys}
    if isinstance(value, list):
        return [_normalized(item, parent_key) for item in value]
    return value


def _derive_input_schema(parameters: dict[str, SignatureParameter]) -> dict[str, Any]:
    """The input schema FastMCP would derive from a signature of these parameters."""
    if not parameters:
        return deepcopy(_tool_without_parameters().parameters)
    root: dict[str, Any] = {}
    properties = {}
    for name, item in parameters.items():
        extra = item.schema_extra or {}
        # FastMCP refuses a first parameter called self or cls, writes the keys of
        # one called properties or default in another order, and fills in a missing
        # description from the docstring.
        if (
            name in ("self", "cls", "properties", "default")
            or not isinstance(item.description, str)
            or not item.description
            or "description" in extra
        ):
            raise _AskFastMCP
        schema = _schema_with_placeholders(
            repr(item.python_type),
            item.required,
            tuple(sorted(extra)),
            item.python_type,
        )
        if schema is None:
            raise _AskFastMCP
        filled = {**schema["properties"]["probe"], **extra}
        filled["description"] = item.description
        properties[name] = _normalized(filled)
        # Of a schema with required parameters, which has one key more.
        if not root or item.required:
            root = schema
    required = [name for name, item in parameters.items() if item.required]
    own = {"properties": properties, "required": required}
    return {key: own[key] if key in own else deepcopy(root[key]) for key in root}


def register_signature_tool(
    server: Any,
    *,
    name: str,
    description: Any,
    parameters: dict[str, SignatureParameter],
    annotations: Any,
    fn: Callable[..., Awaitable[str]],
) -> None:
    """Register ``fn``, whose signature consists of ``parameters``, as a tool.

    The same as ``server.tool(description=..., annotations=...)(fn)``, which is
    also what happens whenever the schema cannot be put together from parts.
    """
    from fastmcp import FastMCP

    try:
        like = _tool_without_parameters()
        if (
            like is None
            or not isinstance(description, str)
            or getattr(server.tool, "__func__", None) is not FastMCP.tool
        ):
            raise _AskFastMCP
        tool = _function_tool(
            like,
            name=name,
            description=description,
            parameters=_derive_input_schema(parameters),
            annotations=annotations,
            fn=fn,
        )
    except Exception:
        # Including anything unexpected from another FastMCP version: a slower
        # start is better than a missing tool.
        server.tool(description=description, annotations=annotations)(fn)
        return
    server.add_tool(tool)
