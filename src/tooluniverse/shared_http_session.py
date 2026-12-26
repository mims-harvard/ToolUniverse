"""Identity-free HTTP connection pooling for REST tools.

Each tool instance keeps its own ``requests.Session`` so headers, cookies, auth handlers, and
other mutable identity state remain isolated. Sessions mount one process-wide transport adapter,
which contains only urllib3 connection pools and can therefore reuse TCP/TLS connections without
carrying request credentials between tenants.
"""

from __future__ import annotations

import atexit
import os
import ssl
import threading

import requests
from requests.adapters import HTTPAdapter
from urllib3 import connection as urllib3_connection
from urllib3.connectionpool import HTTPConnectionPool
from urllib3.connectionpool import HTTPSConnectionPool as _HTTPSConnectionPool
from urllib3.util import ssl_ as urllib3_ssl


def _positive_int_env(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except ValueError:
        return default
    return value if value > 0 else default


# Certificate file -> (what it looked like when it was read, the TLS context that holds it).
_CONTEXTS: dict = {}
_CONTEXTS_LOCK = threading.Lock()


def _context_trusting(path: str) -> ssl.SSLContext:
    """The TLS context urllib3 would build for this certificate file, read once per version of it."""

    found = os.stat(path)
    version = (
        found.st_mtime_ns,
        found.st_size,
        found.st_ino,
        # A new context also takes these from the process.
        os.environ.get("SSLKEYLOGFILE"),
        ssl.SSLContext,
    )
    with _CONTEXTS_LOCK:
        known = _CONTEXTS.get(path)
        if known is None or known[0] != version:
            # Not ssl.create_default_context(): its handshake differs from the one of requests.
            context = urllib3_ssl.create_urllib3_context(cert_reqs=ssl.CERT_REQUIRED)
            context.load_verify_locations(path)
            if len(_CONTEXTS) >= 8:  # someone writes a new file for every call
                _CONTEXTS.clear()
            known = _CONTEXTS[path] = (version, context)
        return known[1]


def _can_share_context(connection) -> bool:
    """Whether checking the server against one certificate file is all this connection asks for.

    urllib3 writes a connection's other wishes into its context, so a shared one must not be
    given to a connection that has any. The certificate of an https:// proxy is checked against
    ``ca_certs``, which therefore has to stay.
    """

    def has(name):
        return getattr(connection, name, None) is not None

    proxy = getattr(connection, "proxy", None)
    return (
        bool(connection.ca_certs)
        and urllib3_ssl.resolve_cert_reqs(connection.cert_reqs) == ssl.CERT_REQUIRED
        and getattr(proxy, "scheme", None) != "https"
        and not urllib3_ssl.IS_PYOPENSSL
        and not any(
            has(name)
            for name in (
                "ssl_context",
                "cert_file",
                "key_file",
                "ca_cert_dir",
                "ca_cert_data",
                "assert_hostname",
                "assert_fingerprint",
                "ssl_version",
                "ssl_minimum_version",
                "ssl_maximum_version",
            )
        )
    )


# These two keep the names of the classes they extend, which appear in error messages.
class HTTPSConnection(urllib3_connection.HTTPSConnection):
    """Reads the certificate list only if no other connection has: a copy takes 0.7 MB."""

    def connect(self) -> None:
        if not _can_share_context(self):
            return super().connect()
        path = self.ca_certs
        try:
            context = _context_trusting(path)
        except OSError:
            return super().connect()  # reports the unreadable file as it always did
        self.ssl_context, self.ca_certs = context, None
        try:
            return super().connect()
        finally:
            self.ssl_context, self.ca_certs = None, path


class HTTPSConnectionPool(_HTTPSConnectionPool):
    @property
    def ConnectionCls(self):
        # Another library may have put its own class in place (HTTP/2, recorders for tests).
        current = _HTTPSConnectionPool.ConnectionCls
        if current is urllib3_connection.HTTPSConnection:
            return HTTPSConnection
        return current


_POOL_CLASSES = {"http": HTTPConnectionPool, "https": HTTPSConnectionPool}


class _SharedPoolAdapter(HTTPAdapter):
    """HTTP transport shared by identity-isolated sessions."""

    def __init__(self) -> None:
        self._proxy_lock = threading.Lock()
        super().__init__(
            pool_connections=_positive_int_env(
                "TOOLUNIVERSE_HTTP_POOL_CONNECTIONS", 64
            ),
            pool_maxsize=_positive_int_env("TOOLUNIVERSE_HTTP_POOL_MAXSIZE", 64),
            max_retries=0,
            pool_block=False,
        )

    def init_poolmanager(self, *args, **kwargs) -> None:
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = _POOL_CLASSES

    def proxy_manager_for(self, proxy, **proxy_kwargs):
        # HTTPAdapter lazily mutates proxy_manager. Protect that small piece when the adapter is
        # mounted by sessions used from multiple worker threads.
        with self._proxy_lock:
            manager = super().proxy_manager_for(proxy, **proxy_kwargs)
            if not proxy.lower().startswith("socks"):  # those have pools of their own
                manager.pool_classes_by_scheme = _POOL_CLASSES
            return manager

    def close(self) -> None:
        # A short-lived session must not close the process-wide pools used by other tenants.
        return None

    def shutdown(self) -> None:
        """Close shared pools once at process shutdown."""

        super().close()

    def start_empty(self) -> None:
        """Forget every pool, and the locks, which other threads may have held during a fork."""

        global _CONTEXTS_LOCK
        _CONTEXTS_LOCK = threading.Lock()
        self._proxy_lock = threading.Lock()
        self.proxy_manager = {}
        self.init_poolmanager(
            self._pool_connections, self._pool_maxsize, block=self._pool_block
        )


_SHARED_POOL_ADAPTER = _SharedPoolAdapter()
if hasattr(os, "register_at_fork"):  # not on Windows, which cannot fork
    # A forked child inherits the open connections. Were it to use one, it and its parent (or
    # two children) would write on the same connection, and each could read the answer to the
    # other's question. Forgetting them closes only the child's copies.
    os.register_at_fork(after_in_child=_SHARED_POOL_ADAPTER.start_empty)
atexit.register(_SHARED_POOL_ADAPTER.shutdown)


def create_shared_pool_session() -> requests.Session:
    """Create an identity-isolated Session backed by shared connection pools."""

    session = requests.Session()
    session.mount("http://", _SHARED_POOL_ADAPTER)
    session.mount("https://", _SHARED_POOL_ADAPTER)
    return session
