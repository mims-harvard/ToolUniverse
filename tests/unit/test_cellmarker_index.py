"""CellMarker answers from a file, not from 2.5 million rows held in memory."""

import sqlite3
import sys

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
    publish(monkeypatch, tmp_path, [{}, {"symbol": "CD3E"}])
    monkeypatch.setitem(sys.modules, "pandas", None)  # an import would fail
    built = []
    build = cellmarker_tool._build_index
    monkeypatch.setattr(
        cellmarker_tool, "_build_index", lambda *a: (built.append(1), build(*a))
    )

    assert ask("search_by_gene", gene_symbol="cd19")["total_records"] == 1
    assert ask("search_by_gene", gene_symbol="CD3E")["total_records"] == 1
    assert len(built) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "all_cell_marker.zip",
        "markers.sqlite",
    ]


def test_searches_use_the_indexes(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, [{}])
    db = cellmarker_tool._open_index()
    selection = cellmarker_tool._Selection(db, cellmarker_tool._cells(db), "CD19")

    plan = db.execute(
        f"EXPLAIN QUERY PLAN SELECT id FROM record WHERE {selection.where}",
        selection.values,
    ).fetchall()

    assert not [step["detail"] for step in plan if step["detail"].startswith("SCAN")]


def test_an_interrupted_build_leaves_nothing_behind(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, [{}])

    def fail(lines, path):
        sqlite3.connect(path).execute("CREATE TABLE cell (id)")
        raise OSError("No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(cellmarker_tool, "_build_index", fail)
        result = CellMarkerTool({"name": "x"}).run(
            {"operation": "search_by_gene", "gene_symbol": "CD19"}
        )
    assert "No space left" in result["error"]
    assert [p.name for p in tmp_path.iterdir()] == ["all_cell_marker.zip"]
    assert ask("search_by_gene", gene_symbol="CD19")["total_records"] == 1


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
