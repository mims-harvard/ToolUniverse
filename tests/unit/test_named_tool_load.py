"""Asking for one tool by name reads only the files that can hold it.

``tu.tools.NAME`` used to parse every tool file and keep every record, once per
name. These tests pin both halves: few files are read, and nothing a caller can
see afterwards differs from a load that read them all.
"""

import json

import pytest

import tooluniverse.execute_function as execute_function
from tooluniverse import ToolUniverse

pytestmark = pytest.mark.unit

NAME = "UniProt_get_entry_by_accession"
OTHER = "ChEMBL_get_molecule"


@pytest.fixture
def files_read(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TOOLUNIVERSE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv(
        "TOOLUNIVERSE_CONNECTIONS_FILE", str(tmp_path / "connections.json")
    )
    read = []
    original = execute_function.read_json_list

    def counting(path):
        read.append(path)
        return original(path)

    monkeypatch.setattr(execute_function, "read_json_list", counting)
    return read


def _engine(tool_files=None):
    tu = ToolUniverse(
        tool_files=tool_files,
        keep_default_tools=tool_files is None,
        load_workspace=False,
    )
    tu.clear_tools()
    return tu


def test_a_named_tool_reads_few_files(files_read):
    tu = _engine()
    for name in (NAME, OTHER):
        del files_read[:]
        getattr(tu.tools, name)
        assert 1 <= len(files_read) < 20
    assert list(tu.all_tool_dict) == [NAME, OTHER]


def test_the_result_equals_a_load_that_read_every_file(files_read):
    named, full = _engine(), _engine()
    getattr(named.tools, NAME)
    full.load_tools(include_tools=[NAME])
    assert len(files_read) > len(full.tool_files)

    assert named.all_tools == full.all_tools
    assert named._excluded_opt_in_tools == full._excluded_opt_in_tools
    # The first look at the categories reads the rest, in the same order.
    assert list(named.tool_category_dicts) == list(full.tool_category_dicts)
    assert named.tool_category_dicts == full.tool_category_dicts
    del files_read[:]
    assert named.tool_category_dicts and not files_read


def test_a_disabled_tool_still_says_how_to_enable_it(files_read, monkeypatch):
    monkeypatch.delenv("TOOLUNIVERSE_ENABLE_CODE_EXECUTOR", raising=False)
    tu = _engine()
    getattr(tu.tools, NAME)
    result = tu.run_one_function({"name": "python_code_executor", "arguments": {}})
    assert "TOOLUNIVERSE_ENABLE_CODE_EXECUTOR=1" in result["error"]


def _write(path, *names):
    tools = [{"name": n, "type": "T", "description": n, "parameter": {}} for n in names]
    path.write_text(json.dumps(tools), encoding="utf-8")
    return str(path)


def test_a_name_no_file_spells_out_is_still_found(files_read, tmp_path):
    escaped = tmp_path / "b.json"
    files = {"a": _write(tmp_path / "a.json", "Plain"), "b": str(escaped)}
    _write(escaped, "Escaped")
    escaped.write_text(escaped.read_text().replace("Escaped", "\\u0045scaped"))
    tu = _engine(files)
    assert tu.tools.Escaped
    assert files_read == [files["a"], files["b"]]


def test_a_later_load_sees_the_whole_catalogue(files_read, tmp_path):
    files = {c: _write(tmp_path / f"{c}.json", f"{c}1", f"{c}2") for c in "abc"}
    tu = _engine(files)
    assert tu.tools.b1
    assert files_read == [files["b"]]
    tu.load_tools()
    assert list(tu.all_tool_dict) == ["a1", "a2", "b1", "b2", "c1", "c2"]
    assert tu.tools.a1
    assert {c: len(tools) for c, tools in tu.tool_category_dicts.items()} == {
        "a": 2,
        "b": 2,
        "c": 2,
    }


def test_an_ordinary_named_load_reads_every_file(files_read, tmp_path):
    files = {c: _write(tmp_path / f"{c}.json", f"{c}1") for c in "abc"}
    _engine(files).load_tools(include_tools=["b1"])
    assert files_read == list(files.values())


def test_categories_a_custom_tool_joined_are_read(files_read, tmp_path):
    files = {c: _write(tmp_path / f"{c}.json", f"{c}1") for c in "ab"}
    tu = _engine(files)
    tu.tool_category_dicts["a"] = ["custom"]
    assert tu.tools.b1
    assert [t["name"] for t in tu.tool_category_dicts["a"]] == ["a1"]
