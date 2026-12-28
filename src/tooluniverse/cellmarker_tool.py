"""
CellMarker Tool

Provides access to the CellMarker database for querying curated cell type
marker genes from single-cell RNA-seq and experimental studies.

CellMarker is a comprehensive database of cell type markers curated from tens
of thousands of publications, covering hundreds of cell types across hundreds
of tissue types for human and mouse.

The CellMarker web site is a JavaScript single-page app with no public search
API; the only machine-readable interface is the bulk marker download. This tool
therefore downloads the full marker set once (CellMarker 3.0's
`all_cell_marker.zip`, a zipped tab-separated table), turns it into an SQLite
file on disk once, and answers all queries from that file. The table has about
2.5 million rows: held in memory it took half a minute and 1.8 GB in every
process that asked one question.

Website: http://bio-bigdata.hrbmu.edu.cn/CellMarker/
No authentication required.

Reference: Hu et al., Nucleic Acids Research, 2023 (PMID: 36300619)
"""

import csv
import io
import os
import re
import sqlite3
import stat
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import closing, suppress
from itertools import chain
from operator import itemgetter
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, Iterator, List, Optional

import requests
from requests.adapters import HTTPAdapter

from .base_tool import BaseTool
from .bounded_retry import BoundedRetry
from .species_forms import OneOf, species_params
from .tool_registry import register_tool
from .utils import get_user_cache_dir


# CellMarker 3.0 publishes the full marker set as a zipped tab-separated table
# (all_cell_marker.zip -> all_cell_marker.txt). The 2.0 xlsx download path this
# tool used was retired when the site moved to 3.0 and now 404s.
_DOWNLOAD_URLS = [
    "http://bio-bigdata.hrbmu.edu.cn/CellMarker/file/all_cell_marker.zip",
]
_ZIP_MEMBER = "all_cell_marker.txt"
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# The number changes when the layout of the file does.
_INDEX_NAME = "markers_v1.sqlite"
# After this long the file is made anew, so that it follows the site's updates.
_INDEX_MAX_AGE = 90 * 24 * 3600
# A part file older than this belongs to a process that was killed.
_PART_MAX_AGE = 6 * 3600
_LOAD_LOCK = threading.Lock()


def _data_folder() -> str:
    """The folder of the marker file: the user's cache folder, if usable.

    Where that cannot be written (a read-only home folder), a folder of this
    user in the temporary folder. Anybody can create names there, so one that
    another user made or can write to is refused.
    """
    folder = os.path.join(get_user_cache_dir(), "cellmarker")
    with suppress(OSError):
        os.makedirs(folder, exist_ok=True)
    if os.access(folder, os.W_OK) or os.path.exists(os.path.join(folder, _INDEX_NAME)):
        return folder
    uid = os.getuid() if hasattr(os, "getuid") else None
    folder = os.path.join(tempfile.gettempdir(), f"tooluniverse-cellmarker-{uid}")
    with suppress(FileExistsError):
        os.mkdir(folder, 0o700)
    found = os.lstat(folder)
    if not stat.S_ISDIR(found.st_mode) or (
        uid is not None and (found.st_uid != uid or found.st_mode & 0o022)
    ):
        raise RuntimeError(
            f"{folder} belongs to another user; set TOOLUNIVERSE_TMPDIR to a "
            "folder you can write to"
        )
    return folder


def _session() -> requests.Session:
    """A session that retries the transient failures a large download hits."""
    session = requests.Session()
    retry = BoundedRetry(
        total=3,
        status_forcelist=[429, 500, 502, 503, 504],
        backoff_factor=0.5,
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _download_marker_table(path: str, timeout: int) -> None:
    """Download the bulk marker zip to ``path``."""
    last_err: Optional[Exception] = None
    session = _session()
    for url in _DOWNLOAD_URLS:
        try:
            resp = session.get(
                url,
                headers={"User-Agent": _BROWSER_UA},
                timeout=timeout,
                stream=True,
            )
            resp.raise_for_status()
            with open(path, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    if chunk:
                        fh.write(chunk)
            # A challenge or error body would not be a valid zip; fail here
            # with a message that says so.
            if not zipfile.is_zipfile(path):
                raise RuntimeError("downloaded file is not a valid zip archive")
            return
        except (requests.RequestException, OSError, RuntimeError) as err:
            last_err = err
    raise RuntimeError(f"Could not download the CellMarker marker table: {last_err}")


# What the source writes for "no value".
_NO_VALUE = frozenset(
    "|#N/A|#N/A N/A|#NA|-1.#IND|-1.#QNAN|-NaN|-nan|1.#IND|1.#QNAN|<NA>|N/A|NA|NULL"
    "|NaN|None|n/a|nan|null".split("|")
)
# 2.0's cell_type was "Normal cell" / "Cancer cell"; 3.0 splits this out into
# disease_category (Normal / Cancer / Disease). Rebuild the 2.0 values so the
# cancer filters keep working, giving non-cancer disease its own label rather
# than mislabelling it normal.
_CELL_TYPE = {
    "Normal": "Normal cell",
    "Cancer": "Cancer cell",
    "Disease": "Disease cell",
}
# Records repeat a few thousand cells, genes and studies, so each is stored once
# and a record is three numbers. The columns carry the 3.0 table's provenance
# (pmid/title/journal/year), ontology ids (cellontology_id/uberon_id), marker
# gene identifiers and assay besides the 2.0 ones. seen_at is the first record
# of a cell, which keeps the order of the source table.
_CELL = (
    "species",
    "tissue_class",
    "tissue_type",
    "cell_type",
    "cell_name",
    "cancer_type",
    "cell_ontology_id",
    "uberon_id",
)
_GENE = (
    "cell_marker",
    "symbol",
    "gene_id",
    "gene_name",
    "gene_type",
    "uniprot_id",
    "marker_key",
)
_STUDY = ("source", "technology", "pmid", "title", "journal", "year")
_RECORD_FIELDS = (
    "species, tissue_class, tissue_type, cell_type, cell_name, cell_marker, source, "
    "cell_ontology_id, uberon_id, gene_id, gene_name, gene_type, uniprot_id, "
    "technology, pmid, title, journal, year"
)


def _rows(lines: Iterator[str]) -> Iterator[List[str]]:
    """The rows of a tab-separated table.

    Of 2.5 million lines 232 hold a quote. Splitting the others takes a third
    of the time of the csv module.
    """
    for line in lines:
        if '"' in line:  # may continue on the next line
            yield next(csv.reader(chain([line], lines), delimiter="\t"))
        elif line := line.rstrip("\r\n"):
            yield line.split("\t")


def _build_index(lines: Iterable[str], path: str) -> None:
    """Write CellMarker's tab-separated table to an SQLite file."""
    reader = _rows(iter(lines))
    header = next(reader)
    seen_at: List[int] = []  # for each cell

    def text(value: str) -> str:
        return "" if value in _NO_VALUE else value.strip()

    def number(value: str) -> str:
        """A whole number, which the source writes as "40670619.0"."""
        return re.sub(r"\.0$", "", text(value))

    def numbering(columns: List[str], clean: Callable[..., tuple]):
        """A numbered list of the different values of some columns.

        The columns are cleaned only when their text is new: there are 2.5
        million rows and far fewer cells, genes and studies.
        """
        pick = itemgetter(*(header.index(column) for column in columns))
        by_text: Dict[tuple, int] = {}
        numbered: Dict[tuple, int] = {}

        last_raw, last = None, 0

        def number_of(row: List[str]) -> int:
            nonlocal last_raw, last
            raw = pick(row)
            if raw != last_raw:  # mostly equal, and cheaper than the lookup
                last = by_text.get(raw)
                if last is None:
                    last = numbered.setdefault(clean(*raw), len(numbered))
                    by_text[raw] = last
                last_raw = raw
            return last

        return numbered, number_of

    cells, cell_of = numbering(
        [
            "disease_category",
            "species",
            "tissue_class",
            "tissue_type",
            "cell_name",
            "disease",
            "cellontology_id",
            "uberon_id",
        ],
        lambda category, species, tissue_class, tissue_type, *rest: (
            text(species),
            text(tissue_class),
            text(tissue_type),
            _CELL_TYPE.get(category, ""),
            *map(text, rest),
        ),
    )
    genes, gene_of = numbering(
        ["marker", "symbol", "gene_id", "gene_name", "gene_type", "uniprot_id"],
        lambda marker, symbol, gene_id, *rest: (
            # Marker gene symbol: prefer the curated one, else the marker.
            text(marker if symbol in _NO_VALUE else symbol),
            text(symbol),
            number(gene_id),
            *map(text, rest),
        ),
    )
    studies, study_of = numbering(
        ["marker_source", "technology_seq", "pmid", "title", "journal", "year"],
        lambda source, technology, pmid, title, journal, year: (
            text(source),
            text(technology),
            number(pmid),
            text(title),
            text(journal),
            number(year),
        ),
    )

    def records():
        for n, row in enumerate(reader):
            cell = cell_of(row)
            if cell == len(seen_at):
                seen_at.append(n)
            yield n, cell, gene_of(row), study_of(row)

    with closing(sqlite3.connect(path)) as db:
        db.executescript(
            f"""
            PRAGMA journal_mode = OFF;
            PRAGMA synchronous = OFF;
            CREATE TABLE cell (id INTEGER PRIMARY KEY, {", ".join(_CELL)}, seen_at);
            CREATE TABLE gene (id INTEGER PRIMARY KEY, {", ".join(_GENE)});
            CREATE TABLE study (id INTEGER PRIMARY KEY, {", ".join(_STUDY)});
            CREATE TABLE record (
                id INTEGER PRIMARY KEY, cell INTEGER, gene INTEGER, study INTEGER
            );
            """
        )
        db.executemany("INSERT INTO record VALUES (?, ?, ?, ?)", records())
        db.executemany(
            f"INSERT INTO cell VALUES (?{', ?' * (len(_CELL) + 1)})",
            ((i, *cell, seen_at[i]) for cell, i in cells.items()),
        )
        db.executemany(
            f"INSERT INTO gene VALUES (?{', ?' * len(_GENE)})",
            ((i, *gene, gene[0].lower()) for gene, i in genes.items()),
        )
        db.executemany(
            f"INSERT INTO study VALUES (?{', ?' * len(_STUDY)})",
            ((i, *study) for study, i in studies.items()),
        )
        db.executescript(
            """
            CREATE INDEX record_cell ON record (cell, gene);
            CREATE INDEX record_gene ON record (gene, cell);
            CREATE INDEX gene_key ON gene (marker_key);
            CREATE INDEX gene_marker ON gene (cell_marker);
            CREATE INDEX cell_place ON cell (cell_name, tissue_type, species);
            """
        )
        db.commit()


def _earlier_download() -> Optional[str]:
    """This user's download by an earlier ToolUniverse version, if still there."""
    path = os.path.join(tempfile.gettempdir(), "tooluniverse_cellmarker_all.zip")
    try:
        found = os.lstat(path)
    except OSError:
        return None
    mine = not hasattr(os, "getuid") or found.st_uid == os.getuid()
    usable = mine and stat.S_ISREG(found.st_mode) and zipfile.is_zipfile(path)
    return path if usable else None


def _make_index(
    folder: str,
    timeout: int,
    source: Optional[str] = None,
    remember_a_failed_download: bool = False,
) -> None:
    """Put the SQLite file made from a new download (or ``source``) in ``folder``.

    Both are written under names of their own and the result is renamed, so
    another process sees no file or a complete one. Two processes that start
    together both do the work, and the later file replaces the equal earlier one.
    """
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if name.endswith(".part"):
            with suppress(OSError):  # another process may have removed it
                if time.time() - os.path.getmtime(path) > _PART_MAX_AGE:
                    os.remove(path)
    parts = [os.path.join(folder, f"{uuid.uuid4().hex}.part") for _ in range(2)]
    download, built = parts
    try:
        if source is None:
            try:
                _download_marker_table(download, timeout)
            except Exception as failure:
                if remember_a_failed_download:
                    _remember_download_failure(failure)
                raise
        with zipfile.ZipFile(source or download) as zf:
            with zf.open(_ZIP_MEMBER) as member:
                _build_index(
                    io.TextIOWrapper(member, encoding="utf-8", newline=""), built
                )
        with open(built, "rb+") as fh:
            os.fsync(fh.fileno())
        os.replace(built, os.path.join(folder, _INDEX_NAME))
    finally:
        for path in parts:
            if os.path.exists(path):
                os.remove(path)


# One failed DOWNLOAD is remembered for a short while, so the next question
# fails with the same reason instead of fetching the table again.
#
# The index is built on first use. When the download is slow or refused, every
# call paid the wait again: eight declared examples at a 180 s read timeout,
# each retried three times by the session adapter, cannot finish inside the
# weekly sweep's 600 s per category, which is why cellmarker was reported as a
# TIMEOUT rather than as four tools saying the table could not be fetched. The
# same multiplication hits anyone whose first few questions arrive together.
#
# Only the download. A build that fails after the bytes are here -- no space
# for the SQLite file, a truncated zip -- costs seconds, not minutes, and the
# next question should simply try again; `test_a_failed_build_leaves_nothing_
# behind` requires exactly that. The window is short for the same reason: a
# service that was briefly unreachable must not lock the tool out.
#
# Only the first build, too. The branch that renews a stale index already has
# its own guard -- it touches the file it has so the next question does not try
# again -- and that path keeps answering from the copy on disk, so a failure
# there says nothing about a cache that has no index at all.
_DOWNLOAD_FAILURE_TTL = 120.0
_download_failure: Optional[tuple] = None


def _remember_download_failure(failure: BaseException) -> None:
    global _download_failure
    _download_failure = (time.time(), failure)


def _raise_if_download_just_failed() -> None:
    global _download_failure
    if _download_failure is None:
        return
    when, failure = _download_failure
    if time.time() - when > _DOWNLOAD_FAILURE_TTL:
        _download_failure = None
        return
    raise RuntimeError(
        f"{failure} (the marker table could not be fetched moments ago; "
        "not downloading it again for a couple of minutes)"
    ) from failure


def _open_index(timeout: int = 180) -> sqlite3.Connection:
    """The marker records as an SQLite database, made on first use."""
    with _LOAD_LOCK:
        folder = _data_folder()
        path = os.path.join(folder, _INDEX_NAME)
        if not os.path.exists(path):
            earlier = _earlier_download()
            if earlier:
                with suppress(Exception):  # unreadable: download it anew below
                    _make_index(folder, timeout, earlier)
            if not os.path.exists(path):
                _raise_if_download_just_failed()
                _make_index(folder, timeout, remember_a_failed_download=True)
        elif time.time() - os.path.getmtime(path) > _INDEX_MAX_AGE:
            try:
                _make_index(folder, timeout=10)
            except Exception:  # noqa: BLE001 - the file at hand still answers
                with suppress(OSError):
                    os.utime(path)  # do not try again on every question
    db = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
    db.execute("PRAGMA temp_store = MEMORY")
    db.row_factory = sqlite3.Row
    return db


DEFAULT_RECORD_LIMIT = 200


def _page(arguments):
    """Resolve limit/offset, defaulting to the long-standing 200-row cap.

    A non-positive limit would return nothing next to a non-zero
    total_records, so it falls back to the default; the schema refuses those
    values before they reach here.
    """
    try:
        limit = int(arguments.get("limit"))
    except (TypeError, ValueError):
        limit = DEFAULT_RECORD_LIMIT
    if limit <= 0:
        limit = DEFAULT_RECORD_LIMIT
    try:
        offset = int(arguments.get("offset"))
    except (TypeError, ValueError):
        offset = 0
    return limit, max(offset, 0)


def _phrase(query: str) -> Callable[[str], Any]:
    """Match a cell-type phrase without matching inside another word.

    Plain substring matching made ``T cell`` match ``Fat cell`` and
    ``Mast cell``.  Alphanumeric boundaries preserve intended qualified cell
    names such as ``CD8+ T cell`` while excluding those false positives.
    """
    phrase = re.escape(query.strip())
    return re.compile(rf"(?<![A-Za-z0-9]){phrase}(?![A-Za-z0-9])", re.IGNORECASE).search


def _cells(
    db: sqlite3.Connection,
    species: Optional[str] = None,
    tissue_type: Optional[str] = None,
) -> List[sqlite3.Row]:
    """The cells of a species and tissue, in the order of the source table."""
    cells = db.execute("SELECT * FROM cell ORDER BY seen_at").fetchall()
    if species:
        wanted = species.strip().lower()
        cells = [c for c in cells if c["species"].lower() == wanted]
    if tissue_type:
        wanted = tissue_type.strip().lower()
        cells = [
            c
            for c in cells
            if wanted in c["tissue_type"].lower() or wanted in c["tissue_class"].lower()
        ]
    return cells


class _Selection:
    """The records of some cells, optionally of one marker gene."""

    def __init__(self, db, cells, gene_symbol: Optional[str] = None):
        self.db = db
        db.execute("CREATE TEMP TABLE wanted (cell INTEGER PRIMARY KEY)")
        db.executemany("INSERT INTO wanted VALUES (?)", ((c["id"],) for c in cells))
        self.where, self.values = "cell IN (SELECT cell FROM wanted)", ()
        if gene_symbol:
            self.where += " AND gene IN (SELECT id FROM gene WHERE marker_key = ?)"
            self.values = (gene_symbol.strip().lower(),)
        self.total = db.execute(
            f"SELECT count(*) FROM record WHERE {self.where}", self.values
        ).fetchone()[0]

    def symbols(self) -> List[str]:
        """The curated gene symbols, each once."""
        rows = self.db.execute(
            "SELECT DISTINCT symbol FROM gene WHERE symbol != '' AND id IN "
            f"(SELECT gene FROM record WHERE {self.where})",
            self.values,
        )
        return sorted(row[0] for row in rows)

    def records(
        self, limit: int = DEFAULT_RECORD_LIMIT, offset: int = 0
    ) -> List[Dict[str, Any]]:
        """One page of records, in the order of the source table."""
        ids = self.db.execute(
            f"SELECT id FROM record WHERE {self.where} ORDER BY id LIMIT ? OFFSET ?",
            (*self.values, limit, offset),
        ).fetchall()
        out = []
        supports: Dict[tuple, int] = {}
        for (record_id,) in ids:
            row = dict(
                self.db.execute(
                    f"SELECT {_RECORD_FIELDS} FROM record "
                    "JOIN cell ON cell.id = record.cell "
                    "JOIN gene ON gene.id = record.gene "
                    "JOIN study ON study.id = record.study WHERE record.id = ?",
                    (record_id,),
                ).fetchone()
            )
            # How many curated records back this marker for this cell and tissue.
            key = tuple(
                row[k] for k in ("cell_name", "tissue_type", "species", "cell_marker")
            )
            if key not in supports:
                supports[key] = self.db.execute(
                    "SELECT count(*) FROM record WHERE cell IN (SELECT id FROM cell "
                    "WHERE cell_name = ? AND tissue_type = ? AND species = ?) "
                    "AND gene IN (SELECT id FROM gene WHERE cell_marker = ?)",
                    key,
                ).fetchone()[0]
            row["supports"] = supports[key]
            out.append(row)
        return out


def _paging(total: int, returned: int, limit: int, offset: int) -> Dict[str, Any]:
    next_offset = offset + returned
    has_more = next_offset < total
    return {
        "returned": returned,
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "truncated": has_more,
        "next_offset": next_offset if has_more else None,
    }


@register_tool("CellMarkerTool")
class CellMarkerTool(BaseTool):
    """
    Tool for querying the CellMarker 2.0 cell type marker database.

    Supported operations:
    - search_by_gene: Find cell types that express a given marker gene
    - search_by_cell_type: Find marker genes for a specific cell type
    - list_cell_types: List available cell types in a tissue
    - search_cancer_markers: Search cancer-specific cell markers
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.timeout = 180
        # Each config pins one operation, so the tool knows its own without the
        # caller restating it through a single-value enum.
        fields = tool_config.get("fields", {}) or {}
        operation_schema = (self.parameter.get("properties", {}) or {}).get(
            "operation", {}
        )
        choices = operation_schema.get("enum") or []
        self.default_operation = (
            fields.get("operation")
            or operation_schema.get("default")
            or (choices[0] if len(choices) == 1 else None)
        )

    @species_params(species=OneOf({"human": "Human", "mouse": "Mouse"}))
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.default_operation
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        handlers = {
            "search_by_gene": self._search_by_gene,
            "search_by_cell_type": self._search_by_cell_type,
            "list_cell_types": self._list_cell_types,
            "search_cancer_markers": self._search_cancer_markers,
        }
        handler = handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}".format(operation),
                "available_operations": list(handlers.keys()),
            }

        if operation == "search_by_gene":
            gene_symbol = arguments.get("gene_symbol")
            if isinstance(gene_symbol, str):
                gene_symbol = gene_symbol.strip()
            if not gene_symbol:
                return {
                    "status": "error",
                    # "Missing" invites an agent to resend the same blank value;
                    # the parameter was present, it was empty.
                    "error": (
                        "gene_symbol is required and cannot be blank "
                        "(e.g., 'CD19', 'PTPRC')."
                    ),
                }
            arguments = {**arguments, "gene_symbol": gene_symbol}

        try:
            try:
                with closing(_open_index(self.timeout)) as db:
                    return handler(arguments, db)
            except sqlite3.DatabaseError as err:
                # A damaged file would fail every question from now on. Other
                # failures to read it (no permission, disk error) are reported.
                if isinstance(err, sqlite3.OperationalError) and not str(
                    err
                ).startswith("no such "):
                    raise
                with _LOAD_LOCK, suppress(FileNotFoundError):
                    os.remove(os.path.join(_data_folder(), _INDEX_NAME))
                with closing(_open_index(self.timeout)) as db:
                    return handler(arguments, db)
        except Exception as e:  # noqa: BLE001 - report any failure via the envelope
            return {"status": "error", "error": "CellMarker error: {}".format(str(e))}

    def _search_by_gene(self, arguments, db) -> Dict[str, Any]:
        gene_symbol = arguments.get("gene_symbol")
        if isinstance(gene_symbol, str):
            gene_symbol = gene_symbol.strip()
        if not gene_symbol:
            return {
                "status": "error",
                "error": (
                    "gene_symbol is required and cannot be blank "
                    "(e.g., 'CD19', 'PTPRC')."
                ),
            }
        species = arguments.get("species")
        tissue_type = arguments.get("tissue_type")
        limit, offset = _page(arguments)

        sub = _Selection(db, _cells(db, species, tissue_type), gene_symbol)
        records = sub.records(limit, offset)

        return {
            "status": "success",
            "data": {
                "gene_symbol": gene_symbol,
                "species": species if species else "all",
                # Echo every filter, so a caller can tell a filter was applied
                # rather than silently dropped.
                "tissue_type": tissue_type if tissue_type else "all",
                "total_records": sub.total,
                "returned_records": len(records),
                "records": records,
                **_paging(sub.total, len(records), limit, offset),
            },
        }

    def _search_by_cell_type(self, arguments, db) -> Dict[str, Any]:
        cell_name = arguments.get("cell_name")
        if not cell_name:
            return {"status": "error", "error": "Missing required parameter: cell_name"}
        species = arguments.get("species")
        tissue_type = arguments.get("tissue_type")

        named = _phrase(cell_name)
        sub = _Selection(
            db,
            [c for c in _cells(db, species, tissue_type) if named(c["cell_name"])],
        )

        # Curated, HGNC-style gene symbols only. `cell_marker` (Symbol, falling
        # back to the raw literature-curated `marker` text) is used for exact
        # record-level provenance in `records`, but the deduped summary list
        # returned here must not mix in non-symbol fallback text -- CellMarker's
        # raw `marker` field frequently contains GenBank accessions (e.g.
        # 'AK057596'), antibody clone/CD-panel names (e.g. '33D1', 'HLA-DR'),
        # and case-variant duplicates for records where a curated `Symbol`
        # wasn't assigned.
        marker_genes = sub.symbols()
        limit, offset = _page(arguments)
        marker_page = marker_genes[offset : offset + limit]
        records = sub.records(limit, offset)
        records_more = offset + len(records) < sub.total
        markers_more = offset + len(marker_page) < len(marker_genes)
        has_more = records_more or markers_more
        next_offset = offset + max(len(records), len(marker_page))
        data = {
            "cell_name": cell_name,
            "species": species if species else "all",
            "tissue_type": tissue_type if tissue_type else "all",
            "total_records": sub.total,
            "unique_markers": len(marker_genes),
            "marker_genes": marker_page,
            "records": records,
            "returned_records": len(records),
            "returned_markers": len(marker_page),
            "limit": limit,
            "offset": offset,
            "records_has_more": records_more,
            "markers_has_more": markers_more,
            "has_more": has_more,
            "truncated": has_more,
            "next_offset": next_offset if has_more else None,
        }
        if sub.total == 0:
            # Distinguish "no data for this cell type" from "likely a typo":
            # suggest close matches from the full cell-name vocabulary so a
            # misspelled query doesn't silently look identical to a cell type
            # that genuinely has zero curated markers.
            import difflib

            all_names = sorted({c["cell_name"] for c in _cells(db)} - {""})
            data["suggested_cell_names"] = difflib.get_close_matches(
                cell_name.strip(), all_names, n=5, cutoff=0.6
            )
        return {"status": "success", "data": data}

    def _list_cell_types(self, arguments, db) -> Dict[str, Any]:
        tissue_type = arguments.get("tissue_type")
        species = arguments.get("species", "Human")
        cell_class = arguments.get("cell_class")

        cells = _cells(db, species, tissue_type)
        if cell_class and cell_class.strip().lower() == "cancer":
            cells = [c for c in cells if c["cell_type"] == "Cancer cell"]

        seen = {}
        for row in cells:
            name = row["cell_name"]
            if name and name not in seen:
                seen[name] = {"cell_name": name, "tissue_class": row["tissue_class"]}
        cell_types = list(seen.values())

        return {
            "status": "success",
            "data": {
                "species": species if species else "all",
                "tissue_type": tissue_type if tissue_type else "all",
                "total_cell_types": len(cell_types),
                "cell_types": cell_types,
            },
        }

    def _search_cancer_markers(self, arguments, db) -> Dict[str, Any]:
        cancer_type = arguments.get("cancer_type")
        gene_symbol = arguments.get("gene_symbol")
        cell_type = arguments.get("cell_type")

        if not any([cancer_type, gene_symbol, cell_type]):
            return {
                "status": "error",
                "error": "At least one parameter required: cancer_type, gene_symbol, or cell_type",
            }

        cells = [c for c in _cells(db) if c["cell_type"] == "Cancer cell"]
        if cancer_type:
            # Match the specific cancer against the curated disease name
            # (e.g. "Colorectal" -> "Colorectal cancer"), falling back to the
            # tissue so a tissue-style term (e.g. "Lung") still narrows.
            ct = cancer_type.strip().lower()
            cells = [
                c
                for c in cells
                if any(
                    ct in c[column].lower()
                    for column in ("cancer_type", "tissue_type", "tissue_class")
                )
            ]
        if cell_type:
            named = _phrase(cell_type)
            cells = [c for c in cells if named(c["cell_name"])]
        sub = _Selection(db, cells, gene_symbol)

        query = {}
        if cancer_type:
            query["cancer_type"] = cancer_type
        if gene_symbol:
            query["gene_symbol"] = gene_symbol
        if cell_type:
            query["cell_type"] = cell_type

        limit, offset = _page(arguments)
        records = sub.records(limit, offset)
        return {
            "status": "success",
            "data": {
                "query": query,
                "total_records": sub.total,
                "returned_records": len(records),
                "records": records,
                **_paging(sub.total, len(records), limit, offset),
            },
        }
