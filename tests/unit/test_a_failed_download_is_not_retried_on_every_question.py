"""A download that failed was paid for again by every following call.

cellmarker builds its marker index on first use. When the download of the
bulk table is slow or refused, every call paid the wait again: eight declared
examples at a 180 s read timeout, each retried three times by the session
adapter, cannot finish inside the weekly sweep's 600 s per category -- which
is why run 52238880971 reported cellmarker as a TIMEOUT rather than as four
tools saying the table could not be fetched. The same multiplication hits
anyone whose first few questions arrive together.

Only the download is remembered. A build that fails after the bytes have
arrived -- no space for the SQLite file, a truncated zip -- costs seconds,
and `test_a_failed_build_leaves_nothing_behind` in test_cellmarker_index.py
requires the next question to try again. That case must keep working.
"""

import sqlite3
import time

import pytest

from helpers.cellmarker import publish
from tooluniverse import cellmarker_tool
from tooluniverse.cellmarker_tool import CellMarkerTool

pytestmark = pytest.mark.unit


def ask():
    return CellMarkerTool({"name": "x"}).run(
        {"operation": "search_by_gene", "gene_symbol": "CD19"}
    )


@pytest.fixture(autouse=True)
def _forget():
    cellmarker_tool._download_failure = None
    yield
    cellmarker_tool._download_failure = None


def test_a_failed_download_is_not_fetched_again_by_the_next_question(
    monkeypatch, tmp_path
):
    publish(monkeypatch, tmp_path, [{}])
    tries = []

    def unreachable(path, timeout):
        tries.append(timeout)
        raise OSError("connect timed out")

    monkeypatch.setattr(cellmarker_tool, "_download_marker_table", unreachable)
    first = ask()
    assert first["status"] == "error"
    assert "connect timed out" in first["error"]

    for _ in range(7):  # the other seven declared examples of this category
        again = ask()
        assert again["status"] == "error"
        assert "connect timed out" in again["error"]
        # And the caller is told why there was no second attempt.
        assert "moments ago" in again["error"]
    assert len(tries) == 1, f"the table was fetched {len(tries)} times, not once"


def test_the_memory_expires_so_a_brief_outage_does_not_hide_the_tool(
    monkeypatch, tmp_path
):
    publish(monkeypatch, tmp_path, [{}])
    cellmarker_tool._download_failure = (
        time.time() - cellmarker_tool._DOWNLOAD_FAILURE_TTL - 1,
        OSError("an outage that is over"),
    )
    assert ask()["status"] == "success"
    assert cellmarker_tool._download_failure is None


def test_a_build_that_fails_after_the_download_is_tried_again(monkeypatch, tmp_path):
    """The existing behaviour this must not change: the bytes are already
    here, so the next question costs nothing extra and should retry."""
    cache = publish(monkeypatch, tmp_path, [{}])

    def fail(lines, path):
        sqlite3.connect(path).execute("CREATE TABLE cell (id)")
        raise OSError("No space left on device")

    with monkeypatch.context() as broken:
        broken.setattr(cellmarker_tool, "_build_index", fail)
        assert "No space left" in ask()["error"]
    assert not list(cache.iterdir())
    assert cellmarker_tool._download_failure is None, (
        "a local build failure is not a download failure and must not be "
        "remembered as one"
    )
    assert ask()["status"] == "success"
