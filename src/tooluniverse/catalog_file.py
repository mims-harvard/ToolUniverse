"""The packaged tool configs of this install, parsed and packed, in one file.

Loading the tools reads several hundred JSON files that change only when the package
does. The first load writes what it made of them to one file in the cache folder;
later loads take the records from there and leave the nested values in the file,
mapped into memory: shared between processes and read when somebody asks for them.
Only a file on a local disk under Linux is mapped; elsewhere it is read as a whole.

The file is only ever a copy. Each category carries the size and time stamp of its
JSON file and a checksum of its own part, and one that does not match is read from
JSON as if there were no prepared file. Nothing here raises or logs a problem.

Layout: ``_HEADER``, one block per category, index. A block is the marshalled list of
records, in which a packed value is the tuple ``(start,)``, followed by those values.
"""

import hashlib
import marshal
import mmap
import os
import struct
import sys
import tempfile
import time
import zlib
from functools import lru_cache
from typing import Any, Dict, List, Optional, Tuple

from .default_config import default_tool_files
from .tool_record import ToolRecord, _Bytes, _Mapped, _Packed
from .utils import get_user_cache_dir

_PACKAGE = os.path.dirname(os.path.abspath(__file__))
_DATA = os.path.join(_PACKAGE, "data", "")
_MAGIC = b"TUCATLG1"
# Magic, length of the whole file, start of the index, checksum of the index.
_HEADER = struct.Struct("<8sQQI")
# The modules that turn a parsed JSON file into records.
_MAKERS = ("execute_function", "tool_defaults", "tool_record", "catalog_file", "utils")
_KEEP_SECONDS = 30 * 24 * 3600


def _switched_off() -> bool:
    value = os.getenv("TOOLUNIVERSE_DISABLE_CATALOG_FILE", "")
    return value.strip().lower() in ("1", "true", "yes", "on")


@lru_cache(maxsize=1)
def _code_digest() -> str:
    digest = hashlib.blake2b(digest_size=16)
    for name in _MAKERS:
        with open(os.path.join(_PACKAGE, name + ".py"), "rb") as file:
            digest.update(file.read())
    return digest.hexdigest()


def _key() -> Tuple[Any, ...]:
    """Everything besides the JSON files that decides what the records look like."""
    from . import __version__
    from .tool_defaults import TOOL_DEFAULTS

    return (
        __version__,
        sys.version,
        marshal.version,
        _PACKAGE,
        _code_digest(),
        repr(TOOL_DEFAULTS),
    )


def _path() -> str:
    """One name per package folder and Python, so that installs do not take turns."""
    name = hashlib.blake2b(
        f"{_PACKAGE}\0{sys.version}".encode("utf-8", "surrogatepass"), digest_size=8
    ).hexdigest()
    path = os.path.join(get_user_cache_dir(), "discovery", f"catalog_{name}.bin")
    if not os.path.isabs(path):
        raise OSError("no home folder")
    return path


# File systems of this machine alone. In a home folder shared by several machines, one
# of them can replace the file while another has it mapped, which would end that process.
_LOCAL = frozenset("ext2 ext3 ext4 xfs btrfs f2fs zfs tmpfs overlay squashfs".split())


def _is_local(file: Any) -> bool:
    """Whether the file is known to be on a file system that only this machine uses."""
    try:
        device = os.fstat(file.fileno()).st_dev
        wanted = f"{os.major(device)}:{os.minor(device)}"
        with open("/proc/self/mountinfo", encoding="utf-8", errors="replace") as mounts:
            for line in mounts:
                mount, _, system = line.partition(" - ")
                if mount.split()[2] == wanted:
                    return system.split()[0] in _LOCAL
    except (OSError, IndexError, AttributeError):  # not Linux
        pass
    return False


def _contents(path: str) -> memoryview:
    with open(path, "rb") as file:
        if hasattr(os, "getuid"):
            # In a shared cache folder, take tool configs from nobody else.
            if os.fstat(file.fileno()).st_uid not in (0, os.getuid()):
                raise OSError("written by another user")
        if _is_local(file):
            try:
                return memoryview(mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ))
            except OSError:
                pass  # a file system that cannot map files
        return memoryview(file.read())


class CatalogFile:
    """The prepared file during one load: ``read`` or ``add`` each category, ``save``."""

    def __init__(self, files: Dict[str, str]) -> None:
        self._files = files
        self._stamps: Dict[str, Tuple[str, int, int]] = {}
        self._added: Dict[str, List[Any]] = {}
        self._all = memoryview(b"")
        # category -> (stamp, start, length of the records, whole length, checksum)
        self._index: Dict[str, Any] = {}
        self._usable = False
        if _switched_off():
            return
        try:
            self._target = _path()
            self._made_by = _key()
            self._usable = True
            found = _contents(self._target)
            magic, length, start, checksum = _HEADER.unpack_from(found)
            if magic != _MAGIC or length != len(found):
                return
            if zlib.crc32(found[start:]) != checksum:
                return
            made_by, index = marshal.loads(found[start:])
            if made_by == self._made_by:
                self._all, self._index = found, index
        except Exception:
            pass

    def read(self, category: str) -> Optional[List[Any]]:
        """The records of a category, or None if its JSON file has to be read."""
        path = self._files.get(category)
        if (
            not self._usable
            or not isinstance(path, str)
            or not path.startswith(_DATA)
            or default_tool_files.get(category) != path
        ):
            return None
        try:
            stat = os.stat(path)
            # Whole seconds, because archives and container images keep no more.
            stamp = (path, stat.st_size, int(stat.st_mtime))
            # A file that is this new could change again within the same second.
            if stat.st_mtime < time.time() - 2:
                self._stamps[category] = stamp
            entry = self._index.get(category)
            if entry is None or entry[0] != stamp:
                return None
            _, start, head, length, checksum = entry
            block = self._all[start : start + length]
            if zlib.crc32(block) != checksum:
                return None
            records = [ToolRecord(each) for each in marshal.loads(block[:head])]
            values = block[head:]
            made: Dict[Any, _Mapped] = {}
            for record in records:
                for key, value in dict.items(record):
                    if type(value) is tuple:
                        packed = made.get(value)
                        if packed is None:
                            packed = made[value] = _Mapped(values, value[0])
                        dict.__setitem__(record, key, packed)
            return records
        except Exception:
            return None

    def add(self, category: str, records: List[Any]) -> None:
        """Take note of records just made from a JSON file, before anybody uses them."""
        if category in self._stamps and all(type(r) is ToolRecord for r in records):
            self._added[category] = records

    def save(self) -> None:
        """Write a new file if this load had to read a packaged JSON file."""
        if not self._added:
            return
        temporary = None
        try:
            folder = os.path.dirname(self._target)
            os.makedirs(folder, exist_ok=True)
            handle, temporary = tempfile.mkstemp(
                prefix="catalog_", suffix=".tmp", dir=folder
            )
            with os.fdopen(handle, "wb") as file:
                self._write(file)
            os.replace(temporary, self._target)
            temporary = None
            _remove_old(folder)
        except Exception:
            pass
        finally:
            if temporary is not None:
                try:
                    os.remove(temporary)
                except OSError:
                    pass

    def _write(self, file: Any) -> None:
        file.write(bytes(_HEADER.size))
        at = _HEADER.size
        index = {}
        for category, path in default_tool_files.items():
            if category in self._added:
                head, block = _block(self._added[category])
                stamp = self._stamps[category]
                checksum = zlib.crc32(block)
            elif category in self._index:
                stamp, start, head, length, checksum = self._index[category]
                block = self._all[start : start + length]
            else:
                continue
            index[category] = (stamp, at, head, len(block), checksum)
            at += file.write(block)
        tail = marshal.dumps((self._made_by, index))
        file.write(tail)
        file.seek(0)
        file.write(_HEADER.pack(_MAGIC, at + len(tail), at, zlib.crc32(tail)))


def _block(records: List[Any]) -> Tuple[int, bytes]:
    values = bytearray()
    starts: Dict[bytes, Tuple[int]] = {}

    def place(value: Any) -> Any:
        if not isinstance(value, _Packed):
            return value
        data = bytes(value) if type(value) is _Bytes else marshal.dumps(value.load())
        if data not in starts:
            starts[data] = (len(values),)
            values.extend(data)
        return starts[data]

    head = marshal.dumps(
        [{key: place(value) for key, value in dict.items(r)} for r in records]
    )
    return len(head), head + values


def _remove_old(folder: str) -> None:
    """Files of installs that are gone. One still in use is simply written again."""
    for entry in os.scandir(folder):
        if entry.name.startswith("catalog_"):
            try:
                if entry.stat().st_mtime < time.time() - _KEEP_SECONDS:
                    os.remove(entry.path)
            except OSError:
                pass
