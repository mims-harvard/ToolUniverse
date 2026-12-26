"""A forked child must not use the connections its parent opened.

On a shared connection parent and children read each other's answers, and a tool returned
another process's record as a success. The server here tells which connection (client port) a
request came in on, so the tests need no race to see the sharing.
"""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tooluniverse import fork_connections

pytestmark = [
    pytest.mark.unit,
    pytest.mark.skipif(not hasattr(os, "fork"), reason="needs os.fork"),
]


class _TellsTheConnection(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        body = json.dumps(
            {"connection": self.client_address[1], "asked": self.path}
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _TellsTheConnection)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()
    httpd.server_close()


# Runs in a process of its own: pytest has threads, and forking a process with threads is unsafe.
_START = """
import json, os, sys
from tooluniverse import shared_http_session
from tooluniverse.base_rest_tool import BaseRESTTool

base, prefix = sys.argv[1:]
tool = BaseRESTTool({
    "name": "lookup", "type": "BaseRESTTool",
    "fields": {"endpoint": base + "/{id}"},
    "parameter": {"type": "object", "properties": {"id": {"type": "string"}}},
})

def look_up(name):
    answer = tool.run({"id": name})
    assert answer["status"] == "success", answer
    assert answer["data"]["asked"] == prefix + "/" + name, answer
    return answer["data"]["connection"]

def in_child(work):
    reading, writing = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            os.write(writing, json.dumps(work()).encode())
        except BaseException as error:
            os.write(writing, json.dumps(repr(error)).encode())
        os._exit(0)
    os.close(writing)
    with os.fdopen(reading) as pipe:
        result = json.loads(pipe.read())
    os.waitpid(pid, 0)
    return result
"""


def _run(script, base, prefix="", **env):
    clean = {k: v for k, v in os.environ.items() if not k.lower().endswith("_proxy")}
    done = subprocess.run(
        [sys.executable, "-c", _START + script, base, prefix],
        check=False,
        capture_output=True,
        text=True,
        timeout=50,
        env={**clean, **env},
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout.splitlines()[-1])


_PARENT_AND_CHILDREN = """
before = look_up("a")
first, second = (in_child(lambda: [look_up("b"), look_up("c")]) for _ in range(2))
print(json.dumps([before, first, second, look_up("d")]))
"""


def _assert_nobody_shares(before, first, second, after):
    assert after == before, "the parent lost its own connection"
    assert first[0] == first[1] and second[0] == second[1], "a child keeps its own"
    assert len({before, first[0], second[0]}) == 3, "a connection was shared"


def test_parent_and_children_use_their_own_connections(server):
    _assert_nobody_shares(*_run(_PARENT_AND_CHILDREN, server))


def test_connections_through_a_proxy_are_not_shared_either(server):
    # The server answers any absolute address, so it can stand in for a proxy.
    asked = "http://database.invalid"
    result = _run(_PARENT_AND_CHILDREN, asked, prefix=asked, http_proxy=server)
    _assert_nobody_shares(*result)


def test_child_does_not_wait_for_a_lock_held_during_the_fork(server):
    script = """
adapter = shared_http_session._SHARED_POOL_ADAPTER
with adapter._proxy_lock:
    free = in_child(lambda: adapter._proxy_lock.acquire(timeout=0))
print(json.dumps(free))
"""
    assert _run(script, server) is True


def test_child_keeps_the_configured_pool_sizes(server):
    script = """
def sizes():
    pool = shared_http_session._SHARED_POOL_ADAPTER.poolmanager.connection_from_url(base)
    manager = shared_http_session._SHARED_POOL_ADAPTER.poolmanager
    return [manager.pools._maxsize, pool.pool.maxsize, pool.block]
print(json.dumps([sizes(), in_child(sizes)]))
"""
    parent, child = _run(
        script,
        server,
        TOOLUNIVERSE_HTTP_POOL_CONNECTIONS="7",
        TOOLUNIVERSE_HTTP_POOL_MAXSIZE="5",
    )
    assert parent == child == [7, 5, False]


# Sessions that belong to one tool, one module or one client, not to the shared pool.
_OWN_SESSION = {
    "tool": """
from tooluniverse.jaspar_tool import JASPARRESTTool
tool = JASPARRESTTool({"name": "own", "type": "JASPARRESTTool", "fields": {"endpoint": base + "/{id}"}})
""",
    "tool that cannot be hashed": """
from tooluniverse.jaspar_tool import JASPARRESTTool
class Unhashable(JASPARRESTTool):
    __hash__ = None
tool = Unhashable({"name": "own", "type": "JASPARRESTTool", "fields": {"endpoint": base + "/{id}"}})
""",
    "module": """
from tooluniverse import openalex_tool
def look_up(name):
    return openalex_tool._SESSION.get(base + "/" + name, timeout=5).json()["connection"]
""",
    "client": """
from tooluniverse import ToolUniverseClient
client = ToolUniverseClient(base)
def look_up(name):
    return client.session.get(base + "/" + name, timeout=5).json()["connection"]
""",
}


@pytest.mark.parametrize("holder", _OWN_SESSION)
def test_sessions_outside_the_shared_pool_are_not_shared(server, holder):
    result = _run(_OWN_SESSION[holder] + _PARENT_AND_CHILDREN, server)
    _assert_nobody_shares(*result)


def test_a_session_keeps_its_settings_in_the_child(server):
    script = """
import requests, ssl
from tooluniverse.base_tool import BaseTool
class Adapter(requests.adapters.HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, ssl_context=ssl.create_default_context(), **kwargs)
tool = BaseTool({"name": "own"})
tool.session = requests.Session()
tool.session.headers["X-Mine"] = "1"
tool.session.cookies.set("a", "b")
tool.session.mount(base, Adapter(max_retries=4, pool_connections=3, pool_maxsize=2))
def settings():
    adapter = tool.session.get_adapter(base)
    manager = adapter.poolmanager
    return [tool.session.headers["X-Mine"], tool.session.cookies["a"], adapter.max_retries.total,
            manager.pools._maxsize, manager.connection_pool_kw["maxsize"], "ssl_context" in manager.connection_pool_kw]
print(json.dumps([settings(), in_child(settings)]))
"""
    parent, child = _run(script, server)
    assert parent == child == ["1", "b", 4, 3, 2, True]


def test_sessions_of_the_program_itself_are_left_alone(server):
    script = """
import requests
mine = requests.Session()
def manager():
    return id(mine.get_adapter(base).poolmanager)
print(json.dumps([manager(), in_child(manager)]))
"""
    parent, child = _run(script, server)
    assert parent == child


def test_a_dropped_tool_is_not_kept_alive():
    import gc

    from tooluniverse import fork_connections
    from tooluniverse.base_tool import BaseTool

    tool = BaseTool({"name": "short-lived"})
    key = id(tool)
    assert fork_connections._HOLDERS[key] is tool
    del tool
    gc.collect()
    assert key not in fork_connections._HOLDERS


def test_tools_created_during_a_fork_do_not_disturb_it():
    """The look through the tools runs in the parent while its other threads go on."""

    class Holder:
        pass

    alive = [Holder() for _ in range(2000)]
    for holder in alive:
        fork_connections.reset_sessions_after_fork(holder)
    stop = threading.Event()

    def create():
        while not stop.is_set():
            fork_connections.reset_sessions_after_fork(Holder())

    creator = threading.Thread(target=create)
    interval = sys.getswitchinterval()
    sys.setswitchinterval(1e-5)
    creator.start()
    try:
        for _ in range(200):
            fork_connections._find_adapters()
    finally:
        stop.set()
        creator.join()
        sys.setswitchinterval(interval)
