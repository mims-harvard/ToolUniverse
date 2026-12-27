"""Nothing is read from a name that another user could take in the temp folder."""

import json
import os
import re
import stat
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import file_download_tool
from tooluniverse.output_hook import FileSaveHook
from tooluniverse.remote_resident import protocol

pytestmark = pytest.mark.unit

SRC = Path(protocol.__file__).resolve().parents[1]
needs_owners = pytest.mark.skipif(not hasattr(os, "getuid"), reason="needs file owners")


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


def _download(body, **arguments):
    answer = MagicMock(status_code=200, headers={}, text="")
    answer.iter_content.return_value = [body]
    tool = file_download_tool.FileDownloadTool({"name": "t"})
    with patch.object(file_download_tool.requests, "get", return_value=answer):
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
