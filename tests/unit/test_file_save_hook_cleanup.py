"""FileSaveHook removes its own old files, and only those."""

import os
import tempfile
import time

import pytest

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
    _age(old, 25)
    _age(recent, 23)
    new = _save(_hook())
    assert not os.path.exists(old)
    assert os.path.exists(recent) and os.path.exists(new)


def test_the_age_is_configurable_and_clean_up_can_be_turned_off(temp):
    old = _save(_hook())
    _age(old, 25)
    _save(_hook(cleanup_age_hours=48))
    _save(_hook(auto_cleanup=False))
    assert os.path.exists(old)
    _save(_hook(cleanup_age_hours=12))
    assert not os.path.exists(old)


@pytest.mark.parametrize("source", ["hook_type", "hook_config"])
def test_clean_up_is_on_however_the_hook_is_enabled(temp, monkeypatch, source):
    from tooluniverse.execute_function import ToolUniverse

    if source == "hook_type":
        config = ToolUniverse._create_hook_config_from_type(None, "FileSaveHook")
    else:
        config = {"hooks": [{"name": "save", "type": "FileSaveHook"}]}
    monkeypatch.setattr(HookManager, "_auto_load_hook_tools", lambda *a: None)
    old = _save(_hook())
    _age(old, 25)
    [hook] = HookManager(config, None).hooks
    _save(hook)
    assert not os.path.exists(old)


@pytest.mark.parametrize(
    "name",
    [
        "tool_output_notes.md",
        "tool_output_Some_tool_20260101_000000.json",  # not made by mkstemp
        "tool_outputabcd1234_tool_output_Some_tool_20260101_000000.json.bak",
        "tool_outputabcd1234_tool_output_Some_tool_2026_000000.json",
        "otherabcd1234_other_Some_tool_20260101_000000.json",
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
    name = "tool_outputabcd123{}_tool_output_T_20260101_000000.json"
    link, folder = temp / name.format(1), temp / name.format(2)
    link.symlink_to(target)
    folder.mkdir()
    _age(link, 1000)
    _age(folder, 1000)
    old = _save(_hook())
    _age(old, 25)
    _save(_hook())
    assert target.exists() and link.is_symlink() and folder.is_dir()
    assert not os.path.exists(old)


def test_a_folder_of_the_user_is_left_alone_unless_asked(tmp_path):
    own = tmp_path / "own"
    old = _save(_hook(temp_dir=str(own)))
    _age(old, 1000)
    notes = own / "tool_output_notes.md"
    notes.write_text("mine")
    _age(notes, 1000)

    _save(_hook(temp_dir=str(own), file_prefix="tool_output", cleanup_age_hours=1))
    # A second save within the same second reuses the name; age it again
    _age(old, 1000)
    other = _hook(temp_dir=str(own))
    other.process([1], "Other_tool", {}, {})
    assert os.path.exists(old)

    _hook(temp_dir=str(own), auto_cleanup=True).process([1], "Third", {}, {})
    assert not os.path.exists(old)
    assert notes.exists()


@pytest.mark.parametrize("own_folder", [True, False])
def test_the_file_just_written_is_never_removed(temp, tmp_path, own_folder):
    folder = {"temp_dir": str(tmp_path / "own")} if own_folder else {}
    hook = _hook(auto_cleanup=True, cleanup_age_hours=0, **folder)
    for _ in range(3):
        _save(hook)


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
    _age(old, 25)
    clock = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: clock() + HOUR + 1)
    _save(hook)
    assert not os.path.exists(old)


def test_a_useless_age_does_not_break_saving(temp):
    old = _save(_hook())
    _age(old, 25)
    _save(_hook(cleanup_age_hours="soon"))
    assert os.path.exists(old)


@pytest.mark.skipif(not hasattr(os, "geteuid"), reason="needs POSIX users")
def test_files_of_another_user_stay_even_for_root(temp, monkeypatch):
    old = _save(_hook())
    _age(old, 25)
    uid = os.geteuid()
    monkeypatch.setattr(os, "geteuid", lambda: uid + 1)
    _save(_hook())
    assert os.path.exists(old)
