"""A GEO Series with no suppl/filelist.txt reported its files as absent.

geo_list_supplementary_files read a Series only from suppl/filelist.txt and
answered ``status: error, "No supplementary filelist found ... (HTTP 404)"``
when that file is missing. Measured over 15 real Series on 2026-12-29, 5 of
them (GSE68086, GSE75748, GSE103322, GSE121212, GSE131907) have no
filelist.txt while their suppl/ directory lists 1 to 6 downloadable files --
GSE131907 alone lists 6, including the 2.9G normalized matrix. The directory
listing, the route Samples already used, is read instead, and it also prints
each file's date and rounded size, both of which were dropped.

No network: the two FTP-over-HTTPS responses are faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.geo_tool import GEORESTTool

pytestmark = pytest.mark.unit


SUPPL_LISTING = """<html><body>
<h1>Index of /geo/series/GSE131nnn/GSE131907/suppl</h1>
<pre>Name                        Last modified      Size  <hr>\
<a href="/geo/series/GSE131nnn/GSE131907/">Parent Directory</a>              -
<a href="GSE131907_Lung_Cancer_Feature_Summary.xlsx">\
GSE131907_Lung_Cancer_Feature_Summary.xlsx</a> 2021-01-18 22:37   19K
<a href="GSE131907_Lung_Cancer_raw_UMI_matrix.txt.gz">\
GSE131907_Lung_Cancer_raw_UMI_matrix.txt.gz</a> 2019-05-29 12:17  2.9G
<hr></pre>
<a href="https://www.hhs.gov/vulnerability-disclosure-policy/index.html">\
HHS Vulnerability Disclosure</a>
</body></html>"""


def _response(status_code, text):
    return SimpleNamespace(
        status_code=status_code,
        text=text,
        raise_for_status=lambda: None,
    )


def _tool():
    return GEORESTTool(
        {
            "name": "geo_list_supplementary_files",
            "fields": {"mode": "supplementary_files"},
            "parameter": {"properties": {}, "required": ["accession"]},
        }
    )


@pytest.fixture
def no_filelist(monkeypatch):
    """filelist.txt answers 404; the suppl/ directory lists two files."""
    asked = []

    def fake_get(url, **kwargs):
        asked.append(url)
        if url.endswith("filelist.txt"):
            return _response(404, "Object not found!")
        return _response(200, SUPPL_LISTING)

    monkeypatch.setattr("tooluniverse.geo_tool.requests.get", fake_get)
    return asked


def test_series_without_a_filelist_returns_the_files_the_directory_lists(
    no_filelist,
):
    result = _tool().run({"accession": "GSE131907"})

    assert result["status"] == "success", result
    names = [f["name"] for f in result["data"]["files"]]
    assert names == [
        "GSE131907_Lung_Cancer_Feature_Summary.xlsx",
        "GSE131907_Lung_Cancer_raw_UMI_matrix.txt.gz",
    ]
    assert result["data"]["file_count"] == 2
    # The directory listing was read only after filelist.txt answered 404.
    assert no_filelist[0].endswith("/suppl/filelist.txt")


def test_the_directory_listing_route_is_disclosed(no_filelist):
    result = _tool().run({"accession": "GSE131907"})

    note = result["data"]["note"]
    assert "filelist.txt" in note
    assert "rounded" in note


def test_the_size_and_date_the_listing_prints_are_kept(no_filelist):
    files = _tool().run({"accession": "GSE131907"})["data"]["files"]

    assert files[0]["size"] == "19K"
    assert files[0]["modified"] == "2021-01-18 22:37"
    assert files[1]["size"] == "2.9G"


def test_only_the_files_are_listed_not_the_parent_or_policy_links(no_filelist):
    files = _tool().run({"accession": "GSE131907"})["data"]["files"]

    assert all(not f["name"].startswith(("/", "http")) for f in files)


def test_a_series_with_neither_route_is_still_an_error(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.geo_tool.requests.get",
        lambda url, **kwargs: _response(404, "Object not found!"),
    )

    result = _tool().run({"accession": "GSE3"})

    assert result["status"] == "error"
    assert "filelist.txt" in result["error"]
    assert "directory listing" in result["error"]
