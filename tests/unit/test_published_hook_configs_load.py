"""Every hook config we publish loads, and does what it says."""

import ast
import json
import re
import textwrap
from dataclasses import fields
from pathlib import Path

import pytest
import yaml

from tooluniverse.default_config import default_tool_files, get_default_hook_config
from tooluniverse.execute_function import ToolUniverse
from tooluniverse.output_hook import (
    _CONFIG_KEYS,
    HookManager,
    HookRule,
    SummarizationHookConfig,
)
from tooluniverse.profile.validator import validate_with_schema
from tooluniverse.utils import validate_hook_config

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "tooluniverse"
TEMPLATES = sorted((SRC / "template").glob("*.json"))
SECTIONS = {"hooks", "tool_specific_hooks", "category_hooks", "exclude_tools"}
SETTINGS = {
    "SummarizationHook": {f.name for f in fields(SummarizationHookConfig)},
    "FileSaveHook": {
        "temp_dir",
        "file_prefix",
        "include_metadata",
        "auto_cleanup",
        "cleanup_age_hours",
    },
}
DOCS = [
    *sorted((REPO / "docs" / "guide").rglob("*.rst")),
    *sorted((REPO / "examples").rglob("*.md")),
    *sorted((REPO / "examples").glob("*hook*.py")),
    *sorted((REPO / "skills").rglob("*.md")),
]


def _blocks(path):
    """(language, code) of every code block; a Python file is one block."""
    text = path.read_text(encoding="utf-8")
    if path.suffix == ".py":
        yield "python", text
    elif path.suffix == ".rst":
        for match in re.finditer(
            r"^( *)\.\. code-block:: *(\w+) *\n((?:\1 +.*\n|[ \t]*\n)+)", text, re.M
        ):
            yield match[2], textwrap.dedent(match[3])
    else:
        for match in re.finditer(r"^( *)```(\w+)\n(.*?)^\1```", text, re.M | re.S):
            yield match[2], textwrap.dedent(match[3])


def _value(node):
    """The value of a literal; a call or a variable in it becomes its source text."""
    if isinstance(node, ast.Dict):
        return {_value(k): _value(v) for k, v in zip(node.keys, node.values)}
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_value(item) for item in node.elts]
    return node.value if isinstance(node, ast.Constant) else ast.unparse(node)


def _published():
    """(where, config or its JSON) of every documented hook config, or part of one."""
    for path in DOCS:
        where = str(path.relative_to(REPO))
        for number, (language, code) in enumerate(_blocks(path)):
            if language == "json" and "/hooks/" in where:
                yield f"{where} #{number}", code
            elif language == "python" and "hook_config" in code:
                for node in ast.walk(ast.parse(code)):
                    if isinstance(node, ast.Assign) and isinstance(
                        node.value, ast.Dict
                    ):
                        value = _value(node.value)
                        if SECTIONS & value.keys():
                            yield f"{where} line {node.lineno}", value


def _hooks(config):
    yield from config.get("hooks", [])
    for section in ("tool_specific_hooks", "category_hooks"):
        for group in config.get(section, {}).values():
            yield from group["hooks"]


@pytest.fixture(scope="module")
def tools():
    """Name -> type of every tool that ships."""
    found = {}
    for path in SRC.glob("data/**/*.json"):
        content = json.loads(path.read_text(encoding="utf-8"))
        for tool in content if isinstance(content, list) else []:
            if isinstance(tool, dict) and "name" in tool:
                found[tool["name"]] = tool.get("type")
    return found


@pytest.fixture
def load(monkeypatch, tmp_path):
    """Load a config without a model, and without writing to its own folders."""
    monkeypatch.setattr(HookManager, "_validate_llm_api_keys", lambda self: True)
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda self, hooks: None)

    def _load(config):
        text = json.dumps(config)
        for folder in ('"/tmp/', '"~/'):
            text = text.replace(folder, f'"{tmp_path.as_posix()}/')
        return HookManager(json.loads(text), None)

    return _load


def _check(config, load, tools):
    assert not set(config) - set(_CONFIG_KEYS)
    assert validate_hook_config(config)
    manager = load(config)
    hooks = list(_hooks(config))
    assert not hooks or len(manager.hooks) == len(hooks)
    for hook in hooks:
        assert HookRule(hook.get("conditions", {}))._unchecked() == []
        assert set(hook.get("hook_config", {})) <= SETTINGS[hook["type"]]
    assert set(config.get("tool_specific_hooks", {})) <= set(tools)
    assert set(config.get("category_hooks", {})) <= set(default_tool_files)
    return manager


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_every_template_loads(path, load, tools):
    config = json.loads(path.read_text(encoding="utf-8"))
    _check(config, load, tools)
    known = set(tools) | set(tools.values())
    assert set(config.get("exclude_tools", [])) <= known


PUBLISHED = list(_published())


def test_the_examples_are_found():
    files = {where.split(" ")[0] for where, _ in PUBLISHED}
    assert len(PUBLISHED) > 25
    for name in (
        "docs/guide/hooks/file_save_hook.rst",
        "docs/guide/hooks/hook_configuration.rst",
        "docs/guide/hooks/server_stdio_hooks.rst",
        "docs/guide/hooks/summarization_hook.rst",
        "examples/hooks_example.py",
        "skills/tooluniverse-sdk/REFERENCE.md",
    ):
        assert name in files


@pytest.mark.parametrize(
    "config", [c for _, c in PUBLISHED], ids=[w for w, _ in PUBLISHED]
)
def test_every_documented_config_loads(config, load, tools):
    if isinstance(config, str):
        config = json.loads(config)
    if "conditions" in config or "hook_config" in config:  # part of one hook
        config = {"hooks": [{"type": "FileSaveHook", **config}]}
    _check(config, load, tools)


def test_every_documented_profile_configures_its_hooks(monkeypatch):
    monkeypatch.setattr(HookManager, "_validate_llm_api_keys", lambda self: True)
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda self, hooks: None)
    seen = 0
    for path in DOCS:
        for language, code in _blocks(path):
            if language != "yaml" or not re.search("^hooks:", code, re.M):
                continue
            ok, errors, profile = validate_with_schema(code)
            assert ok, (path, errors)
            for hook in profile["hooks"]:
                assert set(hook.get("config", {})) <= SETTINGS[hook["type"]], path
                seen += 1
    assert seen >= 3


def test_a_profile_passes_its_settings_on(monkeypatch, tmp_path):
    profile = yaml.safe_load(
        """
        name: p
        hooks:
          - type: FileSaveHook
            config: {file_prefix: analysis}
        """
    )
    profile["hooks"][0]["config"]["temp_dir"] = str(tmp_path / "out")
    tu = ToolUniverse(
        tool_files={},
        keep_default_tools=False,
        hooks_enabled=True,
        hook_config={"hooks": []},
    )
    try:
        tu._apply_hooks_config(profile["hooks"])
        [hook] = tu.hook_manager.hooks
        assert (hook.temp_dir, hook.file_prefix) == (str(tmp_path / "out"), "analysis")
        assert "hook_config" not in profile["hooks"][0]
    finally:
        tu.close()


@pytest.mark.parametrize(
    "tool, category, size, prefix",
    [
        ("UniProt_get_entry_by_accession", "uniprot", 600, "uniprot_entry"),
        ("UniProt_get_entry_by_accession", "uniprot", 9000, "uniprot_entry"),
        ("ChEMBL_get_molecule", "ChEMBL", 9000, "chembl_compound"),
        ("PubChem_get_CID_by_compound_name", "pubchem", 9000, "db_query"),
        ("PubChem_get_CID_by_compound_name", "pubchem", 2000, "tool_output"),
        (
            "ReactomeAnalysis_species_comparison",
            "reactome_analysis",
            9000,
            "analysis_result",
        ),
        ("Any_other_tool", "other", 2000, "tool_output"),
        ("Any_other_tool", "other", 900, None),
    ],
)
def test_the_file_save_template_saves_the_answer_once(
    load, tmp_path, tool, category, size, prefix
):
    config = json.loads((SRC / "template/file_save_hook_config.json").read_text())
    output = {"value": "A" * size}
    # long arguments make the notice about the file long, too
    context = {"category": category, "arguments": {"q": "x" * 6000}}
    answer = load(config).apply_hooks(output, tool, context["arguments"], context)
    files = [path for path in tmp_path.rglob("*") if path.is_file()]
    if prefix is None:
        assert answer == output and not files
        return
    assert [str(files[0])] == [answer["file_path"]] and len(files) == 1
    assert files[0].name.startswith(prefix)
    assert json.loads(files[0].read_text()) == output


def test_two_answers_within_a_second_keep_their_own_files(load):
    config = json.loads((SRC / "template/file_save_hook_config.json").read_text())
    manager = load(config)
    outputs = [{"value": letter * 5000} for letter in "ABCDE"]
    answers = [manager.apply_hooks(o, "Any_other_tool", {}, {}) for o in outputs]
    saved = [json.loads(Path(a["file_path"]).read_text()) for a in answers]
    assert saved == outputs


@pytest.mark.parametrize(
    "tool, category, focus",
    [
        ("UniProt_get_entry_by_accession", "uniprot", "protein_function_and_structure"),
        ("Any_other_tool", "other", "key_findings_and_results"),
    ],
)
def test_the_default_config_asks_for_the_summary_of_that_tool(
    load, monkeypatch, tool, category, focus
):
    asked = []

    def summarise(hook, result, *args):
        asked.append(hook.focus_areas)
        return "s" * 2000

    monkeypatch.setattr("tooluniverse.output_hook.SummarizationHook.process", summarise)
    manager = load(get_default_hook_config())
    manager.apply_hooks("A" * 9000, tool, {}, {"category": category})
    assert asked == [focus]


@pytest.mark.parametrize("name", ["tool_specific_hooks", "category_hooks"])
@pytest.mark.parametrize("group", [[{"type": "FileSaveHook"}], {"hooks": {}}, "x"])
def test_a_wrong_shape_is_named(load, name, group):
    with pytest.raises(ValueError, match=rf"{name}\['T'\].*\"hooks\": \[\.\.\.\]"):
        load({name: {"T": group}})
    with pytest.raises(ValueError, match="'hooks' must be a list"):
        load({"hooks": {"type": "FileSaveHook"}})


def _length(operator, threshold):
    return {"output_length": {"operator": operator, "threshold": threshold}}


@pytest.mark.parametrize(
    "conditions, met",
    [
        ({}, True),
        (_length("==", 10), True),
        (_length("==", 11), False),
        (_length("!=", 10), False),
        (_length("!=", 11), True),
        (_length(">=", 10), True),
        (_length("<", 10), False),
        ({"tool_name": "T"}, True),
        ({"tool_name": "U"}, False),
        ({"tool_name": {"operator": "==", "value": "T"}}, True),
        ({"tool_name": {"operator": "==", "value": "U"}}, False),
        ({"tool_name": {"operator": "!=", "value": "T"}}, False),
        ({"tool_name": {"operator": "!=", "value": "U"}}, True),
        ({"tool_type": {"operator": "!=", "value": "C"}}, False),
        ({"tool_type": "C"}, True),
        ({**_length(">", 5), "tool_name": {"operator": "!=", "value": "T"}}, False),
        ({**_length(">", 5), "tool_name": "T", "tool_type": "C"}, True),
        ({**_length(">", 50), "tool_name": "T"}, False),
        ({"content_type": "text"}, True),
        ({"content_type": "json"}, False),
        ({**_length(">", 5), "content_type": "json"}, False),
    ],
)
def test_conditions(conditions, met):
    rule = HookRule(conditions)
    assert rule.evaluate("x" * 10, "T", {}, {"tool_type": "C"}) is met
    assert rule._unchecked() == []


@pytest.mark.parametrize("value", [{"a": 1}, [1], ' {"a": 1}', "[1]"])
def test_json_output(value):
    assert HookRule({"content_type": "json"}).evaluate(value, "T", {}, {})


@pytest.mark.parametrize(
    "conditions, named",
    [
        (_length("=>", 5), "output_length operator '=>'"),
        ({"tool_name": {"operator": ">", "value": "T"}}, "tool_name operator '>'"),
        ({"content_type": "csv"}, "content_type 'csv'"),
        ({"weekday": "Monday"}, "unknown condition 'weekday'"),
    ],
)
def test_a_condition_that_cannot_be_checked_is_left_out_and_named(
    monkeypatch, conditions, named
):
    warnings = []
    monkeypatch.setattr(
        "tooluniverse.output_hook._logger.warning",
        lambda text, *args: warnings.append(text % args),
    )
    assert HookRule(conditions).evaluate("text", "T", {}, {})
    assert len(warnings) == 1 and named in warnings[0]


def test_exclude_tools_alone_keeps_the_default_hooks(load):
    manager = load({"exclude_tools": ["MyTool", "MyType"]})
    assert manager._is_hook_tool("MyTool")
    assert manager._is_hook_tool("Another", "MyType")
    assert not manager._is_hook_tool("Another", "AnotherType")
    assert len(manager.hooks) == len(list(_hooks(get_default_hook_config())))


def test_the_default_config_leaves_the_tool_finders_alone(load, tools):
    manager = load(get_default_hook_config())
    for name in ("Tool_RAG", "Tool_Finder", "Tool_Finder_LLM"):
        assert manager._is_hook_tool(name, tools[name])
        context = {"tool_type": tools[name]}
        assert manager.apply_hooks("A" * 9000, name, {}, context) == "A" * 9000


def test_a_setting_without_effect_is_named(load, monkeypatch):
    warnings = []
    monkeypatch.setattr(
        "tooluniverse.output_hook._logger.warning",
        lambda text, *args: warnings.append(text % args),
    )
    load({"hooks": [], "_note": "mine", "global_settings": {"default_timeout": 30}})
    assert [w for w in warnings if "no effect: ['global_settings']" in w]
    warnings.clear()
    load(get_default_hook_config())
    assert not warnings
