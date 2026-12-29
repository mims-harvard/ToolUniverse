"""What tools/list says about an input is what the tool's config says about it.

The listed schemas used to be derived from the generated Python signature, which
knows neither defaults nor allowed values nor limits. Calls are still checked
against that signature, so the listed schema also has to take whatever a call may
send: some clients check arguments themselves before they send them.
"""

import asyncio
import json

import pytest
from fastmcp import Client
from jsonschema import Draft202012Validator

from tooluniverse import ToolUniverse
from tooluniverse.smcp import SMCP

pytestmark = pytest.mark.unit


def _config(properties, required=(), name="t", **root):
    return {
        "name": name,
        "type": "Any",
        "description": "Does it.",
        "parameter": {
            "type": "object",
            "properties": properties,
            "required": list(required),
            **root,
        },
    }


def _server(*configs):
    server = SMCP(
        name="own",
        tooluniverse_config={},
        auto_expose_tools=False,
        search_enabled=False,
    )
    for config in configs:
        server._create_mcp_tool_from_tooluniverse(config)
    return server


def _listed(server):
    async def ask():
        async with Client(server) as client:
            return await client.list_tools()

    return {
        tool.name: tool.model_dump(mode="json", by_alias=True)["inputSchema"]
        for tool in asyncio.run(ask())
    }


def _list_one(properties, required=(), **root):
    return _listed(_server(_config(properties, required, **root)))["t"]


def test_defaults_allowed_values_and_limits_are_listed():
    listed = _list_one(
        {
            "limit": {
                "type": "integer",
                "minimum": 1,
                "maximum": 50,
                "default": 10,
                "description": "Rows.",
            },
            "species": {"type": "string", "enum": ["human", "mouse"]},
            "id": {"type": "string", "pattern": "^P", "minLength": 2},
        },
        ["id"],
    )
    assert listed == {
        "additionalProperties": False,
        "properties": {
            "id": {"type": "string", "pattern": "^P", "minLength": 2},
            "limit": {
                "type": ["integer", "string", "null"],
                "minimum": 1,
                "maximum": 50,
                "default": 10,
                "description": "Rows.",
            },
            "species": {"type": ["string", "null"], "enum": ["human", "mouse", None]},
        },
        "required": ["id"],
        "type": "object",
    }


@pytest.mark.parametrize(
    ("own", "optional"),
    [
        ({"type": ["integer", "null"]}, {"type": ["integer", "null"]}),
        ({"type": ["null", "string"]}, {"type": ["null", "string"]}),
        ({"const": "search"}, {"type": ["string", "null"], "enum": ["search", None]}),
        ({"type": "array"}, {"type": ["array", "null"], "items": {}}),
        (
            {"type": "object", "properties": {"a": {"type": "string", "default": "x"}}},
            {
                "type": ["object", "null"],
                "properties": {"a": {"type": "string", "default": "x"}},
            },
        ),
        (
            {"oneOf": [{"type": "string", "minLength": 3}, {"type": "array"}]},
            {
                "oneOf": [
                    {"type": "string", "minLength": 3},
                    {"type": "array", "items": {}},
                    {"type": "null"},
                ]
            },
        ),
        # The signature takes only text here, so a list must not be offered.
        (
            {"anyOf": [{"type": "string"}, {"type": "array", "items": {}}]},
            {
                "anyOf": [{"type": "string"}, {"type": "null"}],
                "default": None,
                "description": "a parameter",
            },
        ),
    ],
)
def test_null_is_listed_for_optional_inputs(own, optional):
    assert _list_one({"a": own})["properties"]["a"] == optional


def test_a_required_input_does_not_take_null():
    listed = _list_one({"a": {"type": "string", "enum": ["x"]}}, ["a"])
    assert listed["properties"]["a"] == {"type": "string", "enum": ["x"]}


def test_inputs_are_listed_under_the_name_calls_use():
    listed = _list_one({"from": {"type": "string"}, "a-b": {"type": "string"}}, ["a-b"])
    assert list(listed["properties"]) == ["a_b", "from_"]
    assert listed["required"] == ["a_b"]


@pytest.mark.parametrize("combiner", ["oneOf", "anyOf", "allOf"])
def test_no_combiner_is_listed_at_the_top(combiner):
    """The Claude API refuses a tool that has one."""
    listed = _list_one({"a": {"type": "string"}}, **{combiner: [{"required": ["a"]}]})
    assert set(listed) <= {"type", "properties", "required", "additionalProperties"}


@pytest.mark.parametrize(
    "broken",
    [
        {"type": "string", "required": True, "enum": []},
        {"type": "object", "properties": {"b": {"type": "string", "required": True}}},
        {"type": "integer", "minimum": "1"},
        {"type": "integer", "minimum": 1, "exclusiveMinimum": True},
        {
            "type": "object",
            "properties": {"b": {"type": "array", "items": [{"type": "string"}]}},
            "minimum": 1,
        },
    ],
)
def test_a_schema_that_is_not_valid_is_not_passed_on(broken):
    listed = _list_one({"a": broken, "b": {"type": "string", "default": "kept"}})
    assert "minimum" not in listed["properties"]["a"]
    assert "enum" not in listed["properties"]["a"]
    assert listed["properties"]["b"]["default"] == "kept"


def test_required_written_on_the_input_itself():
    listed = _list_one({"a": {"type": "string", "required": True, "default": "x"}})
    assert listed["properties"]["a"] == {"type": "string", "default": "x"}
    assert listed["required"] == ["a"]


def _values(schema):
    """Arguments worth trying for an input, whatever its schema says."""
    values = [None, "text", 5, "5", 2.0, 2.5, True, "true", ["a"], [1], [], {"a": 1}]
    limits = [schema[k] for k in ("minimum", "maximum", "default") if k in schema]
    return values + limits + schema.get("enum", [])


def test_shipped_tools_list_their_own_schemas():
    tu = ToolUniverse()
    tu.load_tools()
    combined = [
        config
        for config in tu.all_tools
        if {"oneOf", "anyOf", "allOf"} & set(config["parameter"])
    ]
    configs = tu.all_tools[::20] + combined
    listed = _listed(_server(*{c["name"]: c for c in configs}.values()))
    shown = 0
    for config in configs:
        schema = listed[config["name"]]
        Draft202012Validator.check_schema(schema)
        assert not {"oneOf", "anyOf", "allOf"} & set(schema)
        if config in combined:
            continue
        own = config["parameter"]["properties"]
        for name, prop in schema["properties"].items():
            for key in ("default", "minimum", "maximum", "pattern", "description"):
                if name in own and key in own[name] and "anyOf" not in own[name]:
                    assert prop[key] == own[name][key], (config["name"], name)
                    shown += key != "description"
            for value in (own.get(name) or {}).get("enum", []):
                assert value in prop["enum"], (config["name"], name)
    assert shown > 100


def test_calls_are_treated_as_before(monkeypatch):
    """The same arguments are taken, refused and passed on as FastMCP would do."""
    properties = {
        "n": {"type": "integer", "minimum": 1, "default": 3},
        "f": {"type": "number"},
        "b": {"type": "boolean", "default": True},
        "e": {"type": "string", "enum": ["x", "y"]},
        "l": {"type": "array", "items": {"type": "string"}},
        "o": {"oneOf": [{"type": "string"}, {"type": "array"}]},
        "u": {"type": ["string", "null"], "default": "d"},
        "c-d": {"const": "only"},
    }
    config = _config(properties, ["e"])
    own, derived = _server(config), _server(config)
    (tool,) = asyncio.run(derived.get_tools()).values()
    derived.local_provider.remove_tool("t")
    derived.tool(description=tool.description, annotations=tool.annotations)(tool.fn)

    calls = [{}, {"e": "x", "unknown": 1}, {"e": None}]
    for name, prop in properties.items():
        name = name.replace("-", "_")
        calls += [{"e": "x", name: value} for value in _values(prop)]

    async def answers(server):
        monkeypatch.setattr(
            server.tooluniverse, "run_one_function", lambda call, **_: call["arguments"]
        )
        async with Client(server) as client:
            results = [
                await client.call_tool("t", call, raise_on_error=False)
                for call in calls
            ]
        return [(r.is_error, r.content[0].text) for r in results]

    before, after = asyncio.run(answers(derived)), asyncio.run(answers(own))
    assert after == before
    assert json.loads(after[3][1]) == {"e": "x"}
    assert {refused for refused, _ in after} == {True, False}
    # What the tool then gets within its limits, a client may send.
    validator = Draft202012Validator(_listed(own)["t"])
    for call in ({"e": "x", "n": "5"}, {"e": "x", "b": "true"}, {"e": "x", "n": None}):
        assert not after[calls.index(call)][0]
        assert validator.is_valid(call)


def test_every_shipped_input_python_cannot_name_is_listed_renamed():
    """No tool lists an input under a name a call cannot use.

    ``test_inputs_are_listed_under_the_name_calls_use`` proves the rule on a
    schema written here; this one holds it over the tools that ship, so a new
    tool whose API names an input ``from`` or ``date-max`` cannot list that name
    and leave a client sending an argument the server will not take.

    The shipped-tool test above cannot catch this: it asserts ``if name in own``,
    and a renamed input is listed under a name that is by definition not in the
    config, so every assertion is skipped for exactly these inputs.
    """
    import keyword

    tu = ToolUniverse()
    tu.load_tools()
    affected = {}
    for config in tu.all_tools:
        properties = (config.get("parameter") or {}).get("properties")
        if not isinstance(properties, dict):
            continue
        odd = [
            name
            for name in properties
            if not name.isidentifier() or keyword.iskeyword(name)
        ]
        if odd:
            affected[config["name"]] = (config, odd)

    assert affected, "no shipped tool names an input Python cannot; test is vacuous"

    listed = _listed(_server(*(config for config, _ in affected.values())))
    for name, (_, odd) in affected.items():
        shown = set(listed[name]["properties"])
        assert not shown & set(odd), (name, sorted(shown & set(odd)))
        assert len(shown) >= len(odd), (name, sorted(shown))


def test_a_listable_default_is_never_silently_left_out():
    """Every default that can be listed, is.

    ``register_signature_tool`` falls back to ``server.tool(...)`` inside a bare
    ``except Exception``: a thinner schema beats a missing tool, but the fall
    back is silent, so a tool that stops listing its own schema after a config
    edit returns to the old listing with nothing to show for it.

    The assertion is on the value, not the key: the fall back emits
    ``"default": null`` for every input, so a test that only looks for the key
    passes while the real default has gone.

    This is the invariant rather than a count, which would move with the tools
    that happen to load: a tool whose schema has no combiner at the top has no
    reason to fall back, so each of its config defaults must appear. Measured
    over the shipped corpus, the number left out is 0; 38 tools do fall back,
    every one of them for the declared reason.
    """
    import keyword

    def listed_name(name):
        if name.isidentifier() and not keyword.iskeyword(name):
            return name
        return name.replace("-", "_") + ("_" if keyword.iskeyword(name) else "")

    tu = ToolUniverse()
    tu.load_tools()
    configs = [
        config
        for config in tu.all_tools
        if isinstance((config.get("parameter") or {}).get("properties"), dict)
        and not {"oneOf", "anyOf", "allOf"} & set(config["parameter"])
    ]
    assert len(configs) > 1000, len(configs)

    listed = _listed(_server(*configs))
    left_out = []
    checked = 0
    for config in configs:
        shown = listed[config["name"]]["properties"]
        for name, prop in config["parameter"]["properties"].items():
            if not isinstance(prop, dict) or "anyOf" in prop:
                continue
            if prop.get("default") is None:
                continue
            checked += 1
            listed_prop = shown.get(listed_name(name)) or {}
            # The value, not the key: the fall-back path emits "default": null
            # for every input, so presence alone passes while the real default
            # has been lost.
            if listed_prop.get("default") != prop["default"]:
                left_out.append(
                    (config["name"], name, listed_prop.get("default", "<absent>"))
                )

    assert checked > 500, checked
    assert left_out == [], left_out[:20]
