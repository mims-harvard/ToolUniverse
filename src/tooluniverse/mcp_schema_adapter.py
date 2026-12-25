"""Registering ToolUniverse tools with FastMCP when we already hold the JSON Schema.

Two separate jobs:

* ``register_schema_passthrough_tool`` is for tool configs that explicitly opt
  into ``mcp_schema_mode`` ``"passthrough"`` because their authoritative schema
  contains nested unions or discriminators that a Python signature cannot
  represent faithfully.

* ``register_signature_tool`` is for all other tools.  Calls are checked against
  the generated Python signature, which is lenient, but what is listed is the
  tool's own input schema: the schema FastMCP derives from the signature has
  lost the defaults, the allowed values and the limits, and takes about 2 ms of
  processor time per tool to derive.
"""

from __future__ import annotations

import functools
import inspect
from copy import deepcopy
from typing import Any, Awaitable, Callable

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


class _AskFastMCP(Exception):
    """This tool has to be registered by FastMCP itself."""


@functools.lru_cache(maxsize=1)
def _tool_without_parameters() -> Any:
    """FastMCP's own tool, or None if building one directly gives another tool.

    ``FunctionTool`` is a public class, but which fields ``from_function`` fills
    in may change between FastMCP versions.
    """
    from fastmcp.tools import FunctionTool

    async def probe(**kwargs: Any) -> str:
        return ""

    # Set the way the generated tool functions have them, without a return type.
    probe.__signature__ = inspect.Signature()
    probe.__annotations__ = {"return": str}
    derived = FunctionTool.from_function(probe, description="probe")
    direct = _function_tool(
        derived,
        name=derived.name,
        description=derived.description,
        parameters=derived.parameters,
        annotations=derived.annotations,
        fn=derived.fn,
    )
    same = all(
        getattr(direct, field) == getattr(derived, field)
        for field in type(derived).model_fields
    )
    return derived if same else None


def _function_tool(like: Any, **fields: Any) -> Any:
    from fastmcp.tools import FunctionTool

    return FunctionTool(
        return_type=like.return_type, output_schema=like.output_schema, **fields
    )


_TYPES = {"string", "integer", "number", "boolean", "array", "object", "null"}
_ROOT_KEYS = {"type", "properties", "required", "additionalProperties"}
_ROOT_NOTES = {"title", "description", "$schema", "$id", "$comment"}


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_count(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


def _is_schema(value: Any) -> bool:
    """Whether a schema fragment is valid JSON Schema and stands on its own.

    Validating with ``jsonschema`` would cost more than the derivation that is
    being avoided. This looks at the same things for the keywords tools use;
    whatever fails is listed as FastMCP derives it.
    """
    if isinstance(value, bool):
        return True
    return isinstance(value, dict) and all(
        isinstance(key, str) and _KEYWORDS.get(key, _anything)(item)
        for key, item in value.items()
    )


def _anything(value: Any) -> bool:
    return True


def _is_schema_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(map(_is_schema, value))


def _is_schema_map(value: Any) -> bool:
    return isinstance(value, dict) and all(
        isinstance(key, str) and _is_schema(item) for key, item in value.items()
    )


def _is_type(value: Any) -> bool:
    names = value if isinstance(value, list) else [value]
    return bool(names) and all(isinstance(n, str) and n in _TYPES for n in names)


_KEYWORDS: dict[str, Callable[[Any], bool]] = {
    "type": _is_type,
    "enum": lambda value: isinstance(value, list) and bool(value),
    "required": lambda value: isinstance(value, list) and all(map(_is_text, value)),
    "uniqueItems": lambda value: isinstance(value, bool),
    **dict.fromkeys(("description", "title", "format", "pattern"), _is_text),
    **dict.fromkeys(("properties", "patternProperties"), _is_schema_map),
    **dict.fromkeys(("anyOf", "oneOf", "allOf", "prefixItems"), _is_schema_list),
    **dict.fromkeys(
        (
            "items",
            "additionalProperties",
            "propertyNames",
            "contains",
            "not",
            "if",
            "then",
            "else",
        ),
        _is_schema,
    ),
    **dict.fromkeys(
        ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"),
        _is_number,
    ),
    **dict.fromkeys(
        (
            "minLength",
            "maxLength",
            "minItems",
            "maxItems",
            "minProperties",
            "maxProperties",
        ),
        _is_count,
    ),
    # A reference may point outside the fragment.
    **dict.fromkeys(
        ("$ref", "$dynamicRef", "$defs", "definitions", "$id", "$anchor"),
        lambda value: False,
    ),
}


def _allows_null(schema: Any) -> bool:
    """Whether an option without further conditions than its type takes null."""
    declared = schema.get("type") if isinstance(schema, dict) else None
    return declared == "null" or (isinstance(declared, list) and "null" in declared)


def _listed_property(schema: Any, required: bool) -> dict[str, Any] | None:
    """The tool's own schema of one input, taking everything a call may send.

    None if the generated signature may refuse what this schema allows, or if
    the schema is not valid.
    """
    if not isinstance(schema, dict):
        return None
    # A boolean here is the older way to write the list next to "properties".
    own = {
        key: value
        for key, value in schema.items()
        if key != "required" or isinstance(value, list)
    }
    if not _is_schema(own):
        return None
    own = deepcopy(own)
    declared = own.pop("type", None)
    options = own.get("oneOf")
    if options is not None:
        # The signature is made from the options, and only from their types.
        if not all(isinstance(o, dict) and _is_text(o.get("type")) for o in options):
            return None
    elif declared is None:
        # The signature takes a string when no type is given.
        if any(key in own for key in ("anyOf", "allOf", "not", "if")) or not all(
            map(_is_text, own.get("enum", [own.get("const", "")]))
        ):
            return None
        declared = "string"

    types = [declared] if isinstance(declared, str) else list(declared or [])
    # Calls may give a number or a boolean as text, which clients that check
    # arguments themselves have to know.
    if options is None and declared in ("integer", "number", "boolean"):
        types.append("string")
    # They may also give null for an input they leave out. A model held to a
    # schema in which every input is required has no other way to leave one out.
    if not required:
        if types and "null" not in types:
            types.append("null")
        if options is not None and not any(map(_allows_null, options)):
            options.append({"type": "null"})
        if "const" in own:
            own.setdefault("enum", [own.pop("const")])
        if "enum" in own and None not in own["enum"]:
            own["enum"].append(None)
        if any(key in own for key in ("anyOf", "allOf", "not", "if", "const")):
            return None
    # Some model providers refuse an array that does not mention its items.
    for part in [{"type": types, "items": own.get("items")}, *(options or [])]:
        if "array" in part["type"] and part.get("items") is None:
            (own if part["type"] is types else part)["items"] = {}
    if not types:
        return own
    return {"type": types if len(types) > 1 else types[0], **own}


def _listed_input_schema(
    like: Any,
    schema: dict[str, Any],
    required: list[str],
    names: dict[str, str],
    derive: Callable[[], dict[str, Any]],
) -> dict[str, Any]:
    """The tool's own input schema, for inputs called ``names[original name]``."""
    # The Claude API refuses a tool with oneOf, anyOf or allOf at the top.
    if (
        set(schema) - _ROOT_KEYS - _ROOT_NOTES
        or schema.get("type", "object") != "object"
        # FastMCP does not take these names for a first parameter.
        or not {"self", "cls"}.isdisjoint(names)
    ):
        raise _AskFastMCP
    properties = {}
    derived = None
    for original, name in names.items():
        listed = _listed_property(schema["properties"][original], original in required)
        if listed is None:
            derived = derived or derive()
            listed = derived["properties"][name]
        properties[name] = listed
    # Also says that no other arguments are taken, which FastMCP enforces.
    result = deepcopy(like.parameters)
    result["properties"] = properties
    listed_required = [name for original, name in names.items() if original in required]
    if listed_required:
        result["required"] = listed_required
    return result


def register_signature_tool(
    server: Any,
    *,
    name: str,
    description: Any,
    schema: dict[str, Any],
    required: list[str],
    names: dict[str, str],
    annotations: Any,
    fn: Callable[..., Awaitable[str]],
) -> None:
    """Register ``fn``, which was generated from ``schema``, as a tool.

    ``names`` maps every input in ``schema`` to its name in the signature.
    Calls are treated as those of ``server.tool(...)(fn)``, which is also what
    registers the tool when its own schema cannot be listed.
    """
    from fastmcp import FastMCP
    from fastmcp.tools import FunctionTool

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
            parameters=_listed_input_schema(
                like,
                schema,
                required,
                names,
                lambda: FunctionTool.from_function(fn).parameters,
            ),
            annotations=annotations,
            fn=fn,
        )
    except Exception:
        # Including anything unexpected from another FastMCP version: a less
        # complete schema is better than a missing tool.
        server.tool(description=description, annotations=annotations)(fn)
        return
    server.add_tool(tool)
