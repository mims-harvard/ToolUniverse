"""The dead-service check must leave no way to the network, a browser included.

``test_a_dead_service_is_never_an_empty_answer`` is only worth what its
blocking is worth: a tool that reaches the internet through a path the check
does not cover answers from the live service while the check believes nothing
can answer, and the check then reports that tool as fine. This pins every path
the runner blocks, so a new one cannot be added without a test for it.

For the three request libraries the runner answers in place of the service, so
"blocked" means the check's own 500 came back. For a socket and for a browser
it refuses outright. The browser case asserts that no browser can be *started*,
not that a started browser fails to reach the internet: what a started browser
can reach depends on the machine, and a check whose result moves with the
machine is the thing being fixed here.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

RUNNER = Path(__file__).resolve().parent / "_run_examples_against_a_dead_service.py"

PROBE = """
import importlib.util, json, sys
sys.argv = ["runner", "refused", "/dev/null"]
spec = importlib.util.spec_from_file_location("runner", {runner!r})
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)

out = {{}}

import requests
try:
    r = requests.get("https://example.org/", timeout=5)
    out["requests"] = (
        "the check's own answer" if r.status_code == 500 else "reached the network"
    )
except Exception:
    out["requests"] = "refused"

import urllib.request, urllib.error
try:
    urllib.request.urlopen("https://example.org/", timeout=5)
    out["urllib"] = "reached the network"
except urllib.error.HTTPError as e:
    out["urllib"] = "the check's own answer" if e.code == 500 else "reached the network"
except Exception:
    out["urllib"] = "refused"

import socket
try:
    socket.create_connection(("example.org", 443), timeout=5)
    out["socket"] = "reached the network"
except Exception:
    out["socket"] = "refused"

try:
    import httpx
    try:
        r = httpx.get("https://example.org/", timeout=5)
        out["httpx"] = (
            "the check's own answer" if r.status_code == 500 else "reached the network"
        )
    except Exception:
        out["httpx"] = "refused"
except ImportError:
    out["httpx"] = "not installed"

try:
    from playwright.sync_api import sync_playwright
    try:
        with sync_playwright():
            out["browser"] = "started a browser"
    except Exception:
        out["browser"] = "refused"
except ImportError:
    out["browser"] = "not installed"

print("PROBE " + json.dumps(out))
"""


def _probe():
    run = subprocess.run(
        [sys.executable, "-c", PROBE.format(runner=str(RUNNER))],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=600,
    )
    for line in run.stdout.splitlines():
        if line.startswith("PROBE "):
            return json.loads(line[len("PROBE ") :])
    raise AssertionError(f"the probe printed no result:\n{run.stdout[-3000:]}")


@pytest.mark.parametrize(
    "path", ["requests", "urllib", "socket", "httpx", "browser"]
)
def test_the_runner_leaves_no_way_to_the_network(path):
    answer = _probe()[path]
    assert answer in ("refused", "the check's own answer", "not installed"), (
        f"the dead-service check leaves {path} open, so a tool that uses it "
        f"can answer from the live service while the check believes nothing "
        f"can answer, and the check reports that tool as fine (got {answer!r})"
    )


def test_a_browser_is_installed_here_so_the_browser_case_is_real():
    """Guard against the browser case passing because nothing could launch one."""
    answer = _probe()["browser"]
    if answer == "not installed":
        pytest.skip("no Playwright in this environment")
    assert answer == "refused"
