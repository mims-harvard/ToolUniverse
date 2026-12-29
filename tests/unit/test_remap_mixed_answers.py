"""ReMap mixes the answers of queries that overlap in time; such an answer is refused.

Live 2026-12-28: chr1, chrX and chrM asked together gave each region the peaks of the
others, with HTTP 200.
"""

import threading
import time
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.remap_tool import ReMapRESTTool

pytestmark = pytest.mark.unit


def _answer(*chroms, size=None, start=1500, code=200):
    response = MagicMock(status_code=code)
    response.json.return_value = {
        "size": len(chroms) if size is None else size,
        "peaks": [
            {
                "peakValues": {
                    "chrom": c,
                    "chromStart": start,
                    "chromEnd": start + 10,
                    "name": {"TF": "CTCF"},
                }
            }
            for c in chroms
        ],
    }
    return response


def _run(*answers):
    tool = ReMapRESTTool({"name": "t", "fields": {}, "parameter": {}})
    with (
        patch.object(tool.session, "get", side_effect=answers) as get,
        patch("tooluniverse.remap_tool.time.sleep"),
    ):
        return tool._get_peaks_in_region({"region": "chr1:1000-2000"}), get.call_count


@pytest.mark.parametrize(
    "mixed",
    [
        _answer("chr1", "chrX"),
        _answer("chr1", size=5),
        _answer("chr1", start=900000),
        _answer(code=500),
    ],
    ids=["another chromosome", "another count", "another place", "HTTP 500"],
)
def test_a_mixed_answer_is_asked_again(mixed):
    result, calls = _run(mixed, _answer("chr1", "chr1"))
    assert calls == 2
    assert result["status"] == "success"
    assert result["data"]["peak_count"] == 2


def test_an_answer_that_stays_mixed_is_an_error():
    result, calls = _run(*[_answer("chrX")] * 4)
    assert calls == 4
    assert result["status"] == "error"
    assert "mixed" in result["error"]


def test_one_query_at_a_time():
    running, most = [0], [0]

    def get(*_args, **_kwargs):
        running[0] += 1
        most[0] = max(most[0], running[0])
        time.sleep(0.02)
        running[0] -= 1
        return _answer("chr1")

    def ask():
        tool = ReMapRESTTool({"name": "t", "fields": {}, "parameter": {}})
        with patch.object(tool.session, "get", side_effect=get):
            tool._get_peaks_in_region({"region": "chr1:1000-2000"})

    threads = [threading.Thread(target=ask) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert most[0] == 1
