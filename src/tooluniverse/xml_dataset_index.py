"""An on-disk index of an XML reference dataset, so a query reads rows, not a tree.

``XMLDatasetTool`` parsed its whole dataset into memory. Measured on this
machine, 2026-12-24: the first DrugBank call grew the process by 11.3 GB and
took 295 s (``drugbank_full_database.xml`` is 1.5 GB and lxml holds a tree at
several times that), and every later DrugBank call paid 259 s re-extracting
every one of the 73,687 records. MeSH cost 2.8 GB and 79 s. On an ordinary
laptop the first call is simply killed.

This module streams the file once with ``iterparse``, clearing each element as
it goes, and writes one SQLite row per record: the values the tools search on,
and the record's own XML compressed. Queries then run in SQLite and only the
records that are returned are parsed back into elements, which is the same
extraction code as before applied to the same bytes -- so the answers are the
ones the tree produced.

The index is built under a temporary name and renamed into place, so two
processes building at once cannot serve each other a half-written file, and the
file name carries the dataset file's size and time, a hash of the fields and the
format version: change one and the old index is simply not used.
"""

import hashlib
import json
import os
import re
import sqlite3
import threading
import zlib
from contextlib import suppress
from typing import Any, Dict, List, Optional, Tuple

from lxml import etree as ET

from .logging_config import get_logger
from .utils import get_user_cache_dir

logger = get_logger(__name__)

#: Bumped when the layout below changes, so old files are ignored, not read.
INDEX_FORMAT = 2

_BUILD_LOCK = threading.Lock()


def dataset_identity(settings: Dict[str, Any]) -> Optional[tuple]:
    """What file a tool's settings point at, without downloading it."""
    hf = settings.get("hf_dataset_path")
    if isinstance(hf, dict):
        return (
            "hf",
            hf.get("repo_id"),
            hf.get("path_in_repo"),
            hf.get("save_to_local_dir"),
        )
    local = settings.get("local_dataset_path")
    return ("local", local) if local else None


def record_tag(
    record_xpath: str, namespaces: Optional[Dict[str, str]]
) -> Optional[str]:
    """The expanded tag name when ``record_xpath`` selects children of the root.

    Returns None for anything else (a descendant axis, a path, a predicate), and
    the caller then falls back to parsing the whole tree -- streaming can only
    follow a record element that sits directly under the root.
    """
    match = re.fullmatch(
        r"(?:\./)?(?:([A-Za-z_][\w.-]*):)?([A-Za-z_][\w.-]*)",
        (record_xpath or "").strip(),
    )
    if not match:
        return None
    prefix, local = match.groups()
    if not prefix:
        return local
    uri = (namespaces or {}).get(prefix)
    return "{%s}%s" % (uri, local) if uri else None


def field_recipes(
    field_mappings: Dict[str, Any], wanted: List[str]
) -> Dict[str, tuple]:
    """How to compute each wanted field, by name.

    A recipe is ``("flat", xpath)``, ``("nested", mapping, subfield)`` for the
    flattened text of a nested list, or one of the pseudo-fields the tool class
    puts on every record (``_text``, ``_attributes``, ``_tag``).
    """
    recipes: Dict[str, tuple] = {}
    for name in wanted:
        if name in ("_text", "_attributes", "_tag", "_attribute_names"):
            recipes[name] = (name,)
            continue
        mapping = field_mappings.get(name)
        if mapping is not None:
            if isinstance(mapping, dict) and "parent_path" in mapping:
                # A nested field is a list; it is not searched directly.
                continue
            recipes[name] = ("flat", mapping)
            continue
        # A flattened nested field: "pathways_name" over {"pathways": {...}}.
        for parent, spec in field_mappings.items():
            if not (isinstance(spec, dict) and "parent_path" in spec):
                continue
            for subfield in spec.get("subfields", {}):
                if name == f"{parent}_{subfield}":
                    recipes[name] = ("nested", spec, subfield)
                    break
    return recipes


def _index_prefix(xml_path: str, spec: Dict[str, Any]) -> str:
    """The start of the index's file name: this dataset file and these fields."""
    key = [os.path.realpath(xml_path), spec]
    digest = hashlib.sha256(
        json.dumps(key, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]
    name = os.path.basename(xml_path).rsplit(".", 1)[0]
    return f"{name}-{digest}-"


def index_path(xml_path: str, spec: Dict[str, Any]) -> str:
    """Where this dataset's index lives.

    The name carries the file's size and time, so a new release saved under the
    same name is indexed again and not answered from the old one.
    """
    folder = os.path.join(get_user_cache_dir(), "xml_index")
    os.makedirs(folder, exist_ok=True)
    stat = os.stat(xml_path)
    stamp = f"{stat.st_size:x}-{stat.st_mtime_ns:x}"
    return os.path.join(
        folder, f"{_index_prefix(xml_path, spec)}{stamp}-v{INDEX_FORMAT}.sqlite"
    )


def _remove_superseded(path: str, prefix: str) -> None:
    """Delete the indexes of earlier versions of the same dataset file."""
    folder, current = os.path.split(path)
    for name in os.listdir(folder):
        if name.startswith(prefix) and name.endswith(".sqlite") and name != current:
            with suppress(OSError):  # still open in another process on Windows
                os.remove(os.path.join(folder, name))


class XMLDatasetIndex:
    """One built index, opened read-only by a tool instance."""

    def __init__(self, path: str, spec: Dict[str, Any]):
        self.path = path
        self.spec = spec
        self.columns: Dict[str, str] = {
            field: f"c{n}" for n, field in enumerate(sorted(spec["fields"]))
        }
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.create_function("lower_all", 1, lambda s: (s or "").lower())
        self._lock = threading.Lock()

    def close(self) -> None:
        with self._lock:
            self._db.close()

    # -- reading -----------------------------------------------------------

    def count(self) -> int:
        return int(self._query("SELECT count(*) FROM record")[0][0])

    def _query(self, sql: str, args: tuple = ()) -> List[tuple]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def element(self, blob: bytes) -> ET._Element:
        """The record as an element again, from its own stored bytes."""
        return ET.fromstring(zlib.decompress(blob))

    def blobs(self, ids: List[int]) -> Dict[int, bytes]:
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        rows = self._query(
            f"SELECT id, xml FROM body WHERE id IN ({marks})", tuple(ids)
        )
        return {row[0]: row[1] for row in rows}

    def first_blobs(self, limit: int) -> List[bytes]:
        rows = self._query("SELECT xml FROM body ORDER BY id LIMIT ?", (limit,))
        return [row[0] for row in rows]

    # -- matching ----------------------------------------------------------
    #
    # Columns hold the field's value as the tree produced it. SQLite's instr()
    # compares bytes, which is what a case-sensitive search means, and lower()
    # gives the case-insensitive one; a query with a non-ASCII character is
    # matched in Python instead, because SQLite's lower() only folds ASCII.

    @staticmethod
    def _needs_python(query: str, case_sensitive: bool) -> bool:
        return not case_sensitive and not query.isascii()

    def _where(self, field: str, query: str, exact: bool, case_sensitive: bool):
        """(sql, args) selecting the rows this field matches."""
        column = self.columns[field]
        value = column if case_sensitive else f"lower({column})"
        if not exact:
            return f"instr({value}, ?) > 0", (query,)
        # "The whole value, or one whole item of a multi-valued field", which
        # is what exact_match has always meant here. Values are joined with
        # " | " and each item is compared stripped.
        return (
            f"(trim({value}) = ? OR instr('|' || replace(trim({value}), ' | ', '|')"
            " || '|', '|' || ? || '|') > 0)",
            (query, query),
        )

    def _python_ids(
        self, fields: List[str], query: str, exact: bool, predicate
    ) -> List[int]:
        """Ids matching in Python, for a query SQLite cannot case-fold."""
        columns = [self.columns[f] for f in fields]
        with self._lock:
            cursor = self._db.execute(
                f"SELECT id, {', '.join(columns)} FROM record ORDER BY id"
            )
            return [
                row[0]
                for row in cursor
                if any(predicate(value or "", query, exact) for value in row[1:])
            ]

    def matching_ids(
        self,
        field: str,
        query: str,
        exact: bool,
        exclude: set,
        case_sensitive: bool = False,
        predicate=None,
    ) -> List[int]:
        if self._needs_python(query, case_sensitive):
            ids = self._python_ids([field], query, exact, predicate)
        else:
            sql, args = self._where(field, query, exact, case_sensitive)
            ids = [
                row[0]
                for row in self._query(
                    f"SELECT id FROM record WHERE {sql} ORDER BY id", args
                )
            ]
        return [i for i in ids if i not in exclude]

    def total_matches(
        self,
        fields: List[str],
        query: str,
        exact: bool,
        case_sensitive: bool = False,
        predicate=None,
    ) -> int:
        if not fields:
            return 0
        if self._needs_python(query, case_sensitive):
            return len(self._python_ids(fields, query, exact, predicate))
        clauses = []
        args: tuple = ()
        for field in fields:
            sql, field_args = self._where(field, query, exact, case_sensitive)
            clauses.append(sql)
            args += field_args
        return int(
            self._query(
                f"SELECT count(*) FROM record WHERE {' OR '.join(clauses)}", args
            )[0][0]
        )

    def filter_ids(self, field: str, condition: str, value: str) -> List[int]:
        """Ids matching a `_filter` condition, in document order.

        The conditions are case-insensitive, as they have always been.
        """
        value = str(value).lower()
        # SQLite's own lower() leaves non-ASCII letters as they are.
        lower = "lower" if value.isascii() else "lower_all"
        column = f"{lower}({self.columns[field]})"
        if condition == "contains":
            sql, args = f"instr({column}, ?) > 0", (value,)
        elif condition == "starts_with":
            sql, args = f"substr({column}, 1, ?) = ?", (len(value), value)
        elif condition == "ends_with":
            sql, args = f"substr({column}, -?) = ?", (len(value), value)
        elif condition == "exact":
            sql, args = f"{column} = ?", (value,)
        elif condition == "not_empty":
            sql, args = f"trim({column}) <> ''", ()
        elif condition == "has_attribute":
            if field != "_attribute_names":
                return []
            sql, args = (
                f"instr('|' || replace({column}, ' | ', '|') || '|', '|' || ? || '|') > 0",
                (value,),
            )
        else:
            return []
        rows = self._query(f"SELECT id FROM record WHERE {sql} ORDER BY id", args)
        return [row[0] for row in rows]


def build_index(
    xml_path: str,
    spec: Dict[str, Any],
    out_path: str,
    extract_flat,
    extract_nested,
) -> None:
    """Stream the dataset once and write the index, then rename it into place.

    ``extract_flat``/``extract_nested`` are the tool class's own extraction
    functions, so the stored values are the ones a search compared before.
    """
    columns = {field: f"c{n}" for n, field in enumerate(sorted(spec["fields"]))}
    recipes = spec["fields"]
    tag = spec["tag"]
    part = f"{out_path}.{os.getpid()}"
    if os.path.exists(part):
        os.remove(part)
    db = sqlite3.connect(part)
    try:
        # The record's own XML lives in its own table. A query scans the
        # columns it matches on and SQLite reads whole pages: with the XML in
        # the same row every scan read the whole index -- measured 24 s for a
        # DrugBank search, against about a second once the two are apart.
        db.executescript(
            "PRAGMA journal_mode = OFF;\nPRAGMA synchronous = OFF;\n"
            "CREATE TABLE record (id INTEGER PRIMARY KEY, "
            + ", ".join(f"{column} TEXT" for column in columns.values())
            + ");\nCREATE TABLE body (id INTEGER PRIMARY KEY, xml BLOB);"
        )
        order = sorted(columns)
        insert = "INSERT INTO record VALUES (?" + ", ?" * len(order) + ")"

        def records():
            context = ET.iterparse(xml_path, events=("end",), tag=tag)
            kept = 0
            for _event, element in context:
                parent = element.getparent()
                if parent is None or parent.getparent() is not None:
                    # Part of a record (a DrugBank pathway lists its drugs in
                    # <drug> too): it is stored, and freed, with that record.
                    continue
                values = []
                for field in order:
                    recipe = recipes[field]
                    kind = recipe[0]
                    if kind == "flat":
                        value = extract_flat(element, recipe[1])
                    elif kind == "nested":
                        entries = extract_nested(element, recipe[1])
                        value = " | ".join(
                            entry.get(recipe[2], "") for entry in entries
                        )
                    elif kind == "_text":
                        value = (element.text or "").strip()
                    elif kind == "_attributes":
                        value = " ".join(element.attrib.values())
                    elif kind == "_attribute_names":
                        value = " | ".join(element.attrib.keys())
                    else:  # _tag
                        value = element.tag
                    values.append(str(value))
                yield (kept, *values), (kept, zlib.compress(ET.tostring(element), 1))
                kept += 1
                element.clear()
                while element.getprevious() is not None:
                    del parent[0]

        # Written in batches, so neither the rows nor the bodies are all held.
        rows: List[tuple] = []
        bodies: List[tuple] = []

        def flush():
            db.executemany(insert, rows)
            db.executemany("INSERT INTO body VALUES (?, ?)", bodies)
            rows.clear()
            bodies.clear()

        for row, body in records():
            rows.append(row)
            bodies.append(body)
            if len(rows) >= 500:
                flush()
        flush()
        db.commit()
        db.close()
        os.replace(part, out_path)
    finally:
        db.close()
        with suppress(OSError):  # only there when the build failed
            os.remove(part)


def open_index(
    xml_path: str,
    spec: Dict[str, Any],
    extract_flat,
    extract_nested,
) -> Optional[XMLDatasetIndex]:
    """The dataset's index, building it on first use."""
    path = index_path(xml_path, spec)
    with _BUILD_LOCK:
        if not os.path.exists(path):
            logger.info("Indexing XML dataset %s -> %s", xml_path, path)
            build_index(xml_path, spec, path, extract_flat, extract_nested)
            _remove_superseded(path, _index_prefix(xml_path, spec))
    return XMLDatasetIndex(path, spec)


def drop_indexes() -> None:
    """Delete every built index. For tests."""
    folder = os.path.join(get_user_cache_dir(), "xml_index")
    if not os.path.isdir(folder):
        return
    for name in os.listdir(folder):
        if name.endswith(".sqlite"):
            os.remove(os.path.join(folder, name))


def ordered_buckets(search_fields: List[str]) -> List[Tuple[int, int, str]]:
    """The order records are drawn in: exact hits first, then field priority.

    The ranking a tree-based search applied was, per record, the best
    ``(exactness, position of the field in search_fields)`` over the fields it
    matched, with document order as the tiebreak. Drawing the buckets in that
    order and keeping the first bucket a record appears in reproduces it.
    """
    buckets = []
    for exact in (True, False):
        for position, field in enumerate(search_fields):
            buckets.append((0 if exact else 1, position, field))
    return buckets
