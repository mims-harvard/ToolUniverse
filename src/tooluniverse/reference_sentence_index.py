"""
Sentence index for Reference_find_statements.

Reference_find_statements looks for sentences of the local StatPearls,
LiverTox and LactMed indexes (``ncbi_bookshelf_index``) that name a medicine
and a patient condition. Reading every sentence of the three books takes over
a minute per call, so this module builds, once, an SQLite FTS5 table with one
row per sentence holding the sentence's word stems and its chapter title's
stems. A call then reads only the sentences that can match, and the tool
applies its own matching rules to those. Without the sentence index the tool
still works, by reading every sentence.

Build it after the Bookshelf indexes:

    python -m tooluniverse.reference_sentence_index build

The index is written to ``reference_sentences.sqlite`` in the Bookshelf index
directory (``$TOOLUNIVERSE_BOOKSHELF_DIR`` or the default cache directory);
``$TOOLUNIVERSE_REFERENCE_SENTENCE_INDEX`` names another path. It records the
sizes of the Bookshelf indexes it was built from and is ignored once they
change.

On network storage the first reads of a large SQLite file can be slow; with
``$TOOLUNIVERSE_REFERENCE_SENTENCE_LOCAL_DIR`` set, the tool copies the index
to that (node-local) directory once and reads the copy.
"""

import argparse
import os
import re
import sqlite3
import sys
import threading
import time

from .medical_spelling import us_spelling
from .ncbi_bookshelf_index import default_index_dir

INDEX_ENV = "TOOLUNIVERSE_REFERENCE_SENTENCE_INDEX"
LOCAL_DIR_ENV = "TOOLUNIVERSE_REFERENCE_SENTENCE_LOCAL_DIR"
INDEX_FILE = "reference_sentences.sqlite"
VERSION = 1
SOURCES = (
    ("statpearls", "statpearls.sqlite"),
    ("livertox", "livertox.sqlite"),
    ("lactmed", "lactmed.sqlite"),
)
# The section rows the tool reads, per book, in the tool's order.
QUERIES = {
    "statpearls": "SELECT c.title, s.path, s.text FROM sections s JOIN chapters c USING (chapter_id)"
    " WHERE c.archived = 0 AND c.nursing = 0 ORDER BY c.title, s.ord",
    "livertox": "SELECT r.title, s.path, s.text FROM sections s JOIN records r USING (record_id)"
    " ORDER BY r.title, s.ord",
    "lactmed": "SELECT r.title, s.heading, s.text FROM sections s JOIN records r USING (record_id)"
    " ORDER BY r.title, s.ord",
}
WORD = re.compile(r"[a-z0-9]+")
SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def stems(text):
    """Five-letter word stems (American spelling) used for matching."""
    return [w[:5] for w in WORD.findall(us_spelling(str(text or "")).lower())]


def sentences(text):
    return [s for s in SPLIT.split(text or "") if s.strip()]


def index_path(bookshelf_dir=None):
    """Where the sentence index is read from and written to."""
    override = os.environ.get(INDEX_ENV, "").strip()
    if override:
        return os.path.expanduser(override)
    return os.path.join(
        os.path.expanduser(bookshelf_dir or default_index_dir()), INDEX_FILE
    )


def _source_signature(bookshelf_dir):
    out = []
    for source, name in SOURCES:
        p = os.path.join(bookshelf_dir, name)
        out.append("%s=%d" % (source, os.path.getsize(p) if os.path.isfile(p) else -1))
    return ";".join(out)


def build(bookshelf_dir, out):
    """Write the sentence index for the Bookshelf indexes in ``bookshelf_dir``."""
    if os.path.exists(out):
        raise FileExistsError("refusing to overwrite " + out)
    tmp = out + ".part"
    if os.path.exists(tmp):
        os.remove(tmp)
    db = sqlite3.connect(tmp)
    db.executescript(
        "CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT);"
        "CREATE TABLE sections (sid INTEGER PRIMARY KEY, src TEXT, src_ord INTEGER, row_ord INTEGER,"
        " title TEXT, section TEXT, text TEXT);"
        "CREATE VIRTUAL TABLE sents USING fts5(st, tst, sid UNINDEXED, i UNINDEXED, tokenize='ascii');"
    )
    sid, n_sentences, t0 = 0, 0, time.time()
    for source_order, (source, name) in enumerate(SOURCES):
        path = os.path.join(bookshelf_dir, name)
        if not os.path.isfile(path):
            continue
        con = sqlite3.connect(
            "file:%s?mode=ro&immutable=1" % os.path.realpath(path), uri=True
        )
        for row_order, (title, section, text) in enumerate(
            con.execute(QUERIES[source])
        ):
            sid += 1
            db.execute(
                "INSERT INTO sections VALUES (?,?,?,?,?,?,?)",
                (sid, source, source_order, row_order, title, section, text),
            )
            title_stems = " ".join(sorted(set(stems(title))))
            rows = [
                (" ".join(sorted(set(stems(s)))), title_stems, sid, i)
                for i, s in enumerate(sentences(text))
            ]
            db.executemany("INSERT INTO sents VALUES (?,?,?,?)", rows)
            n_sentences += len(rows)
        con.close()
        print(
            "%s done: %d sections, %d sentences, %.0f s"
            % (source, sid, n_sentences, time.time() - t0),
            flush=True,
        )
    db.executemany(
        "INSERT INTO meta VALUES (?,?)",
        [
            ("version", str(VERSION)),
            ("sources", _source_signature(bookshelf_dir)),
            ("sections", str(sid)),
            ("sentences", str(n_sentences)),
        ],
    )
    db.commit()
    db.execute("INSERT INTO sents(sents) VALUES ('optimize')")
    db.commit()
    db.close()
    os.rename(tmp, out)
    print("written", out, flush=True)


# One copy at a time per process: concurrent first calls must not write the
# same temporary file.
_COPY_LOCK = threading.Lock()


def _local_copy(src):
    """A copy of ``src`` in $TOOLUNIVERSE_REFERENCE_SENTENCE_LOCAL_DIR (made
    once, atomically), or None when that variable is not set."""
    dest_dir = os.environ.get(LOCAL_DIR_ENV, "").strip()
    if not dest_dir:
        return None
    st = os.stat(src)
    dest = os.path.join(
        os.path.expanduser(dest_dir),
        "reference-sentences-%d-%d.sqlite" % (st.st_size, int(st.st_mtime)),
    )
    if os.path.isfile(dest) and os.path.getsize(dest) == st.st_size:
        return dest
    with _COPY_LOCK:
        if os.path.isfile(dest) and os.path.getsize(dest) == st.st_size:
            return dest
        tmp = "%s.part.%d.%d" % (dest, os.getpid(), threading.get_ident())
        try:
            with open(src, "rb") as fi, open(tmp, "wb") as fo:
                while True:
                    block = fi.read(1 << 24)
                    if not block:
                        break
                    fo.write(block)
            os.chmod(tmp, 0o600)
            os.replace(tmp, dest)
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    return dest


def open_index(bookshelf_dir):
    """The sentence index built from the Bookshelf indexes in
    ``bookshelf_dir`` (its local copy first), or None."""
    path = index_path(bookshelf_dir)
    if not os.path.isfile(path):
        return None
    try:
        local = _local_copy(path)
    except OSError:
        local = None
    for candidate in dict.fromkeys([local, path]):
        if not candidate or not os.path.isfile(candidate):
            continue
        db = None
        try:
            db = sqlite3.connect(
                "file:%s?mode=ro&immutable=1" % os.path.realpath(candidate), uri=True
            )
            meta = dict(db.execute("SELECT k, v FROM meta"))
        except sqlite3.Error:
            if db is not None:
                db.close()
            continue
        if meta.get("version") != str(VERSION) or meta.get(
            "sources"
        ) != _source_signature(str(bookshelf_dir)):
            db.close()
            continue
        return db
    return None


def prepare(bookshelf_dir):
    """Open the index once and read a few pages, so that later calls read
    warm pages. Returns the seconds taken, or None without an index."""
    t0 = time.time()
    db = open_index(bookshelf_dir)
    if db is None:
        return None
    try:
        db.execute(
            "SELECT count(*) FROM sents WHERE sents MATCH ?", ('st:"dose"',)
        ).fetchone()
        db.execute("SELECT count(*) FROM sections").fetchone()
    finally:
        db.close()
    return time.time() - t0


def _match(column, phrase):
    return " AND ".join('%s:"%s"' % (column, s) for s in sorted(phrase))


def candidates(db, medicines, conditions):
    """Section rows (sid, src, src_order, row_order, title, section, text)
    holding a sentence that names a medicine phrase, or a sentence naming a
    condition phrase in a chapter titled by a medicine phrase; phrases are
    sets of stems. In book order."""
    queries = [_match("st", m) for m in medicines if m]
    queries += [
        "(%s) AND (%s)" % (_match("tst", m), _match("st", c))
        for m in medicines
        if m
        for c in conditions
        if c
    ]
    sids = set()
    for q in queries:
        sids.update(
            r[0] for r in db.execute("SELECT sid FROM sents WHERE sents MATCH ?", (q,))
        )
    rows = []
    sids = sorted(sids)
    for k in range(0, len(sids), 500):
        part = sids[k : k + 500]
        rows += db.execute(
            "SELECT sid, src, src_ord, row_ord, title, section, text FROM sections"
            " WHERE sid IN (%s)" % ",".join("?" * len(part)),
            part,
        ).fetchall()
    rows.sort(key=lambda r: (r[2], r[3]))
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="python -m tooluniverse.reference_sentence_index",
        description="Build the sentence index used by Reference_find_statements.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("build", help="build the index from the Bookshelf indexes")
    p.add_argument(
        "--index-dir",
        help="Bookshelf index directory (default: %s)" % default_index_dir(),
    )
    p.add_argument("--out", help="output file (default: <index-dir>/%s)" % INDEX_FILE)
    args = parser.parse_args(argv)
    bookshelf_dir = os.path.expanduser(args.index_dir or default_index_dir())
    out = args.out or index_path(bookshelf_dir)
    try:
        build(bookshelf_dir, out)
    except FileExistsError as exc:
        print(exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
