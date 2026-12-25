"""Connections of the shared pool read the list of trusted certificates once, and check as before."""

import os
import socket
import threading
from pathlib import Path

import pytest
import requests

from tests.helpers.local_servers import start_server, stop_server, write_certificate
from tooluniverse.shared_http_session import create_shared_pool_session

pytest.importorskip("cryptography")
pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def no_settings_from_outside(monkeypatch):
    for name in list(os.environ):
        if name.lower().endswith("_proxy") or name.endswith("_CA_BUNDLE"):
            monkeypatch.delenv(name)


@pytest.fixture
def certificate(tmp_path):
    return write_certificate(tmp_path, "good")


@pytest.fixture
def servers(certificate):
    running = [start_server(certificate) for _ in range(2)]
    yield running
    for server in running:
        stop_server(server)


@pytest.fixture
def session():
    return create_shared_pool_session()


def _context(session, url, **options):
    with session.get(url, stream=True, timeout=20, **options) as response:
        return response.raw.connection.sock.context


# urllib3 1.26 compares the host name itself.
_REFUSED = "CERTIFICATE_VERIFY_FAILED|doesn't match"


def _refused(session, url, **options):
    with pytest.raises(requests.exceptions.SSLError, match=_REFUSED):
        session.get(url, timeout=20, **options)


def test_connections_to_two_hosts_share_one_list(servers, session, certificate):
    first, second = (_context(session, s.url, verify=certificate[0]) for s in servers)
    assert first is second


def test_environment_variable_with_a_certificate_file(
    servers, session, certificate, tmp_path, monkeypatch
):
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", certificate[0])
    assert _context(session, servers[0].url) is _context(session, servers[1].url)
    other = write_certificate(tmp_path, "other")
    monkeypatch.setenv("REQUESTS_CA_BUNDLE", other[0])
    _refused(session, servers[0].url)


def test_wrong_name_and_unknown_certificate_are_refused_in_any_order(
    servers, session, certificate, tmp_path
):
    url = servers[0].url
    wrong_name = url.replace("localhost", "127.0.0.1")
    other = write_certificate(tmp_path, "other")[0]
    for _ in range(2):
        assert session.get(url, verify=certificate[0], timeout=20).ok
        _refused(session, wrong_name, verify=certificate[0])
        _refused(session, url, verify=other)
        _refused(session, url)
        # An unchecked call must not relax the ones after it.
        assert session.get(url, verify=False, timeout=20).ok
        assert session.get(wrong_name, verify=False, timeout=20).ok


def test_unchecked_calls_and_client_certificates_get_a_context_of_their_own(
    servers, session, certificate
):
    url, trusted = servers[0].url, certificate[0]
    shared = _context(session, url, verify=trusted)
    assert _context(session, url, verify=False) is not shared
    assert _context(session, url, verify=trusted, cert=certificate) is not shared
    assert shared.verify_mode.name == "CERT_REQUIRED"


def test_a_changed_certificate_file_is_read_again(
    servers, session, certificate, tmp_path
):
    trusted = tmp_path / "trusted.pem"
    good = Path(certificate[0]).read_text()
    other = Path(write_certificate(tmp_path, "other")[0]).read_text()
    trusted.write_text(good)
    assert session.get(servers[0].url, verify=str(trusted), timeout=20).ok
    trusted.write_text(other + "\n")
    _refused(session, servers[1].url, verify=str(trusted))
    trusted.write_text(good + "\n\n")
    assert session.get(servers[1].url, verify=str(trusted), timeout=20).ok


def test_unusable_certificate_files_fail_as_with_plain_requests(
    servers, session, tmp_path
):
    empty = tmp_path / "empty.pem"
    empty.write_text("nothing here")
    for path in (str(empty), str(tmp_path / "missing.pem")):
        seen = []
        for get in (requests.get, session.get):
            with pytest.raises(OSError) as error:
                get(servers[0].url, verify=path, timeout=20)
            seen.append(type(error.value))
        assert seen[0] is seen[1]


def test_certificate_of_an_https_proxy_is_checked_against_the_same_file(
    session, certificate, tmp_path
):
    proxy = start_server(certificate)
    proxies = {"https": proxy.url}
    try:
        # Its refusal to connect can only be read once its certificate was accepted.
        with pytest.raises(requests.exceptions.ProxyError, match="403"):
            session.get(
                "https://localhost:1/",
                proxies=proxies,
                verify=certificate[0],
                timeout=20,
            )
        other = write_certificate(tmp_path, "other")[0]
        with pytest.raises(
            requests.exceptions.RequestException, match="CERTIFICATE_VERIFY"
        ):
            session.get(
                "https://localhost:1/", proxies=proxies, verify=other, timeout=20
            )
        assert len(proxy.seen) == 1
    finally:
        stop_server(proxy)


def _first_message(get, verify):
    """Ciphers and extensions that the client offers, without the random parts."""
    received = []
    with socket.create_server(("127.0.0.1", 0)) as listener:

        def accept():
            connection, _ = listener.accept()
            with connection:
                received.append(connection.recv(65536))

        thread = threading.Thread(target=accept, daemon=True)
        thread.start()
        with pytest.raises(requests.exceptions.RequestException):
            get(
                f"https://localhost:{listener.getsockname()[1]}/",
                verify=verify,
                timeout=20,
            )
        thread.join(20)
    data = received[0]
    at = 5 + 4 + 2 + 32  # record, handshake header, version, random
    at += 1 + data[at]  # session
    size = int.from_bytes(data[at : at + 2], "big")
    ciphers = data[at + 2 : at + 2 + size]
    at += 2 + size
    at += 1 + data[at]  # compression
    end = at + 2 + int.from_bytes(data[at : at + 2], "big")
    at += 2
    extensions = []
    while at < end:
        kind = int.from_bytes(data[at : at + 2], "big")
        size = int.from_bytes(data[at + 2 : at + 4], "big")
        content = data[at + 4 : at + 4 + size]
        extensions.append((kind, size if kind == 51 else content))  # 51: random keys
        at += 4 + size
    return ciphers, extensions


def test_the_handshake_is_the_one_of_plain_requests(session, certificate):
    # Services tell programs apart by it, so a different one could be turned away.
    plain = _first_message(requests.get, certificate[0])
    assert _first_message(session.get, certificate[0]) == plain
