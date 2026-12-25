"""`import tooluniverse` must not import the MCP server or huggingface_hub.

Together they were two thirds of the memory of the import and most of its time,
paid by every process that only runs tools. The public names still work: each is
imported when it is first asked for.
"""

import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

HEAVY = ("fastmcp", "mcp", "mcp_types", "huggingface_hub", "pandas", "scipy", "torch")


def _run(code):
    env = {**os.environ, "TOOLUNIVERSE_LIGHT_IMPORT": "false"}
    done = subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.strip().splitlines()[-1])


def test_loading_the_catalogue_imports_no_server():
    loaded = _run(
        "import json, sys, tooluniverse\n"
        "tu = tooluniverse.ToolUniverse(load_workspace=False)\n"
        "tu.load_tools()\n"
        "assert len(tu.all_tools) > 1000\n"
        f"print(json.dumps([m for m in {HEAVY!r} if m in sys.modules]))"
    )
    assert loaded == []


def test_the_server_names_are_still_public():
    seen = _run(
        "import json, tooluniverse\n"
        "listed = [n in dir(tooluniverse) for n in ('SMCP', 'create_smcp_server')]\n"
        "from tooluniverse import SMCP, create_smcp_server\n"
        "from tooluniverse import smcp\n"
        "print(json.dumps(listed + [SMCP is smcp.SMCP,\n"
        "    create_smcp_server is smcp.create_smcp_server,\n"
        "    tooluniverse.SMCP is SMCP, tooluniverse._SMCP_AVAILABLE]))"
    )
    assert seen == [True] * 6


def test_without_fastmcp_the_names_exist_and_say_what_to_install():
    message = _run(
        "import json, sys\n"
        "sys.modules['fastmcp'] = None\n"
        "import tooluniverse\n"
        "from tooluniverse import SMCP, create_smcp_server\n"
        "said = [tooluniverse._SMCP_AVAILABLE]\n"
        "for make in (SMCP, create_smcp_server):\n"
        "    try:\n"
        "        make()\n"
        "    except ImportError as exc:\n"
        "        said.append(str(exc))\n"
        "print(json.dumps(said))"
    )
    assert message[0] is False
    assert len(message) == 3
    assert all("pip install fastmcp" in m for m in message[1:])
