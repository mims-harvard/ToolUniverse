"""A provider's bulk table, answered from an SQLite file instead of from memory.

Some databases publish one table and no search API. Parsed in memory such a
table costs a process hundreds of megabytes for good; parsed again for each
question it costs seconds. It is therefore turned into an SQLite file once, in
the user's cache folder, which all processes of that user share.
"""

import atexit
import csv
import json
import os
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
from contextlib import closing, contextmanager, suppress
from itertools import zip_longest
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

import requests

from .utils import get_user_cache_dir

# The number changes when the layout of the file does.
_LAYOUT = 1
# A part file older than this belongs to a process that was killed.
_PART_MAX_AGE = 6 * 3600
# The header is looked for in this many rows; banners come before it.
_HEADER_ROWS = 20

_MAY_PASS = {429, 500, 502, 503, 504}

_own_folder: Optional[str] = None


def _shared_folder() -> str:
    return os.path.join(get_user_cache_dir(), "tables")


def _process_folder() -> str:
    """A folder of this process alone, for when the shared one cannot be written."""
    global _own_folder
    if _own_folder is None or not os.path.isdir(_own_folder):
        _own_folder = tempfile.mkdtemp(prefix="tooluniverse-tables-")
        atexit.register(shutil.rmtree, _own_folder, ignore_errors=True)
    return _own_folder


class TableRows:
    """An open table: the source's rows, found through its key columns."""

    def __init__(self, db: sqlite3.Connection):
        self._db = db
        meta = dict(db.execute("SELECT name, value FROM meta"))
        self.etag: str = meta["etag"]
        self._columns: List[str] = json.loads(meta["columns"])

    def select(
        self,
        columns: str,
        where: str = "1",
        values: Sequence[Any] = (),
        then: str = "",
    ) -> Iterator[tuple]:
        """A query on the key columns alone, which is faster than whole rows."""
        query = f"SELECT {columns} FROM key WHERE {where} {then}"
        return self._db.execute(query, values)

    def find(
        self,
        where: str = "1",
        values: Sequence[Any] = (),
        limit: Optional[int] = None,
        offset: int = 0,
    ) -> Tuple[int, List[Dict[str, str]]]:
        """How many rows match, and one page of them in the source's order.

        A row is what csv.DictReader gives, all columns under their own names.
        """
        query = f"SELECT id FROM key WHERE {where} ORDER BY id"
        ids = self._db.execute(query, values).fetchall()
        page = ids[offset:] if limit is None else ids[offset : offset + limit]
        return len(ids), [self._row(*found) for found in page]

    def _row(self, number: int) -> Dict[str, str]:
        (cells,) = self._db.execute(
            "SELECT cells FROM record WHERE id = ?", (number,)
        ).fetchone()
        cells = json.loads(cells)[: len(self._columns)]
        return dict(zip_longest(self._columns, cells, fillvalue=""))


class BulkTable:
    """One delimited file at a provider.

    ``required`` are the columns the tool reads; an answer without them (an
    error page sent with status 200, a renamed column) is refused, because it
    would otherwise read as a table in which nothing is found. ``keys`` gives
    the columns to search: a name and how to make the value from a row.
    ``indexed`` are those worth an index: compared for equality, or short ones
    that are read without the others. ``version`` changes when ``keys`` or
    ``indexed`` does.
    """

    def __init__(
        self,
        name: str,
        url: str,
        required: Sequence[str],
        keys: Dict[str, Callable[[Dict[str, str]], Any]],
        max_age: float,
        timeout: int,
        headers: Optional[Dict[str, str]] = None,
        delimiter: str = ",",
        indexed: Sequence[str] = (),
        version: int = 1,
    ):
        self.name = name
        self.url = url
        self.required = frozenset(required)
        self.keys = keys
        self.max_age = max_age
        self.timeout = timeout
        self.headers = headers or {}
        self.delimiter = delimiter
        self.indexed = indexed
        self.file_name = f"{name}-{_LAYOUT}.{version}.sqlite"
        self._lock = threading.Lock()

    @contextmanager
    def open(self) -> Iterator[TableRows]:
        """The table, from a copy that was current at most ``max_age`` ago.

        Raises what requests raises when the provider cannot be reached, and
        RuntimeError when what it sent is not the complete table.
        """
        with self._lock:
            db = self._current()
        with closing(db):
            yield TableRows(db)

    def _current(self) -> sqlite3.Connection:
        folders = [_shared_folder()] + ([_own_folder] if _own_folder else [])
        for folder in folders:
            path = os.path.join(folder, self.file_name)
            with suppress(OSError, sqlite3.Error, KeyError):
                if time.time() - os.path.getmtime(path) < self.max_age:
                    return self._connect(path)
        try:
            return self._renewed(_shared_folder())
        except requests.exceptions.RequestException:
            raise  # an OSError too, but not one that another folder helps
        except (OSError, sqlite3.Error):
            return self._renewed(_process_folder())

    @staticmethod
    def _connect(path: str) -> sqlite3.Connection:
        db = sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True)
        try:
            TableRows(db)  # raises when the file is damaged
        except BaseException:
            db.close()
            raise
        return db

    def _renewed(self, folder: str) -> sqlite3.Connection:
        """Make the file, or confirm it when the source has not changed.

        The download and the new file have names of their own and the result is
        renamed, so another process sees the old file or the complete new one.
        """
        os.makedirs(folder, exist_ok=True)
        self._remove_old_parts(folder)
        path = os.path.join(folder, self.file_name)
        etag = ""
        with suppress(OSError, sqlite3.Error, KeyError):
            with closing(self._connect(path)) as db:
                etag = TableRows(db).etag
        parts = [os.path.join(folder, f"{uuid.uuid4().hex}.part") for _ in range(2)]
        download, built = parts
        try:
            etag = self._download(download, etag)
            if etag is None:
                os.utime(path)
            else:
                self._build(download, built, etag)
                os.replace(built, path)
        finally:
            for part in parts:
                with suppress(OSError):
                    os.remove(part)
        return self._connect(path)

    @staticmethod
    def _remove_old_parts(folder: str) -> None:
        for name in os.listdir(folder):
            if name.endswith(".part"):
                part = os.path.join(folder, name)
                with suppress(OSError):  # another process may have removed it
                    if time.time() - os.path.getmtime(part) > _PART_MAX_AGE:
                        os.remove(part)

    def _download(self, path: str, etag: str) -> Optional[str]:
        """Fetch the source and return its etag, or None when it is still ``etag``."""
        headers = {**self.headers, **({"If-None-Match": etag} if etag else {})}
        with open(path, "wb") as file:  # first, so that no download is wasted
            with self._answer(headers) as response:
                if etag and response.status_code == 304:
                    return None
                response.raise_for_status()
                for chunk in response.iter_content(chunk_size=1 << 20):
                    file.write(chunk)
                # requests does not compare these in every version. Both count
                # the bytes as sent, before any decompression.
                announced = response.headers.get("Content-Length")
                received = response.raw.tell()
                if announced and announced.isdigit() and received != int(announced):
                    raise RuntimeError(
                        f"{self.url} sent {received} of {announced} bytes; try again"
                    )
                return response.headers.get("ETag") or ""

    def _answer(self, headers: Dict[str, str]) -> requests.Response:
        """The provider's answer; a refusal that may pass is asked again twice."""
        for wait in (0.5, 1.0, None):
            try:
                response = requests.get(
                    self.url, headers=headers, timeout=self.timeout, stream=True
                )
                if wait is None or response.status_code not in _MAY_PASS:
                    return response
                response.close()
            except requests.exceptions.ConnectionError:
                if wait is None:
                    raise
            time.sleep(wait)
        raise AssertionError("unreachable")

    def _build(self, download: str, path: str, etag: str) -> None:
        with open(download, encoding="utf-8-sig", errors="replace", newline="") as file:
            reader = csv.reader(file, delimiter=self.delimiter)
            columns = self._header(reader)
            with closing(sqlite3.connect(path)) as db:
                names = ", ".join(self.keys)
                db.executescript(
                    f"""
                    PRAGMA journal_mode = OFF;
                    PRAGMA synchronous = OFF;
                    CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT);
                    CREATE TABLE record (id INTEGER PRIMARY KEY, cells TEXT);
                    CREATE TABLE key (id INTEGER PRIMARY KEY, {names});
                    """
                )
                insert_key = f"INSERT INTO key VALUES (?{', ?' * len(self.keys)})"  # nosec
                cells: List[str] = []
                number = 0
                for cells in reader:
                    if not cells:
                        continue
                    number += 1
                    text = json.dumps(cells, ensure_ascii=False)
                    db.execute("INSERT INTO record VALUES (?, ?)", (number, text))
                    # A row may be shorter than the header.
                    row = dict(
                        zip_longest(columns, cells[: len(columns)], fillvalue="")
                    )
                    values = (make(row) for make in self.keys.values())
                    db.execute(insert_key, (number, *values))
                if len(cells) != len(columns):
                    raise RuntimeError(
                        f"the table at {self.url} "
                        + ("breaks off in its last row" if number else "has no rows")
                    )
                for n, columns_together in enumerate(self.indexed):
                    db.execute(f"CREATE INDEX key_{n} ON key ({columns_together})")
                db.executemany(
                    "INSERT INTO meta VALUES (?, ?)",
                    (("etag", etag), ("columns", json.dumps(columns))),
                )
                db.commit()

    def _header(self, reader: Iterator[List[str]]) -> List[str]:
        for _, cells in zip(range(_HEADER_ROWS), reader):
            if self.required.issubset(cells):
                return cells
        raise RuntimeError(
            f"{self.url} did not answer with the expected table (no header with "
            f"{', '.join(sorted(self.required))}); the provider may be down or "
            "may have changed the file"
        )
