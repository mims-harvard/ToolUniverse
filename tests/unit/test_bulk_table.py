"""Bulk tables are answered from an SQLite file; a process does not keep them."""

import os
import tempfile
import time

import pytest
import requests

from helpers.bulk_table import publish
from tooluniverse import bulk_table, gencc_tool
from tooluniverse.bugsigdb_tool import BugSigDBTool
from tooluniverse.bulk_table import BulkTable
from tooluniverse.gencc_tool import GenCCTool

pytestmark = pytest.mark.unit

TABLE = '# banner, with commas\ngene,note\nTP53,"two\nlines, one ""cell"""\nBRCA2,\n'


def _table(**changes):
    settings = {
        "name": "t",
        "url": "https://x",
        "required": ("gene",),
        "keys": {"gene_lower": lambda r: r["gene"].lower()},
        "max_age": 3600,
        "timeout": 5,
        "indexed": ("gene_lower",),
        **changes,
    }
    return BulkTable(**settings)


def _genes(table):
    with table.open() as rows:
        return [row["gene"] for row in rows.find()[1]]


def _make_old(folder):
    old = time.time() - 3601
    for path in (folder / "tables").iterdir():
        os.utime(path, (old, old))


def test_rows_come_back_as_the_source_has_them(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, TABLE)
    with _table().open() as rows:
        tp53 = {"gene": "TP53", "note": 'two\nlines, one "cell"'}
        brca2 = {"gene": "BRCA2", "note": ""}
        assert rows.find() == (2, [tp53, brca2])
        assert rows.find("gene_lower = ?", ["tp53"]) == (1, [tp53])
        assert rows.find(limit=1, offset=1) == (2, [brca2])
        assert list(
            rows.select("gene_lower, count(*)", then="GROUP BY gene_lower")
        ) == [("brca2", 1), ("tp53", 1)]


def test_the_source_is_read_once_for_all_processes(monkeypatch, tmp_path):
    provider = publish(monkeypatch, tmp_path, TABLE)
    assert _genes(_table()) == _genes(_table()) == ["TP53", "BRCA2"]
    assert len(provider.requests) == 1
    assert [p.name for p in (tmp_path / "tables").iterdir()] == [_table().file_name]


def test_an_old_copy_is_renewed_only_when_the_source_changed(monkeypatch, tmp_path):
    provider = publish(monkeypatch, tmp_path, TABLE)
    table = _table()
    _genes(table)
    built = []
    build = table._build
    monkeypatch.setattr(table, "_build", lambda *a: (built.append(1), build(*a)))

    _make_old(tmp_path)
    assert _genes(table) == ["TP53", "BRCA2"]
    assert _genes(table) == ["TP53", "BRCA2"]
    assert (len(provider.requests), built) == (2, [])

    provider.text = "gene,note\nMLH1,\n"
    _make_old(tmp_path)
    assert _genes(table) == ["MLH1"]
    assert built == [1]


@pytest.mark.parametrize(
    "text, lost, message",
    [
        (TABLE, 3, "bytes"),
        ("gene,note\nTP53,a\nBRC", 0, "breaks off"),
        ("gene,note\n", 0, "no rows"),
        ("<html>Down for maintenance</html>", 0, "expected table"),
        ("symbol,note\nTP53,a\n", 0, "no header with gene"),
    ],
)
def test_what_is_not_the_whole_table_is_refused(
    monkeypatch, tmp_path, text, lost, message
):
    provider = publish(monkeypatch, tmp_path, text)
    provider.lost = lost
    with pytest.raises(RuntimeError, match=message):
        _genes(_table())
    assert not list((tmp_path / "tables").iterdir())

    provider.text, provider.lost = TABLE, 0
    assert _genes(_table()) == ["TP53", "BRCA2"]


def test_a_damaged_file_is_made_again(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, TABLE)
    _genes(_table())
    (tmp_path / "tables" / _table().file_name).write_bytes(b"not a database" * 99)
    assert _genes(_table()) == ["TP53", "BRCA2"]


@pytest.mark.parametrize("obstacle", ["no folder", "read-only", "disk full"])
def test_without_a_usable_cache_folder_the_process_has_its_own(
    monkeypatch, tmp_path, obstacle
):
    provider = publish(monkeypatch, tmp_path / "cache", TABLE)
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    shared = str(tmp_path / "cache" / "tables")
    if obstacle == "no folder":
        (tmp_path / "cache").write_text("a file")
    elif obstacle == "read-only":
        os.makedirs(shared)
        os.chmod(shared, 0o500)
    else:
        replace = os.replace

        def full(source, target):
            if source.startswith(shared):
                raise OSError("No space left on device")
            replace(source, target)

        monkeypatch.setattr(bulk_table.os, "replace", full)
    asked = 2 if obstacle == "disk full" else 1

    assert _genes(_table()) == ["TP53", "BRCA2"]
    assert _genes(_table()) == ["TP53", "BRCA2"]
    assert len(provider.requests) == asked
    assert bulk_table._own_folder.startswith(str(tmp_path / "tmp"))
    if obstacle == "read-only":
        os.chmod(shared, 0o700)


def test_a_refusal_that_passes_is_asked_again(monkeypatch, tmp_path):
    provider = publish(monkeypatch, tmp_path, TABLE)
    provider.refusals = 2
    assert _genes(_table()) == ["TP53", "BRCA2"]
    assert len(provider.requests) == 3

    provider.refusals = 3
    with pytest.raises(requests.HTTPError):
        _genes(_table(name="another"))


def test_an_unreachable_provider_is_reported(monkeypatch, tmp_path):
    provider = publish(monkeypatch, tmp_path, TABLE)
    provider.error = requests.ConnectionError("no route")
    with pytest.raises(requests.ConnectionError):
        _genes(_table())
    assert len(provider.requests) == 3  # and not again for another folder


def test_what_a_killed_process_left_is_removed_later(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, TABLE)
    folder = tmp_path / "tables"
    folder.mkdir()
    (folder / "old.part").touch()
    os.utime(folder / "old.part", (0, 0))
    (folder / "new.part").touch()
    _genes(_table())
    assert {p.name for p in folder.iterdir()} == {"new.part", _table().file_name}


@pytest.mark.parametrize(
    "tool, arguments",
    [
        (GenCCTool, {"operation": "search_gene", "gene_symbol": "BRCA2"}),
        (GenCCTool, {"operation": "search_disease", "disease": "cancer"}),
        (GenCCTool, {"operation": "get_classifications"}),
        (BugSigDBTool, {"operation": "search_signatures", "taxon": "Prevotella"}),
        (BugSigDBTool, {"operation": "list_conditions"}),
    ],
)
def test_an_error_page_is_an_error_not_nothing_found(
    monkeypatch, tmp_path, tool, arguments
):
    publish(monkeypatch, tmp_path, "<html>Down for maintenance</html>")
    result = tool({"name": "x", "parameter": {}}).run(arguments)
    assert result["status"] == "error"
    assert "expected table" in result["error"]


GENCC = (
    "gene_symbol\tsubmitted_as_hgnc_symbol\tdisease_curie\tdisease_title\t"
    "disease_original_curie\tclassification_title\tsubmitter_title\n"
    "GBA1\tGBA\tMONDO:1\tGaucher disease\tOMIM:1\tStrong\tClinGen\n"
    "BRCA2\tBRCA2\tMONDO:2\tbreast-ovarian cancer, familial\tOMIM:2\tDefinitive\tAmbry\n"
    "BRCA2\tBRCA2\tMONDO:2\tbreast-ovarian cancer, familial\tOMIM:2\tLimited\tClinGen\n"
)


@pytest.mark.parametrize(
    "arguments, found",
    [
        ({"gene_symbol": "gba"}, ["GBA1"]),
        ({"gene_symbol": "BRCA2", "classification": "limited"}, ["BRCA2"]),
        ({"disease": "Breast Cancer"}, ["BRCA2", "BRCA2"]),
        ({"disease": "omim:1"}, ["GBA1"]),
        ({"disease": "breast cancer", "classification": "strong"}, []),
        ({"disease": "%"}, []),
    ],
)
def test_gencc_searches(monkeypatch, tmp_path, arguments, found):
    publish(monkeypatch, tmp_path, GENCC)
    operation = "search_gene" if "gene_symbol" in arguments else "search_disease"
    result = GenCCTool({"name": "x", "parameter": {}}).run(
        {"operation": operation, **arguments}
    )
    assert [r["gene_symbol"] for r in result["data"]["submissions"]] == found


def test_questions_that_name_a_gene_or_nothing_use_an_index(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, GENCC)
    with gencc_tool._TABLE.open() as table:
        for columns, where in (
            ("id", gencc_tool._GENE_IS.replace("?", "'X'")),
            ("count(DISTINCT gene)", "1"),
            ("count(classification), count(submitter)", "1"),
        ):
            query = f"EXPLAIN QUERY PLAN SELECT {columns} FROM key WHERE {where}"
            steps = [step[3] for step in table._db.execute(query)]
            assert any("INDEX key_" in step for step in steps), steps


def test_gencc_summary_filters(monkeypatch, tmp_path):
    publish(monkeypatch, tmp_path, GENCC)
    data = GenCCTool({"name": "x", "parameter": {}}).run(
        {
            "operation": "get_classifications",
            "disease": "breast cancer",
            "submitter": "clingen",
        }
    )["data"]
    assert data["total_submissions"] == data["unique_genes"] == 1
    assert data["classifications"][0]["classification"] == "Limited"
    assert data["top_submitters"] == [{"name": "ClinGen", "count": 1}]
