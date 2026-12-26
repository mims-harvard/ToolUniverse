"""FileSaveHook removes its own old files, and only those."""

import asyncio
import os
import tempfile
import time
from datetime import datetime, timezone

import pytest

from tooluniverse.base_tool import BaseTool
from tooluniverse.execute_function import ToolUniverse
from tooluniverse.output_hook import FileSaveHook, HookManager

pytestmark = pytest.mark.unit

HOUR = 3600


@pytest.fixture
def temp(tmp_path, monkeypatch):
    folder = tmp_path / "system-temp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    return folder


def _save(hook):
    result = hook.process({"a": 1}, "Some_tool", {}, {})
    assert os.path.exists(result["file_path"]), result
    return result["file_path"]


def _age(path, hours):
    then = time.time() - hours * HOUR
    os.utime(path, (then, then), follow_symlinks=False)


def _hook(**config):
    return FileSaveHook({"name": "save", **config})


def test_old_files_leave_the_default_folder(temp):
    old, recent = _save(_hook()), _save(_hook())
    _age(old, 169)
    _age(recent, 167)
    new = _save(_hook())
    assert not os.path.exists(old)
    assert os.path.exists(recent) and os.path.exists(new)


def test_each_file_is_kept_as_long_as_its_own_hook_says(temp):
    month = _save(_hook(cleanup_age_hours=720))
    forever = _save(_hook(auto_cleanup=False))
    half_day = _save(_hook(cleanup_age_hours=12.5))
    for path in (month, forever, half_day):
        _age(path, 200)
    _save(_hook())
    assert os.path.exists(month) and os.path.exists(forever)
    assert not os.path.exists(half_day)


def test_the_answer_says_until_when_the_file_is_kept(temp):
    answer = _hook().process({"a": 1}, "T", {}, {})
    left = datetime.fromisoformat(answer["file_kept_until"]) - datetime.now(
        timezone.utc
    )
    assert 167 < left.total_seconds() / HOUR <= 168
    kept = _hook(auto_cleanup=False).process({"a": 1}, "T", {}, {})
    assert "file_kept_until" not in kept


@pytest.mark.parametrize("age", [0, -1, None, float("nan"), float("inf"), 1e9, "soon"])
def test_without_a_usable_age_files_are_kept(temp, age):
    old = _save(_hook(cleanup_age_hours=age))
    _age(old, 100_000)
    _save(_hook(cleanup_age_hours=age))
    _save(_hook())
    assert os.path.exists(old)


@pytest.mark.parametrize("how", ["single", "batch", "async"])
def test_a_cached_answer_whose_file_is_gone_is_asked_again(temp, how):
    calls = []

    class Counts(BaseTool):
        def run(self, arguments=None, **kwargs):
            calls.append(arguments)
            return {"n": len(calls), "text": "long enough to be saved " * 1000}

    tu = ToolUniverse(
        tool_files={},
        keep_default_tools=False,
        hooks_enabled=True,
        hook_type="FileSaveHook",
    )
    config = {
        "name": "counts",
        "type": "Counts",
        "description": "d",
        "parameter": {"type": "object", "properties": {"q": {"type": "string"}}},
    }
    tu.register_custom_tool(Counts, tool_name="Counts", tool_config=config)
    call = {"name": "counts", "arguments": {"q": str(temp)}}

    def ask():
        if how == "async":
            return asyncio.run(tu.run_one_function_async(call, use_cache=True))[
                "file_path"
            ]
        if how == "batch":
            return tu.run([call, call], use_cache=True)[0]["file_path"]
        return tu.run_one_function(call, use_cache=True)["file_path"]

    first = ask()
    assert ask() == first and len(calls) == 1
    os.remove(first)
    again = ask()
    assert os.path.exists(again) and len(calls) == 2
    assert ask() == again and len(calls) == 2
    tu.close()


@pytest.mark.parametrize("source", ["hook_type", "hook_config"])
def test_clean_up_is_on_however_the_hook_is_enabled(temp, monkeypatch, source):
    if source == "hook_type":
        config = ToolUniverse._create_hook_config_from_type(None, "FileSaveHook")
    else:
        config = {"hooks": [{"name": "save", "type": "FileSaveHook"}]}
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda *a: None)
    old = _save(_hook())
    _age(old, 169)
    [hook] = HookManager(config, None).hooks
    _save(hook)
    assert not os.path.exists(old)


@pytest.mark.parametrize(
    "name",
    [
        "tool_output_notes.md",
        "tool_output_Some_tool_20260101_000000.json",
        "tool_outputabcd1234_tool_output_Some_tool_20260101_000000.json",
        "tool_output_Some_tool_20260101_000000_kept_1h.json.bak",
        "otherabcd1234_other_Some_tool_20260101_000000_kept_1h.json",
    ],
)
def test_foreign_files_stay_in_the_default_folder(temp, name):
    path = temp / name
    path.write_text("mine")
    _age(path, 1000)
    _save(_hook())
    assert path.exists()


def test_links_and_folders_with_a_matching_name_stay(temp, tmp_path):
    target = tmp_path / "precious.json"
    target.write_text("mine")
    _age(target, 1000)
    name = "tool_outputabcd123{}_tool_output_T_20260101_000000_kept_1h.json"
    link, folder = temp / name.format(1), temp / name.format(2)
    link.symlink_to(target)
    folder.mkdir()
    _age(link, 1000)
    _age(folder, 1000)
    old = _save(_hook())
    _age(old, 169)
    _save(_hook())
    assert target.exists() and link.is_symlink() and folder.is_dir()
    assert not os.path.exists(old)


def test_a_folder_of_the_user_is_left_alone_unless_asked(tmp_path):
    own = str(tmp_path / "own")
    kept = _save(_hook(temp_dir=own))
    notes = tmp_path / "own" / "tool_output_my notes from_20260101_120000.txt"
    notes.write_text("mine")
    archive = _save(
        _hook(
            temp_dir=own,
            file_prefix="tool_output_archive",
            auto_cleanup=True,
            cleanup_age_hours=5000,
        )
    )
    old = _save(_hook(temp_dir=own, auto_cleanup=True))
    for path in (kept, notes, archive, old):
        _age(path, 1000)

    _hook(temp_dir=own).process([1], "Other_tool", {}, {})
    assert os.path.exists(old)

    _hook(temp_dir=own, auto_cleanup=True).process([1], "Third", {}, {})
    assert not os.path.exists(old)
    assert all(map(os.path.exists, (kept, notes, archive)))


def test_the_folder_is_not_listed_on_every_call(temp, monkeypatch):
    listed = []
    scandir = os.scandir
    monkeypatch.setattr(
        os, "scandir", lambda path: listed.append(path) or scandir(path)
    )
    hook = _hook()
    for _ in range(50):
        _save(hook)
    assert listed == [str(temp)]

    old = _save(hook)
    _age(old, 169)
    clock = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: clock() + HOUR + 1)
    _save(hook)
    assert not os.path.exists(old)


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="needs POSIX users")
def test_files_of_another_user_stay_even_for_root(temp, monkeypatch):
    old = _save(_hook())
    _age(old, 169)
    uid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: uid + 1)
    _save(_hook())
    assert os.path.exists(old)
