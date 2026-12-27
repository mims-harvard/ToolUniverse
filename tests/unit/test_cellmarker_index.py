"""CellMarker answers from a file, not from 2.5 million rows held in memory."""

import os
import sqlite3
import sys
import tempfile
import time
import zipfile

import pytest

from helpers.cellmarker import publish
from tooluniverse import cellmarker_tool
from tooluniverse.cellmarker_tool import CellMarkerTool

pytestmark = pytest.mark.unit


def ask(operation, **arguments):
    result = CellMarkerTool({"name": operation}).run(
        {"operation": operation, **arguments}
    )
    assert result["status"] == "success", result
    return result["data"]


def test_the_table_is_read_once_and_without_pandas(monkeypatch, tmp_path):
    cache = publish(monkeypatch, tmp_path, [{}, {"symbol": "CD3E"}])
    monkeypatch.setitem(sys.modules, "pandas", None)  # an import would fail
    built = []
    build = cellmarker_tool._build_index
    monkeypatch.setattr(
        cellmarker_tool, "_build_index", lambda *a: (built.append(1), build(*a))
    )

    assert ask("search_by_gene", gene_symbol="cd19")["total_records"] == 1
    assert ask("search_by_gene", gene_symbol="CD3E")["total_records"] == 1
    assert len(built) == 1
    assert [p.name for p in cache.iterdir()] == [cellmarker_tool._INDEX_NAME]


def test_searches_use_the_indexes(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, [{}])
    db = cellmarker_tool._open_index()
    selection = cellmarker_tool._Selection(db, cellmarker_tool._cells(db), "CD19")

    plan = db.execute(
        f"EXPLAIN QUERY PLAN SELECT id FROM record WHERE {selection.where}",
        selection.values,
    ).fetchall()

    assert not [step["detail"] for step in plan if step["detail"].startswith("SCAN")]


def test_a_failed_build_leaves_nothing_behind(monkeypatch, tmp_path):
    cache = publish(monkeypatch, tmp_path, [{}])

    def fail(lines, path):
        sqlite3.connect(path).execute("CREATE TABLE cell (id)")
        raise OSError("No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(cellmarker_tool, "_build_index", fail)
        result = CellMarkerTool({"name": "x"}).run(
            {"operation": "search_by_gene", "gene_symbol": "CD19"}
        )
    assert "No space left" in result["error"]
    assert not list(cache.iterdir())
    assert ask("search_by_gene", gene_symbol="CD19")["total_records"] == 1


def test_what_a_killed_build_left_is_removed_later(monkeypatch, tmp_path):
    cache = publish(monkeypatch, tmp_path, [{}])
    old, new = cache / "old.part", cache / "new.part"
    old.touch()
    new.touch()  # may belong to a process at work
    os.utime(old, (0, 0))

    assert ask("search_by_gene", gene_symbol="CD19")["total_records"] == 1
    assert not old.exists() and new.exists()


@pytest.mark.parametrize("content", [b"", b"not a database" * 100, "cut"])
def test_a_damaged_file_is_made_again(monkeypatch, tmp_path, content):
    cache = publish(monkeypatch, tmp_path, [{}] * 5000)
    ask("search_by_gene", gene_symbol="CD19")
    index = cache / cellmarker_tool._INDEX_NAME
    whole = index.read_bytes()
    index.write_bytes(whole[: len(whole) // 3] if content == "cut" else content)

    assert ask("search_by_gene", gene_symbol="CD19")["total_records"] == 5000


def test_an_old_file_is_renewed_if_the_site_answers(monkeypatch, tmp_path):
    cache = publish(monkeypatch, tmp_path, [{}])
    index = cache / cellmarker_tool._INDEX_NAME
    ask("search_by_gene", gene_symbol="CD19")
    os.utime(index, (0, 0))
    publish(monkeypatch, tmp_path, [{}, {}])
    assert ask("search_by_gene", gene_symbol="CD19")["total_records"] == 2

    def unreachable(path, timeout):
        raise RuntimeError("no answer")

    os.utime(index, (0, 0))
    monkeypatch.setattr(cellmarker_tool, "_download_marker_table", unreachable)
    assert ask("search_by_gene", gene_symbol="CD19")["total_records"] == 2
    assert time.time() - index.stat().st_mtime < 60  # not tried on every question


def test_quoted_lines_and_a_missing_last_line_end():
    lines = ["a\tb\r\n", '"x ""y""\tz"\t2\n', '"over\n', 'two"\t3\n', "\n", "p\tq"]
    assert list(cellmarker_tool._rows(iter(lines))) == [
        ["a", "b"],
        ['x "y"\tz', "2"],
        ["over\ntwo", "3"],
        ["p", "q"],
    ]


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="needs file owners")
def test_the_folder_is_the_users_own(monkeypatch, tmp_path):
    shared = tmp_path / "tmp"
    shared.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(shared))
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path / "home"))
    assert cellmarker_tool._data_folder() == str(tmp_path / "home" / "cellmarker")

    # A home folder that cannot be written.
    (tmp_path / "file").touch()
    monkeypatch.setenv("TOOLUNIVERSE_TMPDIR", str(tmp_path / "file"))
    fallback = cellmarker_tool._data_folder()
    assert os.path.dirname(fallback) == str(shared)
    assert os.stat(fallback).st_mode & 0o777 == 0o700

    os.chmod(fallback, 0o777)  # others could put a file there
    with pytest.raises(RuntimeError, match="TOOLUNIVERSE_TMPDIR"):
        cellmarker_tool._data_folder()
    os.rmdir(fallback)
    os.symlink(tmp_path, fallback)
    with pytest.raises(RuntimeError, match="another user"):
        cellmarker_tool._data_folder()


def test_an_earlier_versions_download_is_used_if_it_is_the_users(monkeypatch, tmp_path):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    earlier = tmp_path / "tooluniverse_cellmarker_all.zip"
    assert cellmarker_tool._earlier_download() is None
    earlier.write_bytes(b"<html>")
    assert cellmarker_tool._earlier_download() is None
    with zipfile.ZipFile(earlier, "w") as zf:
        zf.writestr("all_cell_marker.txt", "")
    assert cellmarker_tool._earlier_download() == str(earlier)
    if hasattr(os, "getuid"):
        monkeypatch.setattr(os, "getuid", lambda: -1)
        assert cellmarker_tool._earlier_download() is None


def test_values_are_cleaned_as_before(monkeypatch, tmp_path):
    publish(
        monkeypatch,
        tmp_path,
        [
            {"symbol": "", "marker": " 33D1 ", "gene_id": "", "year": "nan"},
            {"symbol": "NA", "marker": "33D1", "disease_category": "Disease"},
            {"disease_category": "Something new"},
        ],
    )

    first, second = ask("search_by_gene", gene_symbol="33d1")["records"]
    assert (first["cell_marker"], first["gene_id"], first["year"]) == ("33D1", "", "")
    assert second["cell_type"] == "Disease cell"
    # Both back the same marker for the same cell and tissue.
    assert first["supports"] == second["supports"] == 2
    # A marker without a curated symbol is not listed as a gene.
    cells = ask("search_by_cell_type", cell_name="B cell")
    assert cells["marker_genes"] == ["CD19"]
    assert cells["records"][2]["cell_type"] == ""


def test_cell_types_keep_the_order_of_the_table(monkeypatch, tmp_path):
    publish(
        monkeypatch,
        tmp_path,
        [
            {"cell_name": "T cell", "tissue_class": "Skin"},
            {"cell_name": "B cell"},
            {"cell_name": "T cell", "tissue_class": "Blood"},
            {"cell_name": "Fat cell", "species": "Mouse"},
        ],
    )

    assert ask("list_cell_types")["cell_types"] == [
        {"cell_name": "T cell", "tissue_class": "Skin"},
        {"cell_name": "B cell", "tissue_class": "Bone"},
    ]
