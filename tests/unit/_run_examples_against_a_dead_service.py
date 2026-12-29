"""Run every tool's first example while no service answers properly.

Not a test: ``test_a_dead_service_is_never_an_empty_answer.py`` starts it in its
own process, because tools keep downloads in module-level caches and a fake
answer must not reach other tests. Writes a JSON report: tool name -> the start
of the answer, for tools that sent a request and still reported success
(``silent``) and for those whose failure has no ``status: error`` (``unmarked``).

``refused``  every request is answered HTTP 500
``web_page`` every request is answered HTTP 200 with an HTML page (what a
             maintenance notice, a bot check or a login wall looks like)
"""

import http.client
import io
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request

import requests

MODE, REPORT = sys.argv[1:3]
PAGE = b"<html><head><title>Down</title></head><body>Down</body></html>"
STATUS = {"refused": 500, "web_page": 200}[MODE]

# These call a model, a package or another process, not a data service.
# CellMarker answers from a file in the package and needs a minute to read it.
SKIPPED_TYPES = {
    "AgenticTool",
    "CellMarkerTool",
    "ComposeTool",
    "SmolAgentTool",
    "PackageTool",
    "RemoteTool",
    "MCPAutoLoaderTool",
    "MCPClientTool",
}
# An answer that uses one of these words tells the reader that something is off.
DISCLOSES = re.compile(
    r"warn|fail|unavail|incomplete|could not|couldn't|error|partial|HTTP|not reach",
    re.I,
)

requests_sent = 0


def _count():
    global requests_sent
    requests_sent += 1


def _send(self, request, **kwargs):
    _count()
    response = requests.Response()
    response.status_code = STATUS
    response.headers["Content-Type"] = "text/html"
    response._content = PAGE
    response.raw = io.BytesIO(PAGE)
    response.encoding = "utf-8"
    response.reason = "Down"
    response.url = request.url
    response.request = request
    response.connection = self
    return response


def _open(self, request, data=None, timeout=None):
    _count()
    url = request if isinstance(request, str) else request.full_url
    headers = http.client.HTTPMessage()
    headers["Content-Type"] = "text/html"
    if STATUS >= 400:
        raise urllib.error.HTTPError(url, STATUS, "Down", headers, io.BytesIO(PAGE))
    return urllib.request.addinfourl(io.BytesIO(PAGE), headers, url, STATUS)


def _connect(self, address, *args):
    if self.family == getattr(socket, "AF_UNIX", None):
        return _real_connect(self, address, *args)
    _count()
    raise OSError("no network in this check")


requests.adapters.HTTPAdapter.send = _send
urllib.request.OpenerDirector.open = _open
_real_connect = socket.socket.connect
socket.socket.connect = _connect
socket.socket.connect_ex = _connect

try:
    import httpx

    def _httpx(self, request):
        _count()
        return httpx.Response(
            STATUS,
            headers={"content-type": "text/html"},
            content=PAGE,
            request=request,
        )

    httpx.HTTPTransport.handle_request = _httpx
except ImportError:
    pass

# A browser is a network path too. get_webpage_text_from_url falls back to
# Playwright when a request is refused, and the browser does its own
# networking in another process, where none of the patches above reach it.
# Without this, that tool really navigates to the address while this check
# believes nothing can answer: on a machine whose browser reaches the internet
# it returns the live page, and the check never sees it.
for _module, _name in (
    ("playwright.sync_api", "sync_playwright"),
    ("playwright.async_api", "async_playwright"),
):
    try:
        _mod = __import__(_module, fromlist=[_name])
    except Exception:
        continue

    def _no_browser(*_args, _name=_name, **_kwargs):
        _count()
        raise OSError(f"no network in this check ({_name})")

    setattr(_mod, _name, _no_browser)

from tooluniverse import ToolUniverse  # noqa: E402


def _is_an_unmarked_failure(answer):
    """The shapes a tool builds by hand: {"error": ...} and [{"error": ...}]."""
    if isinstance(answer, dict):
        failed = bool(answer.get("error")) or answer.get("success") is False
        return failed and answer.get("status") is None
    return (
        isinstance(answer, list)
        and len(answer) == 1
        and isinstance(answer[0], dict)
        and bool(answer[0].get("error"))
    )


def _reports_failure(answer):
    return isinstance(answer, dict) and bool(
        answer.get("error")
        or answer.get("status") in ("error", "failed")
        or answer.get("success") is False
    )


def main():
    global requests_sent
    tu = ToolUniverse()
    tu.load_tools()

    # Polling loops end by the clock, so a skipped sleep has to move it.
    slept = [0.0]
    real_time, real_monotonic = time.time, time.monotonic
    time.sleep = lambda seconds: slept.__setitem__(0, slept[0] + max(seconds, 0.01))
    time.time = lambda: real_time() + slept[0]
    time.monotonic = lambda: real_monotonic() + slept[0]

    silent = {}
    unmarked = {}
    checked = 0
    for name, config in list(tu.all_tool_dict.items()):
        examples = config.get("test_examples") or []
        if config.get("type") in SKIPPED_TYPES or not examples:
            continue
        arguments = examples[0]
        if isinstance(arguments, dict) and isinstance(arguments.get("arguments"), dict):
            arguments = arguments["arguments"]
        requests_sent = 0
        try:
            answer = tu.run_one_function(
                {"name": name, "arguments": json.loads(json.dumps(arguments))}
            )
        except Exception:
            continue  # raising is another defect; it does not mislead
        if not requests_sent:
            continue
        checked += 1
        text = json.dumps(answer, default=str)
        if _is_an_unmarked_failure(answer):
            unmarked[name] = text[:200]
        if not _reports_failure(answer) and not DISCLOSES.search(
            text.replace('"status": "success"', "")
        ):
            silent[name] = text[:200]
    with open(REPORT, "w", encoding="utf-8") as handle:
        json.dump({"checked": checked, "silent": silent, "unmarked": unmarked}, handle)
    os._exit(0)  # do not wait for threads a tool left behind


if __name__ == "__main__":
    main()
