"""`tu list`, `info` and `grep` do without jsonschema, rich and the remote runtime.

Each start of `tu` is a new process, so an import nobody uses is paid every time.
"""

import json
import os
import subprocess
import sys

import pytest

from tooluniverse import cli

pytestmark = pytest.mark.unit

UNUSED = ("jsonschema", "requests", "rich.console", "tooluniverse.remote_runtime")


def _tu(tmp_path, *argv):
    """Run `tu ARGV`; return its exit code, output and the modules it imported."""
    report = tmp_path / "modules.json"
    code = (
        "import atexit, json, sys\n"
        f"atexit.register(lambda: json.dump(sorted(sys.modules), open({str(report)!r}, 'w')))\n"
        "from tooluniverse_cli_entry import main\n"
        "main()\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "TOOLUNIVERSE_LIGHT_IMPORT"}
    env["TOOLUNIVERSE_HOME"] = str(tmp_path / "home")
    (tmp_path / "home").mkdir(exist_ok=True)
    done = subprocess.run(
        [sys.executable, "-c", code, *argv],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=300,
    )
    return done, set(json.loads(report.read_text(encoding="utf-8")))


@pytest.mark.parametrize(
    "argv",
    [
        ("list", "--raw", "--limit", "3"),
        ("grep", "uniprot", "--raw", "--limit", "3"),
        ("info", "UniProt_get_entry_by_accession", "--raw"),
    ],
    ids=lambda argv: argv[0],
)
def test_catalogue_commands_import_none_of_them(tmp_path, argv):
    done, modules = _tu(tmp_path, *argv)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout)["tools"]
    assert [m for m in UNUSED if m in modules] == []


def test_a_changed_profile_is_still_checked(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    (home / "profile.yaml").write_text("name: mine\nversion: '1.0'\ntools: 5\n")
    _, modules = _tu(tmp_path, "list", "--raw", "--limit", "3")
    assert "jsonschema" in modules


def test_the_shipped_profile_is_valid_and_loads_the_same():
    """Its check is skipped at every start, so it is made here."""
    from tooluniverse.profile import ProfileLoader, loader, validate_with_schema

    text = loader._SHIPPED_DEFAULT.read_text(encoding="utf-8")
    valid, errors, config = validate_with_schema(text)
    assert valid, errors
    assert ProfileLoader().load(str(loader._SHIPPED_DEFAULT)) == config


def test_remote_commands_still_know_the_providers(tmp_path):
    done, _ = _tu(tmp_path, "remote", "check", "no_such_provider")
    assert done.returncode == 2
    assert "invalid choice: 'no_such_provider'" in done.stderr
    assert "boltz" in done.stderr


def test_a_missing_catalogue_tool_is_still_explained():
    """A profile can leave list_tools out; then the engine's check says so."""

    class Engine:
        all_tool_dict = {"grep_tools": {}}

        def run_one_function(self, call, validate=True):
            return call["name"], validate

    assert cli._ask_catalogue(Engine(), "list_tools", {}) == ("list_tools", True)
    assert cli._ask_catalogue(Engine(), "grep_tools", {}) == ("grep_tools", False)


def test_richs_default_console_still_writes_to_stderr(tmp_path):
    code = (
        "import sys\n"
        "from tooluniverse.logging_config import reconfigure_for_stdio\n"
        "reconfigure_for_stdio()\n"
        "assert 'rich.console' not in sys.modules\n"
        "import rich\n"
        "rich.print('[b]hello[/b]')\n"
        "assert rich.get_console() is rich.get_console()\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "TOOLUNIVERSE_LIGHT_IMPORT": "1"},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout == ""
    assert "[b]hello[/b]" in done.stderr
