"""Nothing is read from a name that another user could take in the temp folder."""

import json
import os
import pickle
import re
import shutil
import sqlite3
import stat
import subprocess
import tempfile
import time
from contextlib import closing, suppress
from datetime import datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import (
    cellmarker_tool,
    execute_function,
    file_download_tool,
    output_hook,
    remote_runtime,
    unified_model_datasets,
    utils,
)
from tooluniverse.cache import sqlite_backend
from tooluniverse.cache.result_cache_manager import ResultCacheManager
from tooluniverse.output_hook import FileSaveHook
from tooluniverse.remote_resident import protocol, supervisor

pytestmark = pytest.mark.unit

SRC = Path(protocol.__file__).resolve().parents[1]
REPO = SRC.parents[1]
needs_owners = pytest.mark.skipif(
    not hasattr(os, "getuid") or os.getuid() == 0, reason="needs file owners, not root"
)


@pytest.fixture
def shared(monkeypatch, tmp_path):
    """A temp folder that others can write to, and no session folder."""
    folder = tmp_path / "tmp"
    folder.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(folder))
    monkeypatch.setenv("TMPDIR", str(folder))
    monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
    return folder


@needs_owners
def test_the_socket_folder_is_closed_to_others(shared):
    mine = shared / f"tooluniverse-remote-uid{os.getuid()}"
    inner = mine / "tooluniverse-remote"
    inner.mkdir(parents=True)
    os.chmod(mine, 0o777)  # as an earlier version left it under a loose umask
    os.chmod(inner, 0o777)
    assert protocol.socket_path("demo") == str(inner / "demo.sock")
    assert [stat.S_IMODE(p.stat().st_mode) for p in (mine, inner)] == [0o700] * 2


@needs_owners
def test_a_socket_folder_of_somebody_else_is_refused(shared, monkeypatch):
    uid = os.getuid() + 1  # so that the folder below is another user's
    monkeypatch.setattr(os, "getuid", lambda: uid)
    (shared / f"tooluniverse-remote-uid{uid}").mkdir()
    with pytest.raises(RuntimeError, match="another user"):
        protocol.socket_path("demo")


@needs_owners
@pytest.mark.parametrize("inner", [False, True])
def test_a_link_in_place_of_the_socket_folder_is_refused(shared, tmp_path, inner):
    folder = shared / f"tooluniverse-remote-uid{os.getuid()}"
    if inner:
        folder.mkdir()
        folder /= "tooluniverse-remote"
    folder.symlink_to(tmp_path)
    with pytest.raises(RuntimeError, match="another user"):
        protocol.socket_path("demo")


@needs_owners
@pytest.mark.parametrize("variable", ["TMPDIR", "XDG_RUNTIME_DIR"])
def test_the_error_names_the_variable_that_helps(shared, monkeypatch, variable):
    """A provider process gets TMPDIR from the caller but not XDG_RUNTIME_DIR."""
    monkeypatch.setenv(variable, str(shared))
    folder = shared / f"tooluniverse-remote-uid{os.getuid()}"
    if variable == "XDG_RUNTIME_DIR":
        folder = shared / "tooluniverse-remote"
    folder.write_text("in the way")
    with pytest.raises(RuntimeError, match=f"set {variable} to"):
        protocol.socket_path("demo")
    assert "TMPDIR" in remote_runtime.PROVIDER_ENV_BASE


@needs_owners
def test_an_empty_tmpdir_counts_as_unset(shared, monkeypatch):
    made = []
    monkeypatch.setattr(protocol, "_own_directory", lambda path, _: made.append(path))
    monkeypatch.setenv("TMPDIR", "")
    assert protocol.socket_path("demo").startswith("/tmp/tooluniverse-remote-uid")
    assert len(made) == 2


@needs_owners
def test_a_lost_socket_folder_neither_breaks_ping_nor_keeps_the_model(shared):
    worker = supervisor.ResidentWorker("demo", lambda _: ([], {}))
    Path(worker.socket_path).touch()
    worker._proc = process = subprocess.Popen(["sleep", "600"])
    try:
        folder = shared / f"tooluniverse-remote-uid{os.getuid()}"
        folder.rename(shared / "gone")
        folder.symlink_to(shared)  # and somebody else has the name now
        assert worker.ping() is None
        worker.stop(grace_s=0.1)
        assert process.poll() is not None
    finally:
        process.kill()
        process.wait()


def _download(body, **arguments):
    answer = MagicMock(status_code=200, headers={}, text="")
    answer.iter_content.return_value = [body]
    tool = file_download_tool.FileDownloadTool({"name": "t"})
    with patch.object(file_download_tool.public_url, "get", return_value=answer):
        return tool.run({"url": "https://example.org/a/data.csv", **arguments})


def test_a_download_gets_a_folder_of_its_own(shared, tmp_path):
    precious = tmp_path / "precious"
    precious.write_text("keep")
    (shared / "data.csv").symlink_to(precious)
    first, second = _download(b"one"), _download(b"two")
    assert precious.read_text() == "keep"
    assert Path(first["file_path"]).read_bytes() == b"one"
    assert Path(second["file_path"]).read_bytes() == b"two"
    assert Path(first["file_path"]).name == "data.csv"
    if hasattr(os, "getuid"):
        folder = Path(first["file_path"]).parent
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700


def test_a_download_to_a_given_path_goes_there(shared, tmp_path):
    out = _download(b"one", output_path=str(tmp_path / "x.csv"))
    assert out["file_path"] == str(tmp_path / "x.csv")
    assert list(shared.iterdir()) == []


def test_old_download_folders_are_removed(shared, tmp_path, monkeypatch):
    monkeypatch.setattr(file_download_tool, "_next_cleanup", 0.0)
    old = time.time() - file_download_tool._KEPT_SECONDS - 60
    folders = {}
    for name in ("unused", "file changed", "somebody else's name"):
        folder = shared / f"tooluniverse-download-{len(folders)}"
        if name == "somebody else's name":
            folder = shared / "download-of-mine"
        folder.mkdir()
        (folder / "data.csv").write_text("x")
        if name != "file changed":
            os.utime(folder / "data.csv", (old, old))
        os.utime(folder, (old, old))
        folders[name] = folder
    target = tmp_path / "target"
    target.mkdir()
    (shared / "tooluniverse-download-link").symlink_to(target)
    os.utime(target, (old, old))
    out = _download(b"one")
    assert [name for name, f in folders.items() if not f.exists()] == ["unused"]
    assert target.is_dir()
    kept = datetime.fromisoformat(out["file_kept_until"]).timestamp() - time.time()
    assert abs(kept - file_download_tool._KEPT_SECONDS) < 120
    assert "file_kept_until" not in _download(b"x", output_path=str(tmp_path / "x"))


def test_an_answer_that_names_a_downloaded_file_is_not_cached():
    """The file can be gone when the answer comes from the cache."""
    configs = json.loads((SRC / "data" / "file_download_tools.json").read_text())
    for config in configs:
        tool = getattr(file_download_tool, config["type"])(config)
        assert tool.supports_caching() is (config["name"] == "download_text_content")


@pytest.mark.parametrize("tool", ["FileDownloadTool", "BinaryDownloadTool"])
@pytest.mark.parametrize("given", [True, False])
def test_a_broken_download_leaves_nothing_behind(shared, tmp_path, tool, given):
    if tool == "BinaryDownloadTool" and not given:
        pytest.skip("needs an output_path")

    def body(chunk_size):
        yield b"half"
        raise file_download_tool.requests.exceptions.ConnectionError("broke off")

    answer = MagicMock(status_code=200, headers={}, iter_content=body)
    path = tmp_path / "x.csv"
    arguments = {"url": "https://example.org/x.csv"}
    if given:
        arguments["output_path"] = str(path)
    with patch.object(file_download_tool.public_url, "get", return_value=answer):
        out = getattr(file_download_tool, tool)({"name": "t"}).run(arguments)
    assert out["status"] == "error" and "broke off" in out["error"]
    assert not path.exists()
    assert list(shared.iterdir()) == []


def _hook(folder, **config):
    return FileSaveHook(
        {"name": "h", "hook_config": {}, "temp_dir": str(folder), **config}
    )


def _save(hook, result="text"):
    out = hook.process(result, "a_tool", {}, {})
    assert "error" not in out, out
    return Path(out["file_path"])


def test_outputs_of_one_second_are_separate_files(tmp_path):
    folder = tmp_path / "new"
    hook = _hook(folder, file_prefix="mine")
    first, second = _save(hook, "one"), _save(hook, "two")
    assert (first.read_text(), second.read_text()) == ("one", "two")
    assert first.parent == folder
    assert re.fullmatch(r"mine_a_tool_\w{8}_[0-9]{8}_[0-9]{6}\.txt", first.name)
    if hasattr(os, "getuid"):
        assert stat.S_IMODE(folder.stat().st_mode) == 0o700
        assert stat.S_IMODE(first.stat().st_mode) == 0o600


def test_an_output_does_not_follow_a_prepared_link(tmp_path, monkeypatch):
    """Also if somebody has guessed the random part of the name."""
    precious = tmp_path / "precious"
    precious.write_text("keep")
    folder = tmp_path / "out"
    hook = _hook(folder)
    hook.datetime = MagicMock(
        now=lambda: MagicMock(strftime=lambda _: "20260101_000000")
    )
    monkeypatch.setattr(output_hook.uuid, "uuid4", lambda: MagicMock(hex="0" * 32))
    link = folder / "tool_output_a_tool_00000000_20260101_000000.txt"
    link.symlink_to(precious)
    out = hook.process("text", "a_tool", {}, {})
    assert out["status"] == "error" and link.name in out["error"]
    assert precious.read_text() == "keep"


@needs_owners
@pytest.mark.parametrize("why", ["another user", "cannot be written", "missing home"])
def test_an_unusable_output_folder_is_replaced_and_named(
    shared, tmp_path, monkeypatch, why
):
    folder = tmp_path / "home"
    folder.mkdir()
    if why == "another user":
        tmp_path.chmod(0o1777)
        monkeypatch.setattr(os, "geteuid", lambda uid=os.geteuid(): uid + 1)
    elif why == "cannot be written":
        folder.chmod(0o500)
    else:
        folder = folder / "file" / "outputs"
        folder.parent.write_text("no folder can be made here")
        with pytest.raises(OSError):  # a fault of the config
            _hook(folder)
        monkeypatch.setenv("HOME", str(folder.parent))
    given = "~/outputs" if why == "missing home" else folder
    with patch("tooluniverse.output_hook._logger") as log:
        hook = _hook(given)
    path = _save(hook)
    assert path.parent.parent == shared
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    said = log.warning.call_args.args
    assert str(folder) in said and str(path.parent) in said


@needs_owners
@pytest.mark.parametrize("inside", [False, True])
@pytest.mark.parametrize("anybody", [False, True])
def test_a_folder_of_a_colleague_is_used_unless_anybody_could_have_made_it(
    cache_file, shared, tmp_path, monkeypatch, inside, anybody
):
    """A group's project folder is usually its leader's."""
    leaders = tmp_path / "project"
    leaders.mkdir()
    folder = leaders / "mine" if inside else leaders
    tmp_path.chmod(0o1777 if anybody else 0o755)
    monkeypatch.setattr(
        utils, "owned_by_another_user", lambda path: path == str(leaders)
    )
    monkeypatch.setattr(
        sqlite_backend, "owned_by_another_user", utils.owned_by_another_user
    )
    assert (_save(_hook(folder)).parent == folder) is not anybody
    # Reading a cache entry can run code: not directly in somebody else's folder
    cache = _read(folder / "cache.sqlite")
    assert (cache is not None) is (inside and not anybody)


class _Runs:
    """What a prepared cache entry can do when it is read."""

    def __init__(self, path):
        self.path = path

    def __reduce__(self):
        return (Path.touch, (Path(self.path),))


@pytest.fixture
def cache_file(tmp_path):
    folder = tmp_path / "cache"
    folder.mkdir()
    path = folder / "cache.sqlite"
    with closing(sqlite_backend.PersistentCache(str(path))) as cache:
        payload = pickle.dumps(_Runs(tmp_path / "ran"))
        cache.set("n::v::k", payload, namespace="n", version="v", ttl=None)
    return path


def _read(path, **arguments):
    manager = ResultCacheManager(persistent_path=str(path), **arguments)
    try:
        manager.get(namespace="n", version="v", cache_key="k")
        return manager.persistent
    finally:
        manager.close()


def test_a_cache_of_this_user_is_used(cache_file, tmp_path):
    assert _read(cache_file) is not None
    assert (tmp_path / "ran").exists()


@needs_owners
@pytest.mark.parametrize("asked_for", [True, False])
@pytest.mark.parametrize("uid", [0, 1])
def test_a_cache_of_another_user_is_refused_aloud(
    cache_file, tmp_path, monkeypatch, asked_for, uid
):
    """Also for root, and also at the default path."""
    monkeypatch.setattr(utils, "_CONTAINER_SIGNS", ())
    monkeypatch.setattr(os, "geteuid", lambda: uid)
    with patch("tooluniverse.cache.result_cache_manager.logger") as log:
        assert _read(cache_file, warn_on_persistence_error=asked_for) is None
    assert not (tmp_path / "ran").exists()
    said = str(log.warning.call_args.args[1])
    assert "belongs to user" in said and "TOOLUNIVERSE_CACHE_PATH" in said


@needs_owners
@pytest.mark.parametrize("container", [True, False])
@pytest.mark.parametrize("account", [True, False])
def test_root_uses_a_folder_mounted_into_its_container(
    cache_file, shared, tmp_path, monkeypatch, container, account
):
    """Its owner is the user outside, who has no account inside."""
    sign = tmp_path / "sign"
    if container:
        sign.touch()
    monkeypatch.setattr(utils, "_CONTAINER_SIGNS", (str(sign),))
    monkeypatch.setattr(utils, "_has_account", lambda uid: account)
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    used = container and not account
    assert (_read(cache_file) is not None) is used
    assert (tmp_path / "ran").exists() is used
    shared.chmod(0o1777)
    folder = shared / "outputs"
    folder.mkdir()
    assert (_save(_hook(folder)).parent == folder) is used


@needs_owners
def test_accounts_are_looked_up():
    assert utils._has_account(os.getuid())
    assert not utils._has_account(2**31 - 7)


@needs_owners
def test_a_folder_that_the_group_can_write_to_is_used(cache_file):
    """The usual mode where each user has a group, and of project folders."""
    cache_file.parent.chmod(0o2775)
    cache_file.chmod(0o664)
    assert _read(cache_file) is not None


@needs_owners
def test_a_new_cache_is_for_this_user_only_whatever_the_umask(tmp_path):
    before = os.umask(0)
    try:
        path = tmp_path / "new" / "cache.sqlite"
        assert _read(path) is not None
        assert _read(path) is not None
    finally:
        os.umask(before)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700


@needs_owners
def test_the_file_that_is_opened_is_the_one_that_was_checked(
    cache_file, tmp_path, monkeypatch
):
    """A link behind a link can change after the check."""
    (tmp_path / "between").mkdir()
    between = tmp_path / "between" / "link"
    between.symlink_to(cache_file)
    first = tmp_path / "first"
    first.symlink_to(between)
    connect = sqlite3.connect
    opened = []

    def race(path, *args, **kwargs):
        between.unlink()
        between.symlink_to(tmp_path / "elsewhere")
        opened.append(path)
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite_backend.sqlite3, "connect", race)
    with suppress(sqlite3.Error):
        sqlite_backend.PersistentCache(str(first)).close()
    assert opened[0] == str(cache_file.resolve())
    assert not (tmp_path / "elsewhere").exists()


@needs_owners
@pytest.mark.parametrize("ending", ["", "-wal", "-journal"])
def test_each_file_of_the_cache_counts(cache_file, monkeypatch, ending):
    """sqlite takes over the content of a log that it finds beside the file."""
    foreign = f"{cache_file}{ending}"
    Path(foreign).touch()
    monkeypatch.setattr(
        sqlite_backend, "owned_by_another_user", lambda path: path == foreign
    )
    with pytest.raises(sqlite_backend.UntrustedCacheFile, match="belongs to user"):
        sqlite_backend.PersistentCache(str(cache_file))


@needs_owners
def test_a_cache_file_that_appears_while_it_is_opened_is_refused(
    cache_file, monkeypatch
):
    looks = []

    def later(path):
        looks.append(path)
        return looks.count(str(cache_file)) > 2  # from the second look on

    monkeypatch.setattr(sqlite_backend, "owned_by_another_user", later)
    with pytest.raises(sqlite_backend.UntrustedCacheFile):
        sqlite_backend.PersistentCache(str(cache_file))


@needs_owners
@pytest.mark.parametrize("where", ["folder", "above", "behind a link"])
def test_a_log_swapped_in_during_the_opening_does_not_run(
    cache_file, tmp_path, monkeypatch, where
):
    """In a 0777 folder without the sticky bit anybody can win this race."""
    log = tmp_path / "prepared-wal"
    with closing(sqlite3.connect(cache_file, isolation_level=None)) as connection:
        entry = connection.execute("SELECT * FROM cache_entries").fetchone()
        connection.execute("DELETE FROM cache_entries")
        connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        marks = ", ".join("?" * len(entry))
        connection.execute(f"INSERT INTO cache_entries VALUES ({marks})", entry)
        shutil.copy(f"{cache_file}-wal", log)
        connection.execute("DELETE FROM cache_entries")  # only the log has it now
    connect = sqlite3.connect
    swapped = []

    def race(path, *args, **kwargs):
        if not swapped:
            shutil.copy(log, f"{cache_file}-wal")
        swapped.append(path)
        return connect(path, *args, **kwargs)

    monkeypatch.setattr(sqlite_backend.sqlite3, "connect", race)
    path = cache_file
    if where == "above":
        cache_file.parent.parent.chmod(0o777)
    else:
        cache_file.parent.chmod(0o777)
    if where == "behind a link":
        (tmp_path / "mine").mkdir()
        path = tmp_path / "mine" / "cache.sqlite"
        path.symlink_to(cache_file)
    try:
        with patch("tooluniverse.cache.result_cache_manager.logger") as logger:
            assert _read(path, warn_on_persistence_error=False) is None
    finally:
        cache_file.parent.parent.chmod(0o700)
    said = str(logger.warning.call_args.args[1])
    open_folder = cache_file.parent.parent if where == "above" else cache_file.parent
    assert f"`chmod o-w {open_folder}`" in said
    assert not (tmp_path / "ran").exists()
    assert swapped == []


@needs_owners
def test_the_sticky_bit_is_enough(cache_file):
    cache_file.parent.chmod(0o1777)
    assert _read(cache_file) is not None


def test_a_system_without_file_owners_uses_the_cache(cache_file, monkeypatch):
    """Windows gives every file and folder a mode that looks open to everybody."""
    monkeypatch.delattr(os, "geteuid", raising=False)
    cache_file.chmod(0o666)
    assert _read(cache_file) is not None


@needs_owners
def test_other_folders_that_everybody_can_change_are_refused_too(
    shared, tmp_path, monkeypatch
):
    shared.chmod(0o777)
    with pytest.raises(RuntimeError, match="everybody can replace files.*set TMPDIR"):
        protocol.socket_path("demo")
    shared.chmod(0o1777)
    assert protocol.socket_path("demo")

    folder = tmp_path / "open"
    folder.mkdir()
    folder.chmod(0o777)
    assert _save(_hook(folder)).parent.parent == shared
    assert list(folder.iterdir()) == []

    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(folder))
    assert Path(cellmarker_tool._data_folder()).parent == shared
    folder.chmod(0o755)
    assert Path(cellmarker_tool._data_folder()).parent == folder


@pytest.mark.parametrize("name", ["TOOLUNIVERSE_CACHE_PATH", "TOOLUNIVERSE_CACHE_DIR"])
def test_a_tilde_in_the_cache_settings_is_the_home_folder(tmp_path, monkeypatch, name):
    """An MCP client passes the text of its JSON settings on as it is."""
    for other in ("TOOLUNIVERSE_CACHE_PATH", "TOOLUNIVERSE_CACHE_DIR"):
        monkeypatch.delenv(other, raising=False)
    monkeypatch.setenv("TOOLUNIVERSE_CACHE_PERSIST", "true")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv(name, "~/mine/cache.sqlite" if "PATH" in name else "~/mine")
    monkeypatch.chdir(tmp_path)
    tu = execute_function.ToolUniverse()
    tu.close()
    assert (tmp_path / "home" / "mine" / "cache.sqlite").is_file()
    if "DIR" in name:
        assert unified_model_datasets.cache_dir().parent == tmp_path / "home" / "mine"
    assert not (tmp_path / "~").exists()


@needs_owners
def test_a_cache_file_that_everybody_can_write_is_refused(cache_file):
    cache_file.chmod(0o666)
    with pytest.raises(sqlite_backend.UntrustedCacheFile, match="everybody can write"):
        sqlite_backend.PersistentCache(str(cache_file))


@needs_owners
@pytest.mark.parametrize("home", ["missing", "a file", "unreadable"])
def test_tooluniverse_starts_without_a_usable_home(tmp_path, monkeypatch, home):
    for name in (
        "TOOLUNIVERSE_CACHE_PATH",
        "TOOLUNIVERSE_CACHE_DIR",
        "TOOLUNIVERSE_HOME",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TOOLUNIVERSE_CACHE_PERSIST", "true")
    monkeypatch.chdir(tmp_path)
    folder = tmp_path / "home"
    if home == "missing":

        def no_home():
            raise RuntimeError("Could not determine home directory.")

        monkeypatch.setattr(execute_function.Path, "home", no_home)
    else:
        folder.write_text("") if home == "a file" else folder.mkdir()
        folder.chmod(0o000)
        monkeypatch.setenv("HOME", str(folder))
        monkeypatch.setenv("USERPROFILE", str(folder))
    try:
        tu = execute_function.ToolUniverse()
        assert tu.cache_manager.persistent is None
        tu.close()
        if home != "a file":
            folder = execute_function.ToolUniverse._resolve_workspace(None, True)
            assert folder == tmp_path / ".tooluniverse"
    finally:
        folder = tmp_path / "home"
        if folder.exists():
            folder.chmod(0o700)


def test_saved_outputs_go_to_the_users_own_folder(monkeypatch, tmp_path):
    template = (SRC / "template" / "file_save_hook_config.json").read_text()
    folders = re.findall(r'"temp_dir": "([^"]+)"', template)
    json.loads(template)
    assert folders and all(f.startswith("~/") for f in folders)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    hook = FileSaveHook({"name": "h", "hook_config": {}, "temp_dir": folders[0]})
    assert Path(hook.temp_dir).is_relative_to(tmp_path)
    assert Path(hook.temp_dir).is_dir()


def test_no_module_opens_a_fixed_name_in_the_temp_folder():
    """gettempdir() with a constant name is how such a file comes back."""
    fixed = re.compile(r"""gettempdir\(\)\s*,\s*["']|open\(\s*["']/(?:var/)?tmp/""")
    found = [
        str(p.relative_to(SRC))
        for p in SRC.rglob("*.py")
        if p.parent.name != "tools" and fixed.search(p.read_text(encoding="utf-8"))
    ]
    assert found == []


SKILL_FOLDERS = [
    folder
    for folder in (
        REPO / "skills",
        REPO / "plugin/skills",
        REPO / "plugins/tooluniverse/skills",
    )
    if folder.is_dir()
]


@pytest.mark.parametrize(
    "folder", SKILL_FOLDERS, ids=lambda f: str(f.relative_to(REPO))
)
def test_skills_keep_nothing_under_a_fixed_name_in_the_temp_folder(folder):
    fixed = re.compile(
        r"""gettempdir\(\)\s*,\s*["']|Path\(["']/tmp["']\)|/tmp/tu-skills"""
    )
    found = [
        str(p.relative_to(folder))
        for p in folder.rglob("*")
        if p.suffix in {".py", ".md", ".sh"}
        and not p.name.startswith("test_")
        and not p.relative_to(folder).parts[0].startswith("devtu-")  # maintainers' own
        and fixed.search(p.read_text(encoding="utf-8"))
    ]
    assert found == []


INSTALL_GUIDES = [
    "tooluniverse-install-skills/SKILL.md",
    "setup-tooluniverse/SKILL.md",
    "setup-tooluniverse/CLAUDE_DESKTOP.md",
    "setup-tooluniverse/TRAE.md",
]


@pytest.mark.skipif(os.name == "nt", reason="runs bash")
@pytest.mark.parametrize("works", [True, False])
@pytest.mark.parametrize("guide", INSTALL_GUIDES)
def test_the_install_commands_copy_only_what_was_cloned(tmp_path, guide, works):
    text = (REPO / "skills" / guide).read_text(encoding="utf-8")
    [block] = [
        b for b in re.findall(r"```bash\n(.*?)```", text, re.S) if "git clone" in b
    ]
    (tmp_path / "bin").mkdir()
    (tmp_path / "tmp").mkdir()
    git = tmp_path / "bin" / "git"
    git.write_text(
        "#!/bin/bash\n"
        '[ "$1" = clone ] || exit 0\n'
        f"{'true' if works else 'exit 128'}\n"
        'mkdir -p "${@: -1}/skills/one" && touch "${@: -1}/skills/one/SKILL.md"\n'
    )
    git.chmod(0o755)
    out = subprocess.run(
        ["bash", "-c", block],
        cwd=tmp_path,
        env={
            "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}",
            "HOME": str(tmp_path / "home"),
            "TMPDIR": str(tmp_path / "tmp"),
        },
        capture_output=True,
        text=True,
    )
    assert ("Skills installed" in out.stdout) is works, out
    assert len(list(tmp_path.rglob("one/SKILL.md"))) == works
    assert list((tmp_path / "tmp").iterdir()) == []
