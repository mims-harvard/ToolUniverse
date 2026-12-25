"""One malformed user file costs its own entries, not the whole catalogue.

A config whose "name" was an object, in the workspace, ended load_tools() with
"unhashable type: 'dict'", so no tool loaded at all. The same held for several other
fields and for every way a user's file reaches the catalogue.
"""

import importlib.metadata
import json
import logging
import types

import pytest

from tooluniverse import ToolUniverse, tool_registry

pytestmark = pytest.mark.unit


def config(name="user_good", **fields):
    return {
        "name": name,
        "type": "NoSuchType",
        "description": "A tool.",
        "parameter": {"type": "object", "properties": {}},
        **fields,
    }


def without(field):
    return {key: value for key, value in config("bad").items() if key != field}


BAD_ENTRIES = {
    "name missing": (without("name"), 'no "name"'),
    "name dict": (config({"a": 1}), '"name" that is not a string but dict'),
    "name list": (config(["a"]), '"name" that is not a string but list'),
    "name int": (config(5), '"name" that is not a string but int'),
    "name null": (config(None), '"name" that is not a string but NoneType'),
    "name blank": (config(" "), 'empty "name"'),
    "string": ("bad", "not an object but str"),
    "list": ([config("bad")], "not an object but list"),
    "null": (None, "not an object but NoneType"),
    "description missing": (without("description"), "('bad') has no \"description\""),
    "description null": (config("bad", description=None), '"description" that is not'),
    "type list": (config("bad", type=["X"]), '"type" of the wrong type'),
    "category dict": (config("bad", category={}), '"category" of the wrong type'),
    "annotations int": (config("bad", mcp_annotations=5), '"mcp_annotations"'),
    "aliases int": (config("bad", aliases=5), '"aliases" of the wrong type'),
    "aliases of dicts": (config("bad", aliases=[{}]), "entries that are not strings"),
    "keys null": (config("bad", required_api_keys=None), '"required_api_keys"'),
}


@pytest.fixture
def warnings_seen():
    """Messages of both loggers involved; neither propagates to caplog reliably."""
    seen = []

    class Keep(logging.Handler):
        def emit(self, record):
            if record.levelno >= logging.WARNING:
                seen.append(record.getMessage())

    handler = Keep()
    loggers = [ToolUniverse(load_workspace=False).logger, tool_registry.logger]
    for logger in loggers:
        logger.addHandler(handler)
    yield seen
    for logger in loggers:
        logger.removeHandler(handler)


@pytest.fixture
def load(tmp_path, monkeypatch):
    """Load one packaged-like tool plus whatever the test put in the workspace."""
    monkeypatch.setenv("TOOLUNIVERSE_CONNECTIONS_FILE", str(tmp_path / "saved.json"))
    monkeypatch.setattr(tool_registry, "_config_registry", {})
    monkeypatch.setattr(tool_registry, "_list_config_registry", [])
    monkeypatch.setattr(tool_registry, "_tool_registry", {})
    base = tmp_path / "base.json"
    base.write_text(json.dumps([config("other_tool")]))
    (tmp_path / "home").mkdir()

    def run(**kwargs):
        tu = ToolUniverse(
            tool_files={"base": str(base)},
            keep_default_tools=False,
            workspace=str(tmp_path / "home"),
        )
        tu.load_tools(**kwargs)
        return set(tu.all_tool_dict)

    return run


def from_workspace(path, text, load, monkeypatch):
    file = path / "home" / "mine.json"
    file.write_text(text)
    return file, load()


def from_tool_config_files(path, text, load, monkeypatch):
    file = path / "mine.json"
    file.write_text(text)
    return file, load(tool_config_files={"mine": str(file)})


def from_profile_source(path, text, load, monkeypatch):
    (path / "pack").mkdir()
    file = path / "pack" / "mine.json"
    file.write_text(text)
    (path / "home" / "profile.yaml").write_text(
        f"name: p\nversion: 1.0.0\nsources: ['{path / 'pack'}']\n"
    )
    # load_tools() starts over; what the Profile gave is there after construction.
    names = []
    original = ToolUniverse.load_profile

    def load_profile(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        names.extend(self.all_tool_dict)
        return result

    monkeypatch.setattr(ToolUniverse, "load_profile", load_profile)
    load()
    return file, set(names)


def from_plugin(path, text, load, monkeypatch):
    (path / "plug" / "data").mkdir(parents=True)
    file = path / "plug" / "data" / "mine.json"
    file.write_text(text)
    module = types.ModuleType("plug_for_test")
    module.__file__ = str(path / "plug" / "__init__.py")
    entry = types.SimpleNamespace(name="plug", value="plug", load=lambda: module)
    monkeypatch.setattr(importlib.metadata, "entry_points", lambda **_: [entry])
    monkeypatch.setattr(tool_registry, "_discovered_plugin_names", set())
    tool_registry._discover_entry_point_plugins()
    return file, load()


def from_python_list(path, text, load, monkeypatch):
    file = path / "home" / "mine.py"
    file.write_text(
        "import json\nfrom tooluniverse.tool_registry import register_tool_configs\n"
        f"register_tool_configs(json.loads({text!r}))\n"
    )
    return file, load()


ROUTES = [
    from_workspace,
    from_tool_config_files,
    from_profile_source,
    from_plugin,
    from_python_list,
]


# Every case by one route, and one case of each kind by the others: they share a check.
@pytest.mark.parametrize(
    "case, route",
    [(case, from_tool_config_files) for case in BAD_ENTRIES]
    + [
        (case, route)
        for case in ("name dict", "string", "description missing", "type list")
        for route in ROUTES
        if route is not from_tool_config_files
    ],
)
def test_bad_entry_is_skipped_and_named(
    case, route, tmp_path, load, monkeypatch, warnings_seen
):
    entry, problem = BAD_ENTRIES[case]
    file, names = route(tmp_path, json.dumps([entry, config()]), load, monkeypatch)
    assert names == {"other_tool", "user_good"}
    assert any(
        str(file) in message and "entry 1" in message and problem in message
        for message in warnings_seen
    ), warnings_seen


@pytest.mark.parametrize("route", ROUTES[:4])
@pytest.mark.parametrize("text", ["[{", "5", "null", '"tools"'])
def test_file_that_is_no_list_of_configs_is_named(
    text, route, tmp_path, load, monkeypatch, warnings_seen
):
    file, names = route(tmp_path, text, load, monkeypatch)
    assert names == {"other_tool"}
    assert any(str(file) in message for message in warnings_seen), warnings_seen


@pytest.mark.parametrize("route", ROUTES[:3])
def test_object_of_configs_with_a_key_called_name(
    route, tmp_path, load, monkeypatch, warnings_seen
):
    """The file that was reported: configs under keys, one of the keys "name"."""
    text = json.dumps({"name": config("a"), "other": config("b")})
    file, names = route(tmp_path, text, load, monkeypatch)
    assert names == {"other_tool"}
    assert any(str(file) in message for message in warnings_seen), warnings_seen


@pytest.mark.parametrize("case", ["name dict", "description missing", "type list"])
def test_bad_decorator_config(case, tmp_path, load, warnings_seen):
    entry, problem = BAD_ENTRIES[case]
    file = tmp_path / "home" / "mine.py"
    file.write_text(
        "from tooluniverse.tool_registry import register_tool\n"
        f"@register_tool('Bad', config={entry!r})\nclass Bad:\n    pass\n"
        f"@register_tool('Good', config={config()!r})\nclass Good:\n    pass\n"
    )
    assert load() == {"other_tool", "user_good"}
    assert any(str(file) in m and problem in m for m in warnings_seen), warnings_seen


def test_python_file_that_exits_or_cannot_be_found(tmp_path, load, warnings_seen):
    exits = tmp_path / "home" / "exits.py"
    exits.write_text("import sys\nsys.exit(1)\n")
    link = tmp_path / "home" / "link.py"
    link.symlink_to(tmp_path / "gone.py")
    assert load() == {"other_tool"}
    for file in (exits, link):
        assert any(str(file) in message for message in warnings_seen), warnings_seen


@pytest.mark.parametrize(
    "text",
    ["a: [", "[1, 2]", "name: p\ndescription:\n", "name: p\nrequired_env: 5\n"],
)
def test_malformed_profile(text, tmp_path, load, warnings_seen):
    file = tmp_path / "home" / "profile.yaml"
    file.write_text(text)
    assert load() == {"other_tool"}
    assert any("profile.yaml" in message for message in warnings_seen), warnings_seen


def test_malformed_connections(tmp_path, load, warnings_seen):
    saved = tmp_path / "saved.json"
    connection = {"kind": "platform", "name": "x", "resource_id": "r"}
    document = [{**connection, "tool_name": 5}, {**connection, "tool_name": "remote_x"}]
    saved.write_text(json.dumps(document))
    assert load() == {"other_tool", "remote_x"}
    assert any(str(saved) in message for message in warnings_seen), warnings_seen

    warnings_seen.clear()
    saved.write_text("[{")
    assert load() == {"other_tool"}
    assert any(str(saved) in message for message in warnings_seen), warnings_seen


def test_good_files_give_no_warning(tmp_path, load, warnings_seen):
    """Null in an optional field, and the file ``tu connect`` keeps in the home folder."""
    home = tmp_path / "home"
    good = config(aliases=None, category=None, optional_api_keys=None)
    (home / "mine.json").write_text(json.dumps(good))
    (home / "connections.json").write_text('{"version": 1, "connections": []}')
    assert load() == {"other_tool", "user_good"}
    assert warnings_seen == []


def test_many_bad_entries_give_one_short_warning(tmp_path, load, warnings_seen):
    file = tmp_path / "mine.json"
    file.write_text(json.dumps([{}] * 40))
    load(tool_config_files={"mine": str(file)})
    (message,) = [m for m in warnings_seen if str(file) in m]
    assert message.startswith("Skipped 40 of 40") and message.endswith("35 more")
