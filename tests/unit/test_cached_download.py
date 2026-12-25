"""Bulk files stay on disk; a process does not keep the parsed table."""

import os
import time
from unittest.mock import MagicMock

import pytest
import requests

from tooluniverse import bugsigdb_tool, cached_download, gencc_tool

pytestmark = pytest.mark.unit


@pytest.fixture
def site(monkeypatch, tmp_path):
    """A site whose answer can be changed; it counts the downloads."""
    site = MagicMock(text="one", error=None, downloads=0)

    def get(url, **kwargs):
        site.downloads += 1
        response = MagicMock()
        response.__enter__.return_value = response
        response.raise_for_status.side_effect = site.error
        response.iter_content.return_value = [site.text.encode()]
        return response

    monkeypatch.setattr(cached_download.requests, "get", get)
    monkeypatch.setattr(cached_download, "get_user_cache_dir", lambda: str(tmp_path))
    return site


def fetch(expect=None):
    return cached_download.cached_download("https://x", "x.csv", 3600, 5, expect=expect)


def test_a_fresh_copy_is_used_and_an_old_one_replaced(site):
    path = fetch()
    site.text = "two"
    assert fetch() == path
    assert open(path).read() == "one"

    old = time.time() - 3601
    os.utime(path, (old, old))
    assert open(fetch()).read() == "two"
    assert site.downloads == 2


def test_a_failed_download_is_raised_and_leaves_no_file(site, tmp_path):
    site.error = requests.HTTPError("503")
    with pytest.raises(requests.HTTPError):
        fetch()
    assert not list((tmp_path / "downloads").iterdir())


def test_without_a_writable_home_the_temporary_folder_is_used(
    site, monkeypatch, tmp_path
):
    (tmp_path / "file").write_text("")
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(
        cached_download, "get_user_cache_dir", lambda: str(tmp_path / "file")
    )
    monkeypatch.setattr(
        cached_download.tempfile, "gettempdir", lambda: str(tmp_path / "tmp")
    )
    assert fetch() == str(tmp_path / "tmp" / "x.csv")


def test_rows_are_read_one_by_one(site):
    """Parsed at once, the tables took 250 and 450 MB in every process."""
    site.text = "# banner\na,b,c,d,e,f,g\n1,2,3,4,5,6,7\n"
    rows = bugsigdb_tool.BugSigDBTool({"name": "x"})._load_rows()
    assert iter(rows) is rows
    assert [row["g"] for row in rows] == ["7"]

    site.text = "gene_symbol\tdisease_title\nBRCA2\tcancer\n"
    records = gencc_tool._gencc_records()
    assert iter(records) is records
    assert [r["gene_symbol"] for r in records] == ["BRCA2"]


def test_a_page_in_place_of_the_table_is_not_a_table_of_no_rows(site, tmp_path):
    """A provider under maintenance answers 200 with HTML, which parses as no rows."""
    site.text = "<!DOCTYPE html><html>Service Unavailable</html>"
    with pytest.raises(ValueError, match="gene_symbol"):
        fetch(expect="gene_symbol")
    assert not os.path.exists(tmp_path / "downloads" / "x.csv")

    site.text = "gene_symbol\tdisease_title\nBRCA2\tcancer\n"
    assert open(fetch(expect="gene_symbol")).read().startswith("gene_symbol")


def test_a_cached_file_that_is_not_the_table_is_fetched_again(site, tmp_path):
    path = fetch()
    with open(path, "w") as file:
        file.write("<html>Service Unavailable</html>")
    site.text = "gene_symbol\nBRCA2\n"
    assert open(fetch(expect="gene_symbol")).read() == site.text
    assert site.downloads == 2


def test_each_file_has_its_own_lock(site, tmp_path):
    """A download takes minutes; another provider's table must not wait for it."""
    fetch()
    cached_download.cached_download("https://y", "y.csv", 3600, 5)
    folder = str(tmp_path / "downloads")
    locks = {key for key in cached_download._LOCKS if key.startswith(folder)}
    assert len(locks) == 2
