"""A server lets numpy calculate in the calling thread; an import, or the user's own setting, does not change.

Each case runs in a process of its own, because OpenBLAS reads the setting once, when numpy loads.
"""

import json
import os
import subprocess
import sys

import pytest

pytestmark = pytest.mark.unit

_SETTINGS = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")

# What a server does up to the moment it answers calls, without opening a port.
_STARTS = {
    "http": "smcp_server.run_http_server()",
    "stdio": "smcp_server.run_stdio_server()",
    "smcp": "smcp_server.run_smcp_server()",
    "http api": "http_api_server._tu_manager.get_instance()",
    "import only": "ToolUniverse()",
}
_SCRIPT = """
import json, os, sys
sys.argv = ["server"]
from tooluniverse import ToolUniverse, http_api_server, smcp_server

class NoTools:
    def __init__(self, **kwargs):
        ToolUniverse()  # reads the workspace's .env file, as the real one does
    def run_simple(self, **kwargs):
        pass
smcp_server.SMCP = NoTools
START
loaded_early = "numpy" in sys.modules
import numpy
threads = None
if sys.platform == "linux":
    threads = len(os.listdir("/proc/self/task"))
report = [os.environ.get(name) for name in SETTINGS] + [loaded_early, threads]
print("\\n" + json.dumps(report), file=sys.__stdout__)
"""


def _start(how, tmp_path, dotenv="", **env):
    (tmp_path / ".env").write_text(dotenv)
    clean = {k: v for k, v in os.environ.items() if k not in _SETTINGS}
    script = _SCRIPT.replace("START", _STARTS[how]).replace("SETTINGS", str(_SETTINGS))
    done = subprocess.run(
        [sys.executable, "-c", script],
        check=False,
        capture_output=True,
        text=True,
        timeout=100,
        env={**clean, "TOOLUNIVERSE_HOME": str(tmp_path), **env},
    )
    assert done.returncode == 0, done.stderr
    *settings, loaded_early, threads = json.loads(done.stdout.splitlines()[-1])
    assert not loaded_early, "numpy was loaded before the setting"
    return settings, threads


@pytest.mark.parametrize("server", ["http", "stdio", "smcp", "http api"])
def test_a_server_calculates_in_the_calling_thread(server, tmp_path):
    settings, threads = _start(server, tmp_path)
    assert settings == ["1", None, None]
    if threads is not None:
        _, idle = _start("import only", tmp_path, OPENBLAS_NUM_THREADS="1")
        assert threads <= idle + 1


def test_importing_the_package_changes_nothing(tmp_path):
    assert _start("import only", tmp_path)[0] == [None, None, None]


@pytest.mark.parametrize("name", _SETTINGS)
def test_the_users_number_wins(name, tmp_path):
    expected = ["3" if name == setting else None for setting in _SETTINGS]
    assert _start("smcp", tmp_path, **{name: "3"})[0] == expected


@pytest.mark.parametrize("server", ["smcp", "http api"])
def test_a_number_in_the_env_file_wins(server, tmp_path):
    settings, _ = _start(server, tmp_path, dotenv="OPENBLAS_NUM_THREADS=5\n")
    assert settings == ["5", None, None]
