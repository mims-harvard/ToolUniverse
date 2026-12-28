"""Fetch an address given by the caller, but only from the public internet.

A tool that opens whatever URL it is given must not reach the machine it runs
on or the network behind it. ``get`` and ``head`` check the host before every
request, redirects included, and the address actually connected to. Whoever
runs ToolUniverse can allow private addresses for their own machine with
``TOOLUNIVERSE_ALLOW_PRIVATE_URLS=1``; no tool argument can.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import threading
from contextlib import contextmanager
from typing import Any, Iterator, Optional
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from requests.utils import get_environ_proxies, select_proxy
from urllib3.connection import HTTPConnection, HTTPSConnection
from urllib3.connectionpool import HTTPConnectionPool, HTTPSConnectionPool

ALLOW_PRIVATE_ENV = "TOOLUNIVERSE_ALLOW_PRIVATE_URLS"
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class PrivateAddressError(requests.exceptions.InvalidURL):
    """The address is not on the public internet."""


def failure_text(what: str, exc: Exception) -> str:
    """``"<what>: <exc>"``; a refused address gives its own reason alone."""
    return str(exc) if isinstance(exc, PrivateAddressError) else f"{what}: {exc}"


def private_urls_allowed() -> bool:
    return os.environ.get(ALLOW_PRIVATE_ENV, "").strip().lower() in ("1", "true", "yes")


def is_public_ip(address: str) -> bool:
    """True for an address reachable from the whole internet."""
    try:
        ip = ipaddress.ip_address(address.split("%", 1)[0])
    except ValueError:
        return False
    if ip.version == 6:
        inner = ip.ipv4_mapped or ip.sixtofour
        if inner is None and ip in _NAT64:
            inner = ipaddress.ip_address(int(ip) & 0xFFFFFFFF)
        if inner is not None:
            ip = inner
    return ip.is_global and not ip.is_multicast


def _refuse(host: Any) -> None:
    raise PrivateAddressError(
        f"{host} is not a public internet address, so it was not fetched. "
        f"To allow private addresses on your own machine, set {ALLOW_PRIVATE_ENV}=1."
    )


def _public_addresses(host: str, port: int) -> list:
    """Resolve *host*; raise if any of its addresses is not public."""
    found = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not private_urls_allowed():
        for record in found:
            if not is_public_ip(record[4][0]):
                _refuse(host)
    return found


def check_public_url(url: str) -> None:
    """Raise ``PrivateAddressError`` unless *url* is http(s) on a public host."""
    parts = urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise PrivateAddressError("The URL must start with http:// or https://")
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
        _public_addresses(parts.hostname, port)
    except PrivateAddressError:
        raise
    except (socket.gaierror, UnicodeError):
        # An unknown name reaches nothing; the request itself reports it.
        return
    except ValueError as exc:
        raise PrivateAddressError(f"Not a valid URL: {exc}") from exc


class _CheckedPeer:
    def _new_conn(self):
        sock = super()._new_conn()
        # The name may resolve differently from when it was checked.
        if not private_urls_allowed() and not is_public_ip(sock.getpeername()[0]):
            sock.close()
            _refuse(self.host)
        return sock


class _HTTPConnection(_CheckedPeer, HTTPConnection):
    pass


class _HTTPSConnection(_CheckedPeer, HTTPSConnection):
    pass


class _HTTPPool(HTTPConnectionPool):
    ConnectionCls = _HTTPConnection


class _HTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _HTTPSConnection


class PublicOnlyAdapter(HTTPAdapter):
    """Session adapter: ``requests`` calls ``send`` once for every redirect."""

    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {
            "http": _HTTPPool,
            "https": _HTTPSPool,
        }

    def send(self, request, *args, **kwargs):
        check_public_url(request.url)
        return super().send(request, *args, **kwargs)


def public_only(session: requests.Session) -> requests.Session:
    """Make *session* refuse every address that is not public."""
    session.mount("http://", PublicOnlyAdapter())
    session.mount("https://", PublicOnlyAdapter())
    return session


def get(url: str, **kwargs: Any) -> requests.Response:
    """``requests.get`` that refuses private addresses, also after a redirect."""
    with public_only(requests.Session()) as session:
        return session.get(url, **kwargs)


def head(url: str, **kwargs: Any) -> requests.Response:
    """``requests.head`` that refuses private addresses, also after a redirect."""
    kwargs.setdefault("allow_redirects", False)
    with public_only(requests.Session()) as session:
        return session.head(url, **kwargs)


def _relay(source: socket.socket, target: socket.socket) -> None:
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    finally:
        for sock in (source, target):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass


def _serve(client: socket.socket) -> None:
    """Handle one browser connection: CONNECT host:port, or GET http://host/..."""
    upstream: Optional[socket.socket] = None
    try:
        client.settimeout(60)
        head_bytes = b""
        while b"\r\n\r\n" not in head_bytes:
            data = client.recv(65536)
            if not data or len(head_bytes) > 262144:
                return
            head_bytes += data
        header, rest = head_bytes.split(b"\r\n\r\n", 1)
        lines = header.split(b"\r\n")
        method, target, version = lines[0].decode("latin-1").split(" ", 2)
        tunnel = method.upper() == "CONNECT"
        parts = urlsplit("//" + target if tunnel else target)
        port = parts.port or (443 if tunnel else 80)
        address = _public_addresses(parts.hostname or "", port)[0]
        upstream = socket.socket(address[0], address[1])
        upstream.settimeout(30)
        upstream.connect(address[4])
        upstream.settimeout(60)
        if tunnel:
            client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
            upstream.sendall(rest)
        else:
            path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
            kept = [
                line
                for line in lines[1:]
                if not line.lower().startswith((b"connection:", b"proxy-connection:"))
            ]
            first = f"{method} {path} {version}".encode("latin-1")
            upstream.sendall(
                b"\r\n".join([first, *kept, b"Connection: close", b"", b""]) + rest
            )
        back = threading.Thread(target=_relay, args=(upstream, client), daemon=True)
        back.start()
        _relay(client, upstream)
        back.join(60)
    except (OSError, ValueError):
        try:
            client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
        except OSError:
            pass
    finally:
        client.close()
        if upstream is not None:
            upstream.close()


@contextmanager
def browser_proxy(url: str) -> Iterator[Optional[dict]]:
    """Playwright ``proxy`` setting through which a browser reaches public hosts only.

    A browser follows redirects, scripts and frames by itself, so checking the
    first address is not enough. ``None`` when private addresses are allowed or
    the environment already names a proxy.
    """
    if private_urls_allowed() or select_proxy(url, get_environ_proxies(url)):
        yield None
        return
    listener = socket.create_server(("127.0.0.1", 0))

    def accept() -> None:
        while True:
            try:
                client, _ = listener.accept()
            except OSError:
                return
            threading.Thread(target=_serve, args=(client,), daemon=True).start()

    threading.Thread(target=accept, daemon=True).start()
    try:
        yield {
            "server": f"http://127.0.0.1:{listener.getsockname()[1]}",
            "bypass": "<-loopback>",
        }
    finally:
        # shutdown() wakes the thread that waits in accept().
        try:
            listener.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        listener.close()
