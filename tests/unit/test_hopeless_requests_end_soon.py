"""A service that is gone must not cost three full time limits.

``timeout=30`` used to be the limit for connecting as well, tried three times:
14 calls in the sweep of 2026-12-24 took 92 s each to say that nobody answered.
Invalid URLs and refused certificates were tried three times too.

Everything here talks to sockets of this process. The tests count attempts and
read the limits in the messages; none depends on how fast the machine is.
"""

import datetime
import ipaddress
import socket
import ssl
import threading
import time

import pytest
import requests

from tooluniverse import graphql_tool, http_utils
from tooluniverse.http_utils import request_with_retry

pytestmark = pytest.mark.unit


class _CountingSession(requests.Session):
    def __init__(self):
        super().__init__()
        self.trust_env = False
        self.timeouts = []

    def request(self, *args, **kwargs):
        self.timeouts.append(kwargs.get("timeout"))
        return super().request(*args, **kwargs)


def _failure(url, expected, session=None, **kwargs):
    session = session or _CountingSession()
    with pytest.raises(expected) as raised:
        request_with_retry(session, "GET", url, backoff_seconds=0.001, **kwargs)
    return len(session.timeouts), raised.value


@pytest.fixture
def serve():
    """Start a server that hands each connection to a function; give its port."""
    listeners = []

    def start(handle):
        listener = socket.create_server(("127.0.0.1", 0))
        listeners.append(listener)

        def loop():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                try:
                    handle(connection)
                except OSError:
                    pass
                finally:
                    connection.close()

        threading.Thread(target=loop, daemon=True).start()
        return listener.getsockname()[1]

    yield start
    for listener in listeners:
        listener.close()


@pytest.fixture
def silent_port():
    """A port whose queue is full: the kernel ignores further connections."""
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(0)
    waiting = []
    for _ in range(8):
        client = socket.socket()
        client.settimeout(0.3)
        waiting.append(client)
        try:
            client.connect(listener.getsockname())
        except TimeoutError:
            break
    else:
        pytest.skip("this system accepts connections beyond the queue")
    yield listener.getsockname()[1]
    for client in waiting:
        client.close()
    listener.close()


@pytest.fixture
def closed_port():
    """A port that is bound but not listening, so it refuses connections."""
    with socket.socket() as holder:
        holder.bind(("127.0.0.1", 0))
        yield holder.getsockname()[1]


def test_no_connection_is_given_up_after_the_connect_limit(silent_port, monkeypatch):
    monkeypatch.setattr(http_utils, "CONNECT_TIMEOUT_S", 0.3, raising=False)
    attempts, error = _failure(
        f"http://127.0.0.1:{silent_port}/x",
        requests.exceptions.ConnectTimeout,
        timeout=2,
    )
    assert attempts == 2
    assert "connect timeout=0.3" in str(error)
    assert "2 attempts over" in str(error)


def test_a_slow_answer_still_gets_the_whole_limit(serve, monkeypatch):
    monkeypatch.setattr(http_utils, "CONNECT_TIMEOUT_S", 0.5, raising=False)

    def slowly(connection):
        connection.recv(65536)
        time.sleep(1.0)
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    session = _CountingSession()
    response = request_with_retry(
        session, "GET", f"http://127.0.0.1:{serve(slowly)}/x", timeout=60
    )
    assert response.text == "ok"
    assert session.timeouts == [(0.5, 60)]


def test_a_slow_upload_is_not_cut_by_the_connect_limit(serve, monkeypatch):
    """The socket keeps the connect limit until the whole body is sent."""
    monkeypatch.setattr(http_utils, "CONNECT_TIMEOUT_S", 0.5, raising=False)
    body = b"x" * 20_000_000

    def read_late(connection):
        time.sleep(1.0)
        missing = len(body)
        while missing > 0:
            missing -= len(connection.recv(1 << 20)) or missing
        connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nok")

    response = request_with_retry(
        _CountingSession(),
        "POST",
        f"http://127.0.0.1:{serve(read_late)}/x",
        data=body,
        timeout=60,
        max_attempts=1,
    )
    assert response.text == "ok"


@pytest.mark.parametrize("given", [5, (3, 60), (45, 60), None])
def test_a_short_limit_or_a_pair_is_the_callers_own(given, closed_port):
    session = _CountingSession()
    _failure(
        f"http://127.0.0.1:{closed_port}/x",
        requests.exceptions.ConnectionError,
        session=session,
        timeout=given,
    )
    assert set(session.timeouts) == {given}


@pytest.mark.parametrize("url", ["https://", "no-scheme/x", "gopher://example.org/"])
def test_a_url_that_cannot_be_sent_is_tried_once(url):
    attempts, _ = _failure(url, ValueError)
    assert attempts == 1


def test_an_unknown_host_is_tried_twice(monkeypatch):
    def unknown(*_args, **_kwargs):
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(socket, "getaddrinfo", unknown)
    attempts, error = _failure(
        "http://no-such-host.invalid/x", requests.exceptions.ConnectionError
    )
    assert attempts == 2
    assert "no-such-host.invalid" in str(error)


def test_a_refused_connection_is_tried_twice(closed_port):
    attempts, _ = _failure(
        f"http://127.0.0.1:{closed_port}/x", requests.exceptions.ConnectionError
    )
    assert attempts == 2


def test_one_attempt_stays_one_attempt(closed_port):
    attempts, _ = _failure(
        f"http://127.0.0.1:{closed_port}/x",
        requests.exceptions.ConnectionError,
        max_attempts=1,
    )
    assert attempts == 1


def test_a_proxy_that_cannot_reach_the_service_is_tried_twice(serve):
    def refuse(connection):
        connection.recv(65536)
        connection.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")

    session = _CountingSession()
    session.proxies = {"https": f"http://127.0.0.1:{serve(refuse)}"}
    attempts, _ = _failure(
        "https://service.invalid/x", requests.exceptions.ProxyError, session=session
    )
    assert attempts == 2


def test_a_dropped_connection_keeps_all_attempts(serve):
    """The service was there, so this is the kind of failure that passes."""
    port = serve(lambda connection: connection.recv(65536))
    attempts, _ = _failure(
        f"http://127.0.0.1:{port}/x", requests.exceptions.ConnectionError
    )
    assert attempts == 3


def test_redirects_in_a_circle_are_followed_once(serve):
    def again(connection):
        connection.recv(65536)
        connection.sendall(
            b"HTTP/1.1 302 Found\r\nLocation: /x\r\n"
            b"Content-Length: 0\r\nConnection: close\r\n\r\n"
        )

    attempts, _ = _failure(
        f"http://127.0.0.1:{serve(again)}/x", requests.exceptions.TooManyRedirects
    )
    assert attempts == 1


def test_a_refused_certificate_is_tried_once(serve, tmp_path):
    x509 = pytest.importorskip("cryptography.x509")
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.datetime.now(datetime.timezone.utc)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(pem)

    port = serve(
        lambda connection: context.wrap_socket(connection, server_side=True).close()
    )
    attempts, error = _failure(
        f"https://127.0.0.1:{port}/x", requests.exceptions.SSLError
    )
    assert attempts == 1
    assert "certificate" in str(error).lower()


def test_a_broken_handshake_keeps_all_attempts(serve):
    """Only a refused certificate is final; a cut handshake can pass."""
    port = serve(lambda connection: connection.recv(65536))
    attempts, _ = _failure(
        f"https://127.0.0.1:{port}/x", requests.exceptions.ConnectionError
    )
    assert attempts == 3


def test_a_graphql_query_gives_up_connecting_first(silent_port, monkeypatch):
    monkeypatch.setattr(http_utils, "CONNECT_TIMEOUT_S", 0.3, raising=False)
    with pytest.raises(requests.exceptions.ConnectTimeout, match="timeout=0.3"):
        graphql_tool.execute_query(f"http://127.0.0.1:{silent_port}/graphql", "{a}")
