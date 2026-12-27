"""`import tooluniverse` and `load_tools()` leave requests and jsonschema alone.

Both are needed only once a tool is called or a profile is read, and cost a
third of the import. The public names that used to bring them in still work.
"""

import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

LAZY = ("requests", "jsonschema", "tooluniverse.profile", "tooluniverse.http_client")
PROFILE_NAMES = (
    "ProfileLoader",
    "validate_profile_config",
    "validate_with_schema",
    "validate_yaml_file_with_schema",
    "validate_yaml_format_by_template",
    "PROFILE_SCHEMA",
)


def _run(code, tmp_path, light="false"):
    env = {**os.environ, "TOOLUNIVERSE_LIGHT_IMPORT": light}
    env.pop("TOOLUNIVERSE_HOME", None)  # a workspace folder set for the tests
    done = subprocess.run(
        [sys.executable, "-c", "import json, sys\n" + code],
        env=env,
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_import_and_catalogue_load_neither(tmp_path):
    """In a folder without a .tooluniverse workspace, as most are."""
    after_import, after_load = _run(
        "import tooluniverse\n"
        f"seen = lambda: [m for m in {LAZY!r} if m in sys.modules]\n"
        "first = seen()\n"
        "tu = tooluniverse.ToolUniverse()\n"
        "tu.load_tools()\n"
        "assert len(tu.all_tools) > 1000\n"
        "print(json.dumps([first, seen()]))",
        tmp_path,
    )
    assert after_import == []
    assert after_load == []


@pytest.mark.parametrize("light", ["false", "true"])
def test_the_names_are_still_public(tmp_path, light):
    same = _run(
        "import tooluniverse\n"
        f"names = {PROFILE_NAMES!r}\n"
        "listed = all(n in tooluniverse.__all__ for n in names)\n"
        "got = [getattr(tooluniverse, n) for n in names]\n"
        "from tooluniverse import profile, http_client, ToolUniverseClient\n"
        "print(json.dumps([listed,\n"
        "    all(g is getattr(profile, n) for g, n in zip(got, names)),\n"
        "    all(n in vars(tooluniverse) for n in names),\n"
        "    ToolUniverseClient is http_client.ToolUniverseClient,\n"
        "    tooluniverse._HTTP_CLIENT_AVAILABLE]))",
        tmp_path,
        light,
    )
    assert same == [True] * 5


def test_without_requests_the_client_exists_and_says_what_to_install(tmp_path):
    available, message = _run(
        "sys.modules['requests'] = None\n"
        "import tooluniverse\n"
        "from tooluniverse import ToolUniverseClient\n"
        "try:\n"
        "    ToolUniverseClient('http://x')\n"
        "except ImportError as exc:\n"
        "    print(json.dumps([tooluniverse._HTTP_CLIENT_AVAILABLE, str(exc)]))",
        tmp_path,
    )
    assert available is False
    assert "pip install tooluniverse[client]" in message


def test_a_replaced_jsonschema_validate_is_the_one_called(monkeypatch):
    import jsonschema

    from tooluniverse.profile import validate_with_schema

    calls = []
    monkeypatch.setattr(jsonschema, "validate", lambda **kw: calls.append(kw))
    ok, errors, _ = validate_with_schema("name: x\n")
    assert ok, errors
    assert len(calls) == 1


def test_a_workspace_folder_is_still_read(tmp_path):
    folder = tmp_path / "ws"
    folder.mkdir()
    (folder / "one_tool.py").write_text("x = 1\n", encoding="utf-8")
    (folder / "two.json").write_text("[]", encoding="utf-8")

    from tooluniverse import ToolUniverse

    tu = ToolUniverse(load_workspace=False)
    tu._workspace_dir = folder
    python_files, json_files = tu._get_user_tool_files()
    assert [p.name for p in python_files] == ["one_tool.py"]
    assert [p.name for p in json_files] == ["two.json"]
