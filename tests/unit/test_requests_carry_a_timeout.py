"""A request with no timeout can hold a tool for ever.

Found by a corpus scan (2026-12-25): four requests in tool modules were sent
without any timeout -- `execute_RESTful_query_detailed`, which every Monarch,
HPO and ClinicalTrials.gov tool in the catalogue goes through, and the three
OpenAlex calls. A host that accepts the connection and then says nothing holds
the call until the process is killed.

The same scan found hosts that refuse connections for a whole day
(ampsphere-api.big-data-biology.org, aflow.org): with a single-value timeout
each of those calls costs the full read budget, so those two modules now use a
(connect, read) pair.
"""

import ast
from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse
from tooluniverse import (
    aflow_tool,
    ampsphere_record_tool,
    ampsphere_tool,
    restful_tool,
)

pytestmark = pytest.mark.unit

_MODULES = (
    "restful_tool.py",
    "openalex_tool.py",
    "ampsphere_tool.py",
    "ampsphere_record_tool.py",
    "aflow_tool.py",
)

_SOURCE_ROOT = Path(tooluniverse.__file__).parent


def _requests_calls(tree):
    """Every requests/session HTTP call in a module.

    Only a call whose receiver is `requests`, a `session`, or something named
    `*.requests`/`*.session` -- `self.tool_config.get(...)` is not an HTTP
    request.
    """
    methods = ("get", "post", "put", "delete", "head", "patch", "request")
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr not in methods:
            continue
        receiver = node.func.value
        if isinstance(receiver, ast.Name):
            receiver_name = receiver.id
        elif isinstance(receiver, ast.Attribute):
            receiver_name = receiver.attr
        else:
            continue
        if receiver_name in ("requests", "session", "_session", "http"):
            yield node


@pytest.mark.parametrize("module", _MODULES)
def test_every_request_in_the_module_carries_a_timeout(module):
    """No tool may make a request that can wait for ever."""
    path = _SOURCE_ROOT / module
    tree = ast.parse(path.read_text(encoding="utf-8"))
    missing = [
        node.lineno
        for node in _requests_calls(tree)
        if not any(kw.arg == "timeout" for kw in node.keywords)
    ]
    assert not missing, f"{module}: requests without a timeout at lines {missing}"


def test_the_shared_restful_query_sends_its_timeout():
    """The value, not only the keyword: a connect budget separate from read."""
    seen = {}

    class _Response:
        status_code = 200

        @staticmethod
        def json():
            return {"ok": 1}

    def fake_get(url, params=None, timeout=None):
        seen["timeout"] = timeout
        return _Response()

    with patch.object(restful_tool.requests, "get", fake_get):
        result, reason = restful_tool.execute_RESTful_query_detailed("http://x")

    assert reason is None and result == {"ok": 1}
    connect, read = seen["timeout"]
    assert 0 < connect <= 10
    assert read >= connect


@pytest.mark.parametrize(
    "timeout",
    [
        ampsphere_tool._TIMEOUT,
        ampsphere_record_tool._TIMEOUT,
        aflow_tool.AFLOWTool.TIMEOUT,
    ],
    ids=["ampsphere", "ampsphere_record", "aflow"],
)
def test_a_host_that_refuses_connections_costs_a_short_wait(timeout):
    """One number would be the wait for the connection too."""
    connect, read = timeout
    assert connect <= 10 < read
