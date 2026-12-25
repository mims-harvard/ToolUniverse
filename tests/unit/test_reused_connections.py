"""TOOLUNIVERSE_HTTP_REUSE_CONNECTIONS: requests.get from ToolUniverse's modules keeps connections.

The server tells on which connection (client port) each request came in.
"""

import os
import threading
import types

import pytest
import requests
from requests.auth import HTTPDigestAuth

from tests.helpers.local_servers import (
    start_server,
    stop_server,
    write_certificate,
)
from tooluniverse import shared_http_session

pytestmark = pytest.mark.unit
SWITCH = "TOOLUNIVERSE_HTTP_REUSE_CONNECTIONS"


def _module(name):
    """A module of this name that calls requests the ways tools do."""
    module = types.ModuleType(name)
    source = """
import requests
def get(url, timeout=20, **options): return requests.get(url, timeout=timeout, **options)
def head(url, **options): return requests.head(url, timeout=20, **options)
def post(url, **options): return requests.post(url, timeout=20, **options)
def request(method, url, **options): return requests.request(method, url, timeout=20, **options)
"""
    exec(source, module.__dict__)  # noqa: S102
    return module


TOOL, FOREIGN = _module("tooluniverse.some_tool"), _module("tooluniverse_extras.tool")


@pytest.fixture(autouse=True)
def as_without_switch(monkeypatch):
    for name in list(os.environ):
        if name.lower().endswith("_proxy") or name.endswith("_CA_BUNDLE"):
            monkeypatch.delenv(name)
    original = getattr(
        requests.api.request, "_tooluniverse_original", requests.api.request
    )
    monkeypatch.setattr(requests.api, "request", original)
    monkeypatch.setattr(requests, "request", original)
    monkeypatch.delenv(SWITCH, raising=False)
    return original


@pytest.fixture
def switched_on(as_without_switch, monkeypatch):
    monkeypatch.setenv(SWITCH, "true")
    shared_http_session.reuse_connections_if_asked()


@pytest.fixture
def server():
    running = start_server()
    yield running
    stop_server(running)


def _connections(*responses):
    return len({r.json()["connection"] for r in responses})


def test_nothing_is_replaced_unless_asked(as_without_switch, monkeypatch, server):
    for value in (None, "", "false", "0"):
        if value is not None:
            monkeypatch.setenv(SWITCH, value)
        shared_http_session.reuse_connections_if_asked()
        assert requests.request is requests.api.request is as_without_switch
    assert _connections(TOOL.get(server.url), TOOL.get(server.url)) == 2


@pytest.mark.parametrize("load_workspace", [True, False])
def test_creating_tooluniverse_reads_the_switch(
    as_without_switch, monkeypatch, tmp_path, load_workspace
):
    from tooluniverse import ToolUniverse

    if load_workspace:  # also from the workspace's .env file
        monkeypatch.setenv(SWITCH, "")
        monkeypatch.delenv(SWITCH)  # so that what the file sets is undone afterwards
        (tmp_path / ".env").write_text(f"{SWITCH}=true\n")
    else:
        monkeypatch.setenv(SWITCH, "true")
    ToolUniverse(workspace=str(tmp_path), load_workspace=load_workspace)
    assert requests.request is requests.api.request is not as_without_switch


def test_tools_keep_connections_and_others_do_not(switched_on, server):
    url = server.url
    assert _connections(TOOL.get(url), TOOL.get(url), TOOL.request("GET", url)) == 1
    TOOL.head(url)
    assert _connections(FOREIGN.get(url), FOREIGN.request("GET", url)) == 2
    assert _connections(requests.get(url, timeout=20), TOOL.get(url)) == 2


def test_switching_on_twice_changes_nothing_more(switched_on):
    before = requests.api.request
    shared_http_session.reuse_connections_if_asked()
    assert requests.api.request is before


def test_a_replacement_that_was_there_before_gets_the_other_calls(
    as_without_switch, monkeypatch, server
):
    seen = []

    def theirs(method, url, **options):
        seen.append(url)
        return as_without_switch(method, url, **options)

    monkeypatch.setattr(requests.api, "request", theirs)
    monkeypatch.setattr(requests, "request", theirs)
    monkeypatch.setenv(SWITCH, "1")
    shared_http_session.reuse_connections_if_asked()
    TOOL.get(server.url + "/tool")
    FOREIGN.get(server.url + "/foreign")
    assert seen == [server.url + "/foreign"]


def test_a_later_replacement_gets_every_call(switched_on, monkeypatch):
    monkeypatch.setattr(requests.api, "request", lambda *a, **k: "theirs")
    assert TOOL.get("http://localhost:1") == "theirs"


def test_cookies_logins_and_headers_end_with_the_call(switched_on, server):
    url = server.url
    first = TOOL.get(
        url + "/set-cookie",
        auth=("user", "secret"),
        headers={"X-Key": "secret"},
        cookies={"mine": "1"},
    )
    assert first.cookies["user"] == "one"
    second = TOOL.get(url)
    assert _connections(first, second) == 1
    sent = second.json()["headers"]
    assert not {"cookie", "authorization", "x-key"} & set(sent)


def test_cookies_hold_across_a_redirect_inside_one_call(switched_on, server):
    answer = TOOL.get(server.url + "/redirect").json()
    assert answer["asked"] == "/after"
    assert answer["headers"]["cookie"] == "step=1"
    assert "cookie" not in TOOL.get(server.url).json()["headers"]


def test_a_post_gets_a_new_connection_and_is_never_sent_twice(switched_on, server):
    url = server.url
    assert _connections(TOOL.get(url), TOOL.post(url, json={}), TOOL.post(url)) == 3
    with pytest.raises(requests.exceptions.ConnectionError):
        TOOL.post(url + "/drop-always", json={})
    assert server.seen.count(("POST", "/drop-always")) == 1


def test_a_lookup_on_a_connection_the_server_gave_up_is_sent_again(switched_on, server):
    url = server.url + "/drop-kept"
    first, second = TOOL.get(url), TOOL.get(url)
    assert second.ok and _connections(first, second) == 2
    assert server.seen.count(("GET", "/drop-kept")) == 3


def test_a_lookup_refused_on_a_new_connection_is_not_sent_again(switched_on, server):
    with pytest.raises(requests.exceptions.ConnectionError):
        TOOL.get(server.url + "/drop-always")
    assert server.seen.count(("GET", "/drop-always")) == 1


def test_a_lookup_with_a_body_is_not_sent_twice(switched_on, server):
    TOOL.get(server.url)
    assert TOOL.get(server.url + "/drop-kept", json={"a": 1}).ok
    assert server.seen.count(("GET", "/drop-kept")) == 1


def test_a_connection_unused_for_long_is_not_used(switched_on, server, monkeypatch):
    first = TOOL.get(server.url)
    now = shared_http_session.time.time()
    late = types.SimpleNamespace(time=lambda: now + 31)
    monkeypatch.setattr(shared_http_session, "time", late)
    second, third = TOOL.get(server.url), TOOL.get(server.url)
    assert _connections(first, second) == 2 and _connections(second, third) == 1
    # A clock that was set back says nothing about the idle time either.
    monkeypatch.setattr(
        shared_http_session, "time", types.SimpleNamespace(time=lambda: now)
    )
    assert _connections(third, TOOL.get(server.url)) == 2


def test_rest_tools_keep_their_connections_as_before(switched_on, server, monkeypatch):
    session = shared_http_session.create_shared_pool_session()
    first = session.get(server.url, timeout=20)
    now = shared_http_session.time.time()
    late = types.SimpleNamespace(time=lambda: now + 3600)
    monkeypatch.setattr(shared_http_session, "time", late)
    assert _connections(first, session.get(server.url, timeout=20)) == 1
    assert _connections(first, session.post(server.url, timeout=20)) == 1


def test_a_time_out_neither_sticks_nor_mixes_up_answers(switched_on, server):
    url = server.url
    TOOL.get(url)
    with pytest.raises(requests.exceptions.ReadTimeout):
        TOOL.get(url + "/slow", timeout=0.2)
    assert server.seen.count(("GET", "/slow")) == 1
    assert TOOL.get(url + "/mine").json()["asked"] == "/mine"
    server.release.set()
    assert TOOL.get(url + "/slow").json()["asked"] == "/slow"


def test_unread_and_read_streams(switched_on, server):
    url = server.url
    unread = TOOL.get(url + "/big", stream=True)
    next(unread.iter_content(10))
    assert TOOL.get(url + "/a").json()["asked"] == "/a"
    unread.close()
    assert TOOL.get(url + "/b").json()["asked"] == "/b"
    with TOOL.get(url + "/big", stream=True) as whole:
        size = sum(len(part) for part in whole.iter_content(65536))
    assert size == int(whole.headers["Content-Length"])
    assert TOOL.get(url + "/c").json()["asked"] == "/c"


def test_a_proxy_that_comes_and_goes(switched_on, server, monkeypatch):
    proxy = start_server()
    try:
        assert TOOL.get(server.url).ok and not proxy.seen
        monkeypatch.setenv("http_proxy", proxy.url)
        first, second = TOOL.get(server.url + "/x"), TOOL.get(server.url + "/y")
        assert _connections(first, second) == 1
        assert [path for _, path in proxy.seen] == ["/x", "/y"]
        monkeypatch.delenv("http_proxy")
        TOOL.get(server.url + "/z")
        assert len(proxy.seen) == 2 and server.seen[-1] == ("GET", "/z")
    finally:
        stop_server(proxy)


def test_many_threads_get_their_own_answers(switched_on, server):
    wrong, connections = [], set()

    def work(worker):
        for turn in range(15):
            asked = f"/{worker}-{turn}"
            answer = TOOL.get(server.url + asked).json()
            connections.add(answer["connection"])
            if answer["asked"] != asked:
                wrong.append(asked)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(50)
    assert len(server.seen) == 180 and not wrong
    assert len(connections) <= 12


def test_calls_that_the_pool_does_not_suit_go_the_old_way(switched_on, server):
    url = server.url
    for options in (
        {"verify": False},
        {"auth": HTTPDigestAuth("user", "secret")},
        {"auth": lambda request: request},
    ):
        assert _connections(TOOL.get(url, **options), TOOL.get(url, **options)) == 2


def test_certificates_are_checked_as_without_the_switch(
    switched_on, tmp_path, monkeypatch
):
    pytest.importorskip("cryptography")
    good, other = (write_certificate(tmp_path, name) for name in ("good", "other"))
    server = start_server(good)
    refused = pytest.raises(requests.exceptions.SSLError)
    try:
        url = server.url
        for _ in range(2):
            first, second = (TOOL.get(url, verify=good[0]) for _ in range(2))
            assert _connections(first, second) == 1
            with refused:
                TOOL.get(url.replace("localhost", "127.0.0.1"), verify=good[0])
            with refused:
                TOOL.get(url)
            assert TOOL.get(url, verify=False).ok
            with refused:
                TOOL.get(url)
            monkeypatch.setenv("REQUESTS_CA_BUNDLE", good[0])
            assert TOOL.get(url).ok
            monkeypatch.setenv("REQUESTS_CA_BUNDLE", other[0])
            with refused:
                TOOL.get(url)
            monkeypatch.delenv("REQUESTS_CA_BUNDLE")
        assert TOOL.get(url, verify=good[0], cert=good).ok
    finally:
        stop_server(server)


def test_urllib3_still_calls_the_two_methods_we_extend(switched_on, server):
    # They are not public. Without them idle connections and POSTs would go unnoticed.
    answer = TOOL.get(server.url, stream=True)
    connection = answer.raw.connection
    assert not hasattr(connection, "unused_since")
    assert answer.ok and answer.content  # read to its end, which puts it back
    assert connection.unused_since > 0
    TOOL.get(server.url)
    assert shared_http_session._SENDING.kept is True
