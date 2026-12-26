"""The prepared catalogue file may only ever save time, never change what is loaded."""

import errno
import io
import json
import os
import subprocess
import sys
import textwrap
import time

import pytest

from tooluniverse import catalog_file, execute_function
from tooluniverse.execute_function import ToolUniverse
from tooluniverse.tool_record import _Mapped

pytestmark = pytest.mark.unit


def tool(name, **more):
    return {
        "name": name,
        "type": "LocalTool",
        "description": f"é {name}",
        "parameter": {"type": "object", "properties": {"q": {"type": "string"}}},
        "test_examples": [{"q": name}, {"q": None}],
        "return_schema": {},
        **more,
    }


class Install:
    """A package with three tool files, and a cache folder of its own."""

    def __init__(self, root):
        self.data = root / "data"
        self.cache = root / "cache"
        self.data.mkdir()
        self.files = {}
        self.parsed = []
        for name in ("one", "two", "three"):
            self.files[name] = str(self.data / f"{name}.json")
            self.write(name, [tool(name + "_a"), tool(name + "_b", number=1.5)])

    def write(self, name, tools, age=100):
        """Files that were just written are not taken in, see the test on that."""
        with open(self.files[name], "w", encoding="utf-8") as file:
            json.dump(tools, file)
        os.utime(self.files[name], (time.time() - age,) * 2)

    def load(self, files=None, **how):
        """The configs a new process would load, and the files it would parse."""
        self.parsed.clear()
        universe = ToolUniverse(
            tool_files=dict(files or self.files), load_workspace=False
        )
        universe.load_tools(**{"categories": list(files or self.files), **how})
        return universe

    def text(self, **how):
        return json.dumps(self.load(**how).tool_category_dicts)

    @property
    def file(self):
        (found,) = (self.cache / "discovery").glob("catalog_*")
        return found


@pytest.fixture
def install(tmp_path, monkeypatch):
    made = Install(tmp_path)
    original = execute_function.read_json_list

    def read(path):
        made.parsed.append(os.path.basename(path)[: -len(".json")])
        return original(path)

    monkeypatch.setattr(execute_function, "read_json_list", read)
    monkeypatch.setattr(execute_function, "_read_json_list_as_shipped", read)
    monkeypatch.setattr(catalog_file, "default_tool_files", made.files)
    monkeypatch.setattr(catalog_file, "_DATA", os.path.join(made.data, ""))
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(made.cache))
    monkeypatch.delenv("TOOLUNIVERSE_DISABLE_CATALOG_FILE", raising=False)
    return made


def test_the_second_load_parses_nothing_and_gives_the_same(install, monkeypatch):
    first = install.text()
    assert install.parsed == ["one", "two", "three"]
    universe = install.load()
    assert install.parsed == []
    assert json.dumps(universe.tool_category_dicts) == first
    record = install.load().all_tool_dict["one_a"]
    assert type(dict.get(record, "parameter")) is _Mapped
    monkeypatch.setenv("TOOLUNIVERSE_DISABLE_CATALOG_FILE", "1")
    assert install.text() == first
    assert install.parsed == ["one", "two", "three"]


def test_two_loads_do_not_share_what_one_of_them_changes(install):
    install.load()
    one, other = install.load(), install.load()
    one.all_tool_dict["one_a"]["parameter"]["title"] = "mine"
    one.all_tool_dict["one_a"]["description"] = "mine"
    assert other.all_tool_dict["one_a"]["description"] == "é one_a"
    assert "title" not in other.all_tool_dict["one_a"]["parameter"]
    assert "title" not in one.all_tool_dict["one_b"]["parameter"]


def test_a_changed_an_added_and_a_removed_file_are_seen(install):
    install.load()
    install.write("two", [tool("two_c")])
    assert "two_c" in install.load().all_tool_dict
    assert install.parsed == ["two"]
    # Same size, other time.
    install.write("two", [tool("two_d")], age=50)
    names = install.load().all_tool_dict
    assert "two_d" in names and "two_c" not in names
    # Same time, other size.
    install.write("two", [tool("two_long")], age=50)
    assert "two_long" in install.load().all_tool_dict

    install.files["four"] = str(install.data / "four.json")
    install.write("four", [tool("four_a")])
    assert "four_a" in install.load().all_tool_dict
    assert install.parsed == ["four"]
    install.load()
    assert install.parsed == []

    os.remove(install.files["one"])
    assert "one_a" not in install.load().all_tool_dict
    del install.files["three"]
    assert "three_a" not in install.load().all_tool_dict


def test_a_file_changed_a_moment_ago_is_not_taken_in(install):
    """It could change again within the second that the time stamp shows."""
    install.write("two", [tool("two_a")], age=0)
    install.load()
    install.load()
    assert install.parsed == ["two"]


def test_time_stamps_cut_to_whole_seconds_still_match(install):
    """Archives and container images keep no more than that."""
    install.load()
    for path in install.files.values():
        os.utime(path, (int(os.stat(path).st_mtime),) * 2)
    install.load()
    assert install.parsed == []


def test_loading_some_categories_adds_to_the_file(install):
    install.load(categories=["one"])
    install.load(categories=["two"])
    install.load()
    assert install.parsed == ["three"]
    install.load()
    assert install.parsed == []


def cut(data):
    return data[: len(data) // 2]


def flip(where):
    def change(data):
        at = int(where * (len(data) - 1))
        return data[:at] + bytes([data[at] ^ 4]) + data[at + 1 :]

    return change


DAMAGE = {
    "empty": lambda data: b"",
    "short": lambda data: data[:10],
    "cut": cut,
    "last byte gone": lambda data: data[:-1],
    "longer": lambda data: data + b"\0",
    "zeroed": lambda data: bytes(len(data)),
    "second half zeroed": lambda data: cut(data) + bytes(len(data) - len(cut(data))),
    "zeroed after the header": lambda data: data[:28] + bytes(len(data) - 28),
    "something else": lambda data: b"[1, 2]" * 100,
    **{f"bit flipped at {i}%": flip(i / 100) for i in range(0, 101, 5)},
}


@pytest.mark.parametrize("damage", DAMAGE.values(), ids=DAMAGE.keys())
def test_a_damaged_file_is_noticed_and_written_again(install, damage, capfd):
    expected = install.text()
    good = install.file.read_bytes()
    install.file.write_bytes(damage(good))
    capfd.readouterr()
    assert install.text() == expected
    assert install.parsed
    assert capfd.readouterr() == ("", "")
    install.load()
    assert install.parsed == []


def test_every_single_flipped_bit_is_noticed(install):
    install.files = {"one": install.files["one"]}
    expected = json.dumps(install.load().tool_category_dicts["one"])
    good = install.file.read_bytes()
    for at in range(0, len(good), 7):
        install.file.write_bytes(good[:at] + bytes([good[at] ^ 1]) + good[at + 1 :])
        read = catalog_file.CatalogFile(install.files).read("one")
        assert read is None or json.dumps(read) == expected, at


@pytest.mark.parametrize("part", range(6))
def test_a_file_made_by_other_code_is_not_used(install, monkeypatch, part):
    install.load()
    key = list(catalog_file._key())
    key[part] = "other"
    monkeypatch.setattr(catalog_file, "_key", lambda: tuple(key))
    install.load()
    assert install.parsed == ["one", "two", "three"]


def test_changed_defaults_are_seen(install, monkeypatch):
    from tooluniverse.tool_defaults import TOOL_DEFAULTS

    install.load()
    monkeypatch.setattr(TOOL_DEFAULTS.default_annotations, "destructiveHint", True)
    hints = install.load().all_tool_dict["one_a"]["mcp_annotations"]
    assert hints["destructiveHint"] is True


def test_only_packaged_files_go_in(install, tmp_path):
    mine = tmp_path / "mine.json"
    mine.write_text(json.dumps([tool("my_secret_tool")]))
    os.utime(mine, (time.time() - 100,) * 2)
    # One that is listed as the default, as those in ~/.tooluniverse are.
    install.files["user_mine"] = str(mine)
    # A packaged category for which this caller has a file of their own.
    for files in (install.files, {**install.files, "one": str(mine)}):
        for _ in range(2):
            assert "my_secret_tool" in install.load(files).all_tool_dict
        assert "mine" in install.parsed
    assert b"my_secret_tool" not in install.file.read_bytes()
    assert b"mine.json" not in install.file.read_bytes()
    assert install.load().all_tool_dict["one_a"]


def test_a_replaced_file_reader_gets_every_file(install, monkeypatch):
    """A service that hosts ToolUniverse changes the configs in this way."""
    install.load()
    before = install.file.read_bytes()

    def read(path):
        with open(path, encoding="utf-8") as file:
            return [{**each, "description": "theirs"} for each in json.load(file)]

    monkeypatch.setattr(execute_function, "read_json_list", read)
    loaded = install.load().tool_category_dicts
    assert {t["description"] for tools in loaded.values() for t in tools} == {"theirs"}
    assert install.file.read_bytes() == before


def test_switched_off_it_neither_reads_nor_writes(install, monkeypatch):
    monkeypatch.setenv("TOOLUNIVERSE_DISABLE_CATALOG_FILE", "true")
    install.load()
    assert not install.cache.exists()


def refuse(number):
    def fail(*args, **kwargs):
        raise OSError(number, os.strerror(number))

    return fail


@pytest.mark.parametrize(
    "module, name, number",
    [
        (os, "makedirs", errno.EROFS),
        (catalog_file.tempfile, "mkstemp", errno.EACCES),
        (catalog_file.CatalogFile, "_write", errno.ENOSPC),
        (os, "replace", errno.EACCES),
    ],
)
def test_a_file_that_cannot_be_written_is_done_without(
    install, monkeypatch, capfd, module, name, number
):
    expected = install.text()
    install.file.unlink()
    capfd.readouterr()
    with monkeypatch.context() as broken:
        broken.setattr(module, name, refuse(number))
        assert install.text() == expected
        assert install.text() == expected
    assert install.parsed == ["one", "two", "three"]
    assert capfd.readouterr() == ("", "")
    assert not list(install.cache.rglob("catalog_*"))


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="needs file owners")
def test_a_read_only_folder_is_read_and_another_users_file_is_not(install, monkeypatch):
    install.load()
    folder = install.file.parent
    folder.chmod(0o500)
    try:
        install.load()
        assert install.parsed == []
        owner = os.getuid()
        monkeypatch.setattr(os, "getuid", lambda: owner + 1)
        if owner:
            install.load()
            assert install.parsed == ["one", "two", "three"]
    finally:
        folder.chmod(0o700)


def test_windows_and_folders_that_cannot_be_mapped_read_the_file(install, monkeypatch):
    expected = install.text()
    monkeypatch.setattr(catalog_file.mmap, "mmap", refuse(errno.ENODEV))
    assert install.text() == expected
    assert install.parsed == []


def test_only_a_file_on_a_local_disk_is_mapped(install, monkeypatch):
    """On a shared home folder another machine could replace the file under the map."""
    expected = install.text()
    mapped = []
    real = catalog_file.mmap.mmap
    monkeypatch.setattr(
        catalog_file.mmap, "mmap", lambda *a, **k: mapped.append(a) or real(*a, **k)
    )
    monkeypatch.setattr(catalog_file, "_is_local", lambda file: False)
    assert install.text() == expected
    assert (mapped, install.parsed) == ([], [])
    monkeypatch.setattr(catalog_file, "_is_local", lambda file: True)
    assert install.text() == expected
    assert (len(mapped), install.parsed) == (1, [])


@pytest.mark.skipif(not os.path.exists("/proc/self/mountinfo"), reason="Linux only")
def test_which_file_systems_count_as_local(tmp_path):
    with open(tmp_path / "file", "w") as file:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(catalog_file, "_LOCAL", frozenset())
            assert catalog_file._is_local(file) is False
    with open("/proc/self/mountinfo") as file:  # proc is not one of them
        assert catalog_file._is_local(file) is False


@pytest.mark.skipif(not hasattr(os, "major"), reason="needs device numbers")
@pytest.mark.parametrize(
    "system, local",
    [
        ("ext4", True),
        ("xfs", True),
        ("overlay", True),
        ("nfs", False),
        ("nfs4", False),
        ("lustre", False),
        ("fuse.sshfs", False),
        ("one_we_do_not_know", False),
    ],
)
def test_a_file_system_counts_as_local_by_its_name(
    tmp_path, monkeypatch, system, local
):
    with open(tmp_path / "file", "w") as file:
        device = os.fstat(file.fileno()).st_dev
        here = f"{os.major(device)}:{os.minor(device)}"
        mounts = (
            "28 34 0:0 / /other rw - ext4 /dev/other rw\n"
            f"29 34 {here} / /home\\040dir rw,noatime shared:7 - {system} source rw\n"
        )
        monkeypatch.setattr(
            catalog_file, "open", lambda *a, **k: io.StringIO(mounts), raising=False
        )
        assert catalog_file._is_local(file) is local


def test_a_file_replaced_while_in_use_stays_readable(install):
    install.load()
    universe = install.load()
    install.write("one", [tool("one_new")])
    install.load()
    assert universe.all_tool_dict["one_a"]["test_examples"][0] == {"q": "one_a"}


def test_files_of_installs_that_are_gone_are_removed(install):
    folder = install.cache / "discovery"
    folder.mkdir(parents=True)
    for name, days in (("catalog_x.bin", 40), ("catalog_y.bin", 5), ("ast_z.json", 40)):
        (folder / name).write_text("")
        os.utime(folder / name, (time.time() - days * 86400,) * 2)
    install.load()
    left = {path.name for path in folder.iterdir()}
    assert "catalog_x.bin" not in left and {"catalog_y.bin", "ast_z.json"} <= left
    assert len(left) == 3


def test_processes_that_start_at_once_get_the_same_tools(tmp_path):
    """With real tool files, and a worker forked from one that has loaded them."""
    code = """
        import hashlib, json, os
        from tooluniverse import ToolUniverse
        tu = ToolUniverse(load_workspace=False)
        tu.load_tools(categories=["uniprot", "gwas", "ensembl"], quiet=True)
        def digest():
            text = json.dumps(tu.all_tools)
            return hashlib.sha256(text.encode()).hexdigest()
        if hasattr(os, "fork"):
            child = os.fork()
            if not child:
                print(digest(), flush=True)
                os._exit(0)
            os.waitpid(child, 0)
        else:
            print(digest())
        print(digest())
    """
    env = {
        **os.environ,
        "TOOLUNIVERSE_TMPDIR": str(tmp_path),
        "TOOLUNIVERSE_CACHE_ENABLED": "false",
    }
    command = [sys.executable, "-c", textwrap.dedent(code)]

    def start(**more):
        return subprocess.Popen(
            command, env={**env, **more}, stdout=subprocess.PIPE, text=True
        )

    def digests(process):
        return process.communicate()[0].splitlines()[-2:]

    plain = digests(start(TOOLUNIVERSE_DISABLE_CATALOG_FILE="1"))
    assert not list(tmp_path.rglob("catalog_*"))
    together = [start(), start()]
    seen = [digests(process) for process in together]
    seen.append(digests(start()))
    assert len(plain) == 2 and len(set(plain)) == 1
    assert seen == [plain] * 3
    assert len(list(tmp_path.rglob("catalog_*"))) == 1
