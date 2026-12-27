"""Line-delimited JSON over a Unix stream socket.

The transport between a remote tool's MCP server (light, CPU-only, one per
provider) and its resident model worker (heavy, holds the GPU). Both live on
the same host: the worker is what keeps model weights on the device between
requests, which is the whole point of the split. A Unix socket rather than a
TCP port because the worker is never addressable from outside the machine --
``tu remote share`` publishes the MCP server, never this.

Framing is one JSON object per line, UTF-8, no embedded newlines (``json.dumps``
escapes them). A request carries ``op``; a reply carries ``ok`` plus either the
operation's own fields or ``error`` and ``reason``. ``reason`` is one
blank-free token so callers can branch on it without parsing prose.
"""

from __future__ import annotations

import json
import os
import socket
import stat
from contextlib import suppress
from typing import Any, Dict

# Operations every resident worker answers, whatever model it holds.
OP_PING = "ping"  # -> {"ok": True, "model": <slug>, "ready": bool, "uptime_s": float}
OP_SHUTDOWN = "shutdown"  # -> {"ok": True}; the worker exits after replying
OP_PREDICT = "predict"  # model-specific payload; -> {"ok": ..., "result": {...}}

CONNECT_TIMEOUT_S = 10.0
# A cold model build is minutes, an inference tens of seconds; the caller sets
# its own deadline per request and this is only the socket's backstop.
DEFAULT_REQUEST_TIMEOUT_S = 3600.0


class ProtocolError(RuntimeError):
    """The peer closed mid-message, or sent something that is not one JSON line."""


class SocketFolderError(ProtocolError):
    """The folder of the sockets is not this user's, so nothing in it is trusted."""


def socket_path(slug: str, runtime_dir: str | None = None) -> str:
    """The worker socket for ``slug``.

    Under ``XDG_RUNTIME_DIR`` when the session has one (tmpfs, 0700, cleaned on
    logout), else a per-uid directory under the temp dir. Not the user's cache
    folder: a socket's path may hold about 100 characters only, and home folders
    are often on a network drive. Whoever owns the directory decides who answers
    on the socket, so one that is not this user's is refused.
    """
    root, variable = runtime_dir or os.environ.get("XDG_RUNTIME_DIR"), "XDG_RUNTIME_DIR"
    if not root:
        root, variable = os.environ.get("TMPDIR") or "/tmp", "TMPDIR"
        root = os.path.join(root, f"tooluniverse-remote-uid{os.getuid()}")
        _own_directory(root, variable)
    root = os.path.join(root, "tooluniverse-remote")
    _own_directory(root, variable)
    return os.path.join(root, f"{slug}.sock")


def _own_directory(path: str, variable: str) -> None:
    """Make ``path`` a directory that only this user can use, or raise.

    ``variable`` is the one that ``path`` comes from, for the error message.

    Kept here and not in ``tooluniverse.utils``: workers load this file by path
    in environments without ToolUniverse's dependencies.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with suppress(FileExistsError):
        os.mkdir(path, 0o700)
    found = os.lstat(path)
    if not stat.S_ISDIR(found.st_mode) or found.st_uid != os.getuid():
        raise SocketFolderError(
            f"{path} belongs to another user or is not a directory; set {variable} "
            "to a directory of your own"
        )
    if found.st_mode & 0o077:
        os.chmod(path, 0o700)
    # Where everybody can rename it (no sticky bit), it can be replaced at any time.
    above = os.path.dirname(os.path.realpath(path))
    while True:
        mode = os.stat(above).st_mode
        if mode & stat.S_IWOTH and not mode & stat.S_ISVTX:
            raise SocketFolderError(
                f"everybody can replace files in {above}; set {variable} to a "
                "directory of your own"
            )
        if above == os.path.dirname(above):
            return
        above = os.path.dirname(above)


def send_line(sock: socket.socket, payload: Dict[str, Any]) -> None:
    sock.sendall((json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8"))


def recv_line(sock: socket.socket, buf: bytearray) -> Dict[str, Any]:
    """One JSON object from ``sock``; ``buf`` carries bytes read past its newline."""
    while b"\n" not in buf:
        chunk = sock.recv(65536)
        if not chunk:
            raise ProtocolError("peer closed the connection mid-message")
        buf.extend(chunk)
    line, _, rest = bytes(buf).partition(b"\n")
    buf.clear()
    buf.extend(rest)
    try:
        return json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError(f"peer sent a line that is not JSON: {exc}") from exc
