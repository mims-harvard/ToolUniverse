"""Identity-free HTTP connection pooling for REST tools.

Each tool instance keeps its own ``requests.Session`` so headers, cookies, auth handlers, and
other mutable identity state remain isolated. Sessions mount one process-wide transport adapter,
which contains only urllib3 connection pools and can therefore reuse TCP/TLS connections without
carrying request credentials between tenants.

With ``TOOLUNIVERSE_HTTP_REUSE_CONNECTIONS=true`` the ``requests.get``-style calls made by
ToolUniverse's own modules use the same pool (see :func:`reuse_connections_if_asked`).
"""

from __future__ import annotations

import atexit
import functools
import os
import ssl
import sys
import threading
import time

import requests
from requests import sessions
from requests.adapters import BaseAdapter, HTTPAdapter
from requests.auth import HTTPBasicAuth
from urllib3 import connection as urllib3_connection
from urllib3.connectionpool import HTTPConnectionPool as _HTTPConnectionPool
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


# These keep the names of the classes they extend, which appear in error messages.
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


class _Sending(threading.local):
    """What the send going on in this thread asks of its connection, and which kind it got."""

    max_idle = (
        None  # seconds a connection may have been unused; 0: a new one; None: any
    )
    kept = False  # whether it got one that was open already


_SENDING = _Sending()


class _NotesIdleTime:
    """Extends two methods of urllib3's pools: a connection is put back, and taken out."""

    def _put_conn(self, conn) -> None:
        if conn is not None:
            # Wall clock: the monotonic one stops while a laptop sleeps.
            conn.unused_since = time.time()
        super()._put_conn(conn)

    def _get_conn(self, *args, **kwargs):
        conn = super()._get_conn(*args, **kwargs)
        is_open = getattr(conn, "sock", None) is not None
        if is_open and _SENDING.max_idle is not None:
            idle = time.time() - getattr(conn, "unused_since", 0)
            if not 0 <= idle < _SENDING.max_idle:
                conn.close()  # it connects again when used
                is_open = False
        _SENDING.kept = is_open
        return conn


class HTTPConnectionPool(_NotesIdleTime, _HTTPConnectionPool):
    pass


class HTTPSConnectionPool(_NotesIdleTime, _HTTPSConnectionPool):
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
            if not proxy.lower().startswith("socks"):
                manager.pool_classes_by_scheme = _POOL_CLASSES
            elif not getattr(manager, "notes_idle_time", False):
                # Those have classes of their own, which must note the idle time as well.
                manager.notes_idle_time = True
                manager.pool_classes_by_scheme = {
                    scheme: type(cls.__name__, (_NotesIdleTime, cls), {})
                    for scheme, cls in manager.pool_classes_by_scheme.items()
                }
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


# ---------------------------------------------------------------------------
# requests.get and its relatives, called by ToolUniverse's own modules
# ---------------------------------------------------------------------------

# A router, or a laptop that slept, can drop an unused connection without a sign, and the next
# request on it would wait out its time-out. The longer unused, the likelier.
_MAX_IDLE_SECONDS = 30.0


def _was_dropped(error: BaseException) -> bool:
    """Whether the server had closed the connection, as opposed to answering badly or late."""

    for _ in range(
        6
    ):  # requests, urllib3 and http.client each wrap the error of the next
        if isinstance(
            error, (ConnectionError, ssl.SSLEOFError, ssl.SSLZeroReturnError)
        ):
            return True
        inner = getattr(error, "reason", None)
        if not isinstance(inner, BaseException):
            inner = error.args[-1] if error.args else None
        if not isinstance(inner, BaseException):
            return False
        error = inner
    return False


class _OneCallAdapter(BaseAdapter):
    """Sends for the Session of a single call, on connections of the shared pool."""

    def send(self, request, **kwargs):
        # Only a lookup can be sent again if the server closes the connection at the moment it
        # goes out. Anything else may start a job, so it gets a new connection, as it always did.
        lookup = request.method in ("GET", "HEAD") and not request.body
        try:
            return self._send(_MAX_IDLE_SECONDS if lookup else 0, request, kwargs)
        except requests.exceptions.ConnectionError as error:
            if not (lookup and _SENDING.kept and _was_dropped(error)):
                raise
        return self._send(0, request, kwargs)

    @staticmethod
    def _send(max_idle, request, kwargs):
        before = _SENDING.max_idle
        _SENDING.max_idle, _SENDING.kept = max_idle, False
        try:
            return _SHARED_POOL_ADAPTER.send(request, **kwargs)
        finally:
            _SENDING.max_idle = before

    def close(self) -> None:
        return None


_ONE_CALL_ADAPTER = _OneCallAdapter()


def _pool_suits(options: dict) -> bool:
    """Whether a kept connection carries nothing over from this call to the next.

    Client certificates, and logins such as NTLM, belong to the connection itself. Unchecked
    connections are left alone as well.
    """

    verify, auth = options.get("verify"), options.get("auth")
    return (
        (verify is None or bool(verify))
        and not options.get("cert")
        and (auth is None or isinstance(auth, (tuple, HTTPBasicAuth)))
    )


def _called_by_tooluniverse(frame) -> bool:
    while frame is not None and frame.f_globals.get("__name__") == "requests.api":
        frame = frame.f_back  # requests.get and the like
    name = frame.f_globals.get("__name__") if frame is not None else None
    return isinstance(name, str) and name.split(".", 1)[0] == "tooluniverse"


def _reusing(original):
    """*original* (``requests.request``), with kept connections for ToolUniverse's modules."""

    @functools.wraps(original)
    def request(method, url, **kwargs):
        if not (_called_by_tooluniverse(sys._getframe(1)) and _pool_suits(kwargs)):
            return original(method, url, **kwargs)
        # A Session for this call alone, as in requests itself: cookies, logins, headers and the
        # settings read from the environment end with it.
        with sessions.Session() as session:
            session.mount("https://", _ONE_CALL_ADAPTER)
            session.mount("http://", _ONE_CALL_ADAPTER)
            return session.request(method=method, url=url, **kwargs)

    request._tooluniverse_original = original
    return request


def reuse_connections_if_asked() -> None:
    """Let ``requests.get`` etc. keep connections if the environment asks for it.

    ``requests.get`` opens a connection for each call and closes it again, which takes most of
    the time of a short lookup. This replaces ``requests.request`` in the whole process, but
    calls from anywhere outside the ``tooluniverse`` package go to the original.
    """

    asked = os.getenv("TOOLUNIVERSE_HTTP_REUSE_CONNECTIONS", "false").strip().lower()
    if asked not in ("true", "1", "yes"):
        return
    original = requests.api.request
    if hasattr(original, "_tooluniverse_original"):
        return
    requests.api.request = _reusing(original)
    if requests.request is original:
        requests.request = requests.api.request
