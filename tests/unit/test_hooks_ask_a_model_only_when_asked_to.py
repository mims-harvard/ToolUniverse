"""When hooks call a model, and how a hook config is found and reloaded."""

import copy
import json
import os
import stat

import pytest

from tooluniverse.agentic_tool import API_KEY_ENV_VARS, AgenticTool
from tooluniverse.base_tool import BaseTool
from tooluniverse.default_config import default_tool_files
from tooluniverse.execute_function import ToolUniverse
from tooluniverse.output_hook import FileSaveHook, HookManager, SummarizationHook
from tooluniverse.utils import validate_hook_config

pytestmark = pytest.mark.unit

LONG = {
    "name": "long_answer",
    "type": "LongAnswer",
    "description": "Answers with n characters",
    "parameter": {"type": "object", "properties": {"n": {"type": "integer"}}},
}


class LongAnswer(BaseTool):
    def run(self, arguments=None, **kwargs):
        return "A" * arguments["n"]


@pytest.fixture
def model(monkeypatch, tmp_path):
    """Every call that would reach a model: the check of its key, and each summary."""
    for names in API_KEY_ENV_VARS.values():
        for name in names:
            monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("TOOLUNIVERSE_PROFILE", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("TOOLUNIVERSE_HOME", str(tmp_path / "workspace"))
    (tmp_path / "workspace").mkdir()
    (tmp_path / "workspace" / "profile.yaml").write_text("name: empty\n")
    calls = []

    def check_key(self, *args, **kwargs):
        calls.append("check")
        self._is_available = True
        return True

    def summarise(self, arguments, *args, **kwargs):
        calls.append("summary")
        return "s" * 2000

    monkeypatch.setattr(AgenticTool, "_try_api", check_key)
    monkeypatch.setattr(AgenticTool, "run", summarise)
    return calls


@pytest.fixture
def answer(model):
    """Start a ToolUniverse, ask a tool for n characters, return them."""
    started = []

    def _answer(n, **options):
        files = {
            name: default_tool_files[name]
            for name in ("uniprot", "output_summarization")
        }
        tu = ToolUniverse(tool_files=files, keep_default_tools=False, **options)
        started.append(tu)
        tu.load_tools(["uniprot"])
        tu.register_custom_tool(LongAnswer, tool_name="LongAnswer", tool_config=LONG)
        call = {"name": "long_answer", "arguments": {"n": n}}
        return tu.run_one_function(call, use_cache=False)

    yield _answer
    for tu in started:
        tu.close()


def test_without_hooks_no_model_is_asked(answer, model, monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    for size in (100, 6_000, 500_000):
        assert answer(size) == "A" * size
        assert answer(size, hook_type="SummarizationHook") == "A" * size
        assert answer(size, hooks_enabled=True, hook_type="FileSaveHook")
    assert model == []


@pytest.mark.parametrize(
    "options, size, calls",
    [
        ({}, 5_000, []),
        ({}, 5_001, ["check", "summary"]),
        ({}, 96_000, ["check", "summary"]),
        # three parts, and their summaries of 2,000 each merged into one of 3,000
        ({}, 200_000, ["check"] + ["summary"] * 4),
        ({"hook_type": "SummarizationHook"}, 60_000, ["check"] + ["summary"] * 3),
    ],
)
@pytest.mark.parametrize("key_in", ["environment", "workspace .env"])
def test_the_documented_start_summarises(
    answer, model, monkeypatch, tmp_path, key_in, options, size, calls
):
    if key_in == "environment":
        monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    else:
        (tmp_path / "workspace" / ".env").write_text("OPENROUTER_API_KEY=key\n")
        # the .env loader writes to os.environ: let monkeypatch take it out again
        monkeypatch.setenv("OPENROUTER_API_KEY", "")
        monkeypatch.delenv("OPENROUTER_API_KEY")
    result = answer(size, hooks_enabled=True, **options)
    assert (result == "A" * size) == (not calls)
    assert model == calls


def test_without_a_key_the_output_comes_back_whole(answer, model):
    assert answer(9_000, hooks_enabled=True) == "A" * 9_000
    assert model == []


@pytest.mark.parametrize("key", ["", "key"])
def test_hooks_leave_an_empty_registry_empty(model, monkeypatch, key):
    """The first call of a session loads every tool, but only when there is none."""
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    tu = ToolUniverse(
        tool_files={},
        keep_default_tools=False,
        hooks_enabled=True,
        load_workspace=False,
    )
    assert tu.all_tool_dict == {}
    tu.close()


def test_a_key_set_later_counts_when_hooks_are_switched_on(model, monkeypatch):
    manager = HookManager({}, None)
    assert not manager.enabled and manager.hooks == []
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda self, hooks: None)
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    manager.toggle_hooks(True)
    assert manager.enabled and manager.hooks


def test_file_hooks_of_a_profile_run_without_a_model(model, tmp_path):
    (tmp_path / "workspace" / "profile.yaml").write_text(
        "name: p\nhooks:\n  - type: FileSaveHook\n    config:\n"
        f"      temp_dir: {json.dumps(str(tmp_path / 'saved'))}\n"
    )
    tu = ToolUniverse(tool_files={}, keep_default_tools=False)
    try:
        assert tu.hooks_enabled
        result = tu.hook_manager.apply_hooks("text", "T", {}, {})
        assert result["file_path"].startswith(str(tmp_path / "saved"))
    finally:
        tu.close()


def _config(name, **settings):
    hook = {
        "name": name,
        "type": "FileSaveHook",
        "conditions": {"content_type": "text"},
    }
    return {"hooks": [hook], **settings}


def _write(path, content):
    path.write_text(content if isinstance(content, str) else json.dumps(content))
    return str(path)


def test_config_path_is_read(model, tmp_path):
    path = _write(tmp_path / "mine.json", _config("mine", exclude_tools=["A"]))
    manager = HookManager({"config_path": path}, None)
    assert [hook.name for hook in manager.hooks] == ["mine"]
    assert manager._is_hook_tool("A")
    # a setting given next to the path wins
    manager = HookManager({"config_path": path, "exclude_tools": ["B"]}, None)
    assert manager._is_hook_tool("B") and not manager._is_hook_tool("A")


def test_a_config_path_without_hooks_changes_the_default(model, tmp_path):
    path = _write(tmp_path / "mine.json", {"exclude_tools": ["A"]})
    manager = HookManager({"config_path": path}, None)
    assert manager._is_hook_tool("A")
    assert manager.config["hooks"][0]["type"] == "SummarizationHook"


def test_reload_config_reads_the_file(model, tmp_path):
    path = _write(tmp_path / "a.json", _config("a", exclude_tools=["A"]))
    manager = HookManager(_config("inline"), None)
    manager.reload_config()
    assert [hook.name for hook in manager.hooks] == ["inline"]

    manager.reload_config(path)
    assert [hook.name for hook in manager.hooks] == ["a"]
    assert manager._is_hook_tool("A")

    _write(tmp_path / "a.json", _config("changed"))
    manager.reload_config()
    assert [hook.name for hook in manager.hooks] == ["changed"]
    assert not manager._is_hook_tool("A")

    manager.toggle_hooks(False)
    manager.reload_config()
    assert not manager.enabled


def test_reload_config_starts_hooks_that_need_no_model(model, tmp_path):
    manager = HookManager({}, None)
    assert not manager.enabled
    manager.reload_config(_write(tmp_path / "a.json", _config("a")))
    assert manager.enabled and isinstance(manager.hooks[0], FileSaveHook)


@pytest.mark.parametrize(
    "content, error",
    [
        (None, FileNotFoundError),
        ("{not json", ValueError),
        ("[]", ValueError),
        ({"hooks": {}}, ValueError),
        ({"category_hooks": {"uniprot": []}}, ValueError),
    ],
)
def test_a_file_that_cannot_be_used_changes_nothing(model, tmp_path, content, error):
    path = tmp_path / "bad.json"
    if content is not None:
        _write(path, content)
    with pytest.raises(error):
        HookManager({"config_path": str(path)}, None)
    manager = HookManager(_config("good"), None)
    with pytest.raises(error):
        manager.reload_config(str(path))
    manager.reload_config()
    assert [hook.name for hook in manager.hooks] == ["good"] and manager.enabled


FINDERS = {
    "Tool_RAG": "ToolFinderEmbedding",
    "Tool_Finder": "ToolFinderEmbedding",
    "Tool_Finder_LLM": "ToolFinderLLM",
    "Tool_Finder_Keyword": "ToolFinderKeyword",
    "Tool_Finder_Jev": "ToolFinderJev",
}


@pytest.mark.parametrize("excluded", [None, [], ["Another"], "Another"])
def test_hooks_never_touch_the_answer_of_a_tool_finder(model, excluded):
    manager = HookManager({**_config("all"), "exclude_tools": excluded}, None)
    for name, tool_type in FINDERS.items():
        context = {"tool_type": tool_type}
        assert manager.apply_hooks("tools", name, {}, context) == "tools"
    saved = manager.apply_hooks("text", "My", {}, {})
    assert saved != "text"
    # one name counts as a list of one
    assert (manager.apply_hooks("text", "Another", {}, {}) == "text") == bool(excluded)


ODD = [None, 0, -1.5, True, "", "odd", [], ["odd"], [None], {}, {"odd": None}]
CONDITIONS = {
    "output_length": {"operator": ">", "threshold": 5_000},
    "tool_name": {"operator": "==", "value": "LongTool"},
    "tool_type": "LongAnswer",
    "content_type": "text",
}
SUMMARY = {
    "name": "summary",
    "type": "SummarizationHook",
    "enabled": True,
    "priority": 1,
    "conditions": CONDITIONS,
    "hook_config": {"composer_tool": "x", "chunk_size": 30_000, "focus_areas": "all"},
}
SAVE = {
    **SUMMARY,
    "name": "save",
    "type": "FileSaveHook",
    "priority": 2,
    "hook_config": {"file_prefix": "p", "auto_cleanup": True, "cleanup_age_hours": 1},
}
OTHERS = {
    "FilteringHook": {"filter_patterns": ["Z"], "replacement_text": "x"},
    "FormattingHook": {"indent_size": 2, "max_line_length": 100},
    "ValidationHook": {
        "error_action": "warn",
        "strict_mode": True,
        "required_fields": ["f"],
        "validation_schema": {"type": "string"},
    },
    "LoggingHook": {"log_level": "INFO", "log_format": "simple", "max_log_size": 9},
}
CONFIG = {
    "exclude_tools": ["Other"],
    "hook_type_defaults": {"FileSaveHook": {"default_file_prefix": "q"}},
    "hooks": [
        SUMMARY,
        *(
            {"name": kind, "type": kind, "priority": 9, "hook_config": settings}
            for kind, settings in OTHERS.items()
        ),
    ],
    "tool_specific_hooks": {"LongTool": {"enabled": True, "hooks": [SAVE]}},
    "category_hooks": {"uniprot": {"enabled": True, "hooks": [SAVE]}},
}


def _paths(value, path=()):
    if path:
        yield path
    items = value.items() if isinstance(value, dict) else ()
    if isinstance(value, list):
        items = enumerate(value)
    for key, member in items:
        yield from _paths(member, (*path, key))


@pytest.mark.parametrize(
    "path", list(_paths(CONFIG)), ids=lambda p: ".".join(map(str, p))
)
def test_an_odd_value_never_makes_a_tool_call_raise(model, monkeypatch, tmp_path, path):
    """It is refused when the hooks start, or the tool still gives its answer."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", None)
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda self, hooks: None)
    summaries = []
    monkeypatch.setattr(
        SummarizationHook,
        "process",
        lambda self, result, *args: summaries.append(result) or "short",
    )
    for odd in ODD:
        config = copy.deepcopy(CONFIG)
        parent = config
        for key in path[:-1]:
            parent = parent[key]
        parent[path[-1]] = odd
        try:
            manager = HookManager(config, None)
        except ValueError as error:
            assert str(error).startswith("Hook config: ")
            continue
        context = {"tool_type": "LongAnswer", "category": "uniprot"}
        assert manager.apply_hooks("A" * 9_000, "LongTool", {}, context) is not None
        if odd is None:  # an empty setting must not turn into "every answer"
            summaries.clear()
            assert manager.apply_hooks("ab", "LongTool", {}, context) == "ab"
            assert summaries == []


@pytest.mark.parametrize(
    "kind, setting, value",
    [
        ("SummarizationHook", "composer_tool", ["x"]),
        ("FileSaveHook", "temp_dir", 5),
        ("FileSaveHook", "file_prefix", 5),
        ("FilteringHook", "filter_patterns", None),
        ("FilteringHook", "filter_patterns", "secret"),
        ("FilteringHook", "replacement_text", 5),
        ("FormattingHook", "max_line_length", "wide"),
        ("ValidationHook", "error_action", ["fail"]),
        ("ValidationHook", "error_action", "stop"),
        ("ValidationHook", "strict_mode", "yes"),
        ("ValidationHook", "required_fields", "id"),
        ("ValidationHook", "validation_schema", "id"),
        ("LoggingHook", "log_file", 5),
        ("LoggingHook", "max_log_size", "9"),
    ],
)
def test_a_wrong_setting_is_named_unless_its_hook_is_off(model, kind, setting, value):
    hook = {"name": "mine", "type": kind, "hook_config": {setting: value}}
    config = {"hooks": [hook]}
    with pytest.raises(ValueError, match=f"^Hook config: '{setting}' of hook 'mine'"):
        HookManager(config, None)
    assert not validate_hook_config(config)
    hook["enabled"] = False
    assert validate_hook_config(config)
    HookManager(config, None)


def test_a_wrong_default_setting_is_named_when_a_hook_uses_it(model):
    config = _config(
        "save", hook_type_defaults={"FileSaveHook": {"default_temp_dir": 5}}
    )
    with pytest.raises(ValueError, match="'default_temp_dir' of hook_type_defaults"):
        HookManager(config, None)
    config["hooks"][0]["enabled"] = False
    HookManager(config, None)


def test_a_hook_that_cannot_be_built_is_named(model, tmp_path):
    (tmp_path / "file").write_text("")
    config = _config("mine")
    config["hooks"][0]["hook_config"] = {"temp_dir": str(tmp_path / "file" / "sub")}
    with pytest.raises(ValueError, match="^Hook config: hook 'mine' cannot start: "):
        HookManager(config, None)
    manager = HookManager(_config("good"), None)
    with pytest.raises(ValueError, match="cannot start"):
        manager.reload_config(_write(tmp_path / "bad.json", config))
    assert [hook.name for hook in manager.hooks] == ["good"] and manager.enabled
    assert manager.config["hooks"][0]["name"] == "good"

    config["hooks"][0]["enabled"] = False
    assert HookManager(config, None).hooks == []


@pytest.mark.parametrize(
    "fault",
    [
        {"conditions": None},
        {"conditions": {"output_length": None}},
        {"priority": "high"},
        {"type": ["FileSaveHook"]},
        {"hook_config": None},
        {"hook_config": {"temp_dir": 5}},
    ],
)
@pytest.mark.parametrize("section", ["hooks", "tool_specific_hooks", "category_hooks"])
def test_a_hook_that_is_off_never_stops_the_others(model, monkeypatch, section, fault):
    warnings = []
    monkeypatch.setattr(
        "tooluniverse.output_hook._logger.warning",
        lambda text, *args: warnings.append(text % args),
    )
    off = {**_config("off")["hooks"][0], "enabled": False, **fault}
    config = _config("on")
    if section == "hooks":
        config["hooks"].insert(0, off)
    else:
        config[section] = {"T": {"hooks": [off]}}
    manager = HookManager(config, None)
    assert [hook.name for hook in manager.hooks] == ["on"]
    assert manager.apply_hooks("text", "T", {}, {"category": "T"})["file_path"]
    assert [w for w in warnings if "'off' is switched off and left out" in w]


def test_a_hook_that_is_off_can_be_switched_on_later(model):
    config = _config("later")
    config["hooks"][0]["enabled"] = False
    config["tool_specific_hooks"] = {"Other": _config("on")}
    manager = HookManager(config, None)
    assert manager.apply_hooks("text", "T", {}, {}) == "text"
    manager.enable_hook("later")
    assert manager.apply_hooks("text", "T", {}, {})["file_path"]


@pytest.mark.parametrize("config", [None, [], {"config_path": 5}, {"hooks": None}])
def test_a_config_that_is_no_config_is_refused(model, config):
    with pytest.raises(ValueError, match="Hook config: "):
        HookManager(config, None)


def test_a_fault_names_its_place(model):
    hook = {"name": "mine", "conditions": {"output_length": None}}
    config = {"category_hooks": {"uniprot": {"hooks": [hook]}}, "exclude_tools": 5}
    with pytest.raises(ValueError) as error:
        HookManager(config, None)
    assert "'output_length' of hook 'mine' in category_hooks['uniprot']" in str(
        error.value
    )
    assert "'exclude_tools' must be a list of names" in str(error.value)
    assert not validate_hook_config(config)
    assert validate_hook_config({"exclude_tools": "MyTool"})


def test_a_config_changed_later_does_not_break_a_tool(model):
    manager = HookManager(_config("all"), None)
    manager.config["exclude_tools"] = 5
    assert manager.apply_hooks("text", "T", {}, {}) == "text"


def test_an_output_rejected_by_a_hook_is_an_error_result(answer):
    hook = {
        "name": "check",
        "type": "ValidationHook",
        "hook_config": {"required_fields": ["missing"], "error_action": "fail"},
    }
    result = answer(10, hooks_enabled=True, hook_config={"hooks": [hook]})
    assert "rejected by a hook" in result["error"]


def test_an_output_is_summarised_once(model, monkeypatch):
    """The summary for one tool may be long enough for the hook for all tools."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda self, hooks: None)
    monkeypatch.setattr(
        SummarizationHook, "process", lambda self, result, *args: result + self.name
    )
    any_length = {"output_length": {"operator": ">", "threshold": 1}}
    first = {"name": " first", "priority": 1, "conditions": any_length}
    second = {"name": " second", "priority": 2, "conditions": any_length}
    manager = HookManager({"hooks": [second, first]}, None)
    assert manager.apply_hooks("text", "T", {}, {}) == "text first"


@pytest.mark.skipif(os.name == "nt", reason="Windows has no such permissions")
@pytest.mark.parametrize("own_folder", [True, False])
def test_a_saved_output_is_for_its_owner_only(model, tmp_path, own_folder):
    config = _config("save")
    if own_folder:
        config["hooks"][0]["hook_config"] = {"temp_dir": str(tmp_path / "own")}
    result = HookManager(config, None).apply_hooks("text", "T", {}, {})
    assert stat.S_IMODE(os.stat(result["file_path"]).st_mode) == 0o600
    assert open(result["file_path"]).read() == "text"
    os.remove(result["file_path"])


def test_summary_hooks_need_their_tools(model, monkeypatch):
    """The summary tools are loaded before the first summary, not at the start."""
    monkeypatch.setenv("OPENROUTER_API_KEY", "key")
    loaded = []
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda self, hooks: None)
    monkeypatch.setattr(
        HookManager, "_load_pending_tools", lambda self: loaded.append(1)
    )
    monkeypatch.setattr(SummarizationHook, "process", lambda self, *args: "short")
    manager = HookManager({}, None)
    assert manager.apply_hooks("A" * 100, "T", {}, {}) == "A" * 100
    assert loaded == []
    assert manager.apply_hooks("A" * 9_000, "T", {}, {}) == "short"
    assert loaded == [1]
