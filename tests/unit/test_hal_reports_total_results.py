"""HAL must disclose how many documents matched, not just return a page.

HAL's Solr API answers `response.numFound` -- the total number of documents
matching the query -- alongside the `rows` it returns (capped at 100). The
pre-fix wrapper returned a bare Python list of the page and dropped numFound
entirely, so a caller shown 10 of 3,223 hits had no way to tell a page from
the whole result set. That is the row-axis silent failure #824 swept across
the catalogue but did not reach HAL.

The fix wraps the documents in the standard envelope with a metadata block
reporting total_results, returned, truncated and has_more. These tests mock
the HAL response so they are deterministic; the numFound value mirrors a live
'CRISPR' search measured on 2026-12-13 (3,223 hits).
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.hal_tool import HALTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]


def _config():
    configs = json.loads(
        (ROOT / "src/tooluniverse/data/hal_tools.json").read_text()
    )
    return next(c for c in configs if c["name"] == "HAL_search_archive")


def _fake_response():
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "response": {
            "numFound": 3223,
            "docs": [
                {
                    "title_s": ["A CRISPR paper"],
                    "authFullName_s": ["Jane Doe"],
                    "producedDateY_i": 2021,
                    "uri_s": "https://hal.science/hal-00000001",
                    "doiId_s": "10.1000/x",
                    "abstract_s": ["An abstract."],
                    "source_s": "HAL",
                }
            ],
        }
    }
    return resp


def test_result_set_total_is_reported():
    tool = HALTool(_config())
    with patch("tooluniverse.hal_tool.requests.get", return_value=_fake_response()):
        out = tool.run({"query": "CRISPR", "max_results": 1})
    # Pre-fix this was a bare list and had no metadata at all.
    assert isinstance(out, dict), "HAL must return an envelope, not a bare list"
    assert out["status"] == "success"
    meta = out["metadata"]
    assert meta["total_results"] == 3223
    assert meta["returned"] == 1
    assert meta["truncated"] is True
    assert meta["has_more"] is True
    # The documents are still present, under results.
    assert out["results"][0]["title"] == "A CRISPR paper"


def test_complete_result_set_is_not_truncated():
    """When numFound equals the page size nothing was cut."""
    resp = _fake_response()
    resp.json.return_value["response"]["numFound"] = 1
    tool = HALTool(_config())
    with patch("tooluniverse.hal_tool.requests.get", return_value=resp):
        out = tool.run({"query": "CRISPR", "max_results": 1})
    assert out["metadata"]["total_results"] == 1
    assert out["metadata"]["truncated"] is False
    assert out["metadata"]["has_more"] is False
