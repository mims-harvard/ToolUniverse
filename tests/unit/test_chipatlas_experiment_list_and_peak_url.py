"""Two ChIP-Atlas answers that said "success" without answering.

1. ``ChIPAtlas_get_experiments`` promised "experiment details with SRX/ERX/DRX
   IDs" and returned a fixed instructional message with no experiment in it,
   under ``status: success``. ``limit`` was read into a discarded expression,
   and ``_get_colocalization`` told callers to "Query ChIPAtlas_get_experiments
   first to find tissue classes for an antigen" -- something that answer could
   not do. experimentList.tab really is 344 MB, but antigenList.tab and
   celltypeList.tab are ~10 MB each and carry every experiment ID per antigen
   and per cell type; measured live on 2026-12-29, hg38 CTCF+CTCFL is 2448
   experiments and hg38 K-562 is 10,623.

2. ``ChIPAtlas_get_peak_data`` built a download URL from its arguments and
   returned it as a success without ever checking it, so an experiment
   ChIP-Atlas does not hold in the requested genome came back as a working
   link. Measured live on 2026-12-29:
   ``.../hg19/eachData/bw/SRX097088.bw`` answers HTTP 200 and
   ``.../hg19/eachData/bw/SRX999999999.bw`` answers HTTP 404.

No network: the index table and the HEAD response are faked.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.chipatlas_tool import ChIPAtlasTool

pytestmark = pytest.mark.unit


# Genome | Antigen_class | Antigen | Num_data | comma-separated experiment IDs
ANTIGEN_LIST = "\n".join(
    [
        "hg38\tTFs and others\tCTCF\t3\tSRX000001,SRX000002,SRX000003",
        "hg38\tTFs and others\tCTCFL\t1\tSRX000004",
        "hg38\tTFs and others\tGATA1\t1\tSRX000005",
        "mm10\tTFs and others\tCTCF\t1\tSRX000006",
    ]
)

CELL_TYPE_LIST = "\n".join(
    [
        "hg38\tBlood\tK-562\t2\tSRX000010,SRX000011",
        "hg38\tBlood\tJurkat\t1\tSRX000012",
    ]
)


def _tool(operation):
    return ChIPAtlasTool(
        {
            "name": f"ChIPAtlas_{operation}",
            "fields": {"operation": operation},
            "parameter": {"properties": {}, "required": []},
        }
    )


@pytest.fixture
def index(monkeypatch):
    def fake_table(url):
        if url.endswith("antigenList.tab"):
            return ANTIGEN_LIST
        if url.endswith("celltypeList.tab"):
            return CELL_TYPE_LIST
        raise AssertionError(f"unexpected table {url}")

    monkeypatch.setattr("tooluniverse.chipatlas_tool._table", fake_table)


def test_listing_by_antigen_returns_experiment_ids(index):
    result = _tool("get_experiment_list").run(
        {"operation": "get_experiment_list", "genome": "hg38", "antigen": "CTCF"}
    )

    assert result["status"] == "success"
    data = result["data"]
    # On origin/main there is no "experiments" key at all -- the payload was
    # {"message", "metadata_file_url", "web_search_url", "file_size",
    #  "total_experiments": "433,000+", "filters_requested", "recommendation"}.
    assert [e["experiment_id"] for e in data["experiments"]] == [
        "SRX000001",
        "SRX000002",
        "SRX000003",
        "SRX000004",
    ]
    assert data["total_experiments"] == 4
    # The substring match pulls in CTCFL, and each record says which entry it
    # came from rather than letting the caller assume the asked-for antigen.
    assert data["index_entries_matched"] == ["CTCF", "CTCFL"]
    assert data["experiments"][-1]["antigen"] == "CTCFL"
    # The other genome's row is not mixed in.
    assert all(e["genome"] == "hg38" for e in data["experiments"])


def test_limit_reaches_the_answer_and_the_rest_is_disclosed(index):
    """On main `limit` was read into an expression whose value was dropped."""
    result = _tool("get_experiment_list").run(
        {
            "operation": "get_experiment_list",
            "genome": "hg38",
            "antigen": "CTCF",
            "limit": 2,
        }
    )

    data = result["data"]
    assert [e["experiment_id"] for e in data["experiments"]] == [
        "SRX000001",
        "SRX000002",
    ]
    assert data["returned"] == 2
    assert data["total_experiments"] == 4
    assert data["has_more"] is True
    assert data["truncated"] is True
    assert data["next_offset"] == 2

    page_two = _tool("get_experiment_list").run(
        {
            "operation": "get_experiment_list",
            "genome": "hg38",
            "antigen": "CTCF",
            "limit": 2,
            "offset": 2,
        }
    )
    assert [e["experiment_id"] for e in page_two["data"]["experiments"]] == [
        "SRX000003",
        "SRX000004",
    ]
    assert page_two["data"]["has_more"] is False


def test_listing_by_cell_type_returns_its_experiments(index):
    result = _tool("get_experiment_list").run(
        {"operation": "get_experiment_list", "genome": "hg38", "cell_type": "K-562"}
    )

    data = result["data"]
    assert [e["experiment_id"] for e in data["experiments"]] == [
        "SRX000010",
        "SRX000011",
    ]
    assert data["experiments"][0]["cell_type_class"] == "Blood"


def test_no_filter_is_refused_rather_than_answered_with_a_message(index):
    result = _tool("get_experiment_list").run(
        {"operation": "get_experiment_list", "genome": "hg38"}
    )

    assert result["status"] == "error"
    assert "antigen" in result["error"] and "cell_type" in result["error"]


def test_an_unknown_antigen_is_an_empty_list_not_a_message(index):
    result = _tool("get_experiment_list").run(
        {"operation": "get_experiment_list", "genome": "hg38", "antigen": "NOSUCHTF"}
    )

    assert result["status"] == "success"
    assert result["data"]["experiments"] == []
    assert result["data"]["total_experiments"] == 0
    assert result["data"]["index_entries_matched"] == []


def _head(status_code, headers=None):
    def fake_head(url, timeout=None, allow_redirects=None):
        return SimpleNamespace(status_code=status_code, headers=headers or {}, url=url)

    return fake_head


def test_a_peak_file_that_exists_is_confirmed_with_its_size(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.chipatlas_tool.requests.head",
        _head(200, {"Content-Length": "118489656"}),
    )

    result = _tool("get_peak_data").run(
        {
            "operation": "get_peak_data",
            "experiment_id": "SRX097088",
            "genome": "hg19",
            "format": "bigwig",
        }
    )

    assert result["status"] == "success"
    assert result["data"]["url"].endswith("/hg19/eachData/bw/SRX097088.bw")
    assert result["data"]["file_exists"] is True
    assert result["data"]["file_size_bytes"] == 118489656


def test_a_peak_file_chipatlas_does_not_serve_is_not_a_download_link(monkeypatch):
    monkeypatch.setattr("tooluniverse.chipatlas_tool.requests.head", _head(404))

    result = _tool("get_peak_data").run(
        {
            "operation": "get_peak_data",
            "experiment_id": "SRX999999999",
            "genome": "hg19",
            "format": "bigwig",
        }
    )

    # On origin/main this was {"status": "success", ... "url": ".../
    # SRX999999999.bw", "message": "Use this URL to download peak data"}.
    assert result["status"] == "error"
    assert "SRX999999999" in result["error"]
    assert "hg19" in result["error"]


def test_an_unreachable_check_is_not_reported_as_a_missing_file(monkeypatch):
    import requests

    def boom(url, timeout=None, allow_redirects=None):
        raise requests.exceptions.ConnectionError("no route")

    monkeypatch.setattr("tooluniverse.chipatlas_tool.requests.head", boom)

    result = _tool("get_peak_data").run(
        {
            "operation": "get_peak_data",
            "experiment_id": "SRX097088",
            "genome": "hg19",
            "format": "bigwig",
        }
    )

    assert result["status"] == "error"
    assert "Could not reach ChIP-Atlas" in result["error"]
