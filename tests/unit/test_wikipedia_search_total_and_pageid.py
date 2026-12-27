"""Wikipedia_search dropped the true match total, the page IDs and pagination.

The MediaWiki search response carries ``query.searchinfo.totalhits`` (the full
size of the result set), a ``pageid`` on every row, and a ``continue.sroffset``
cursor for the next page. The tool reported ``total_results`` = len(results)
and nothing else, so a 3-row page of a 1,276-match query was indistinguishable
from the whole answer, the stable page id that get_content/get_summary resolve
to was dropped, and there was no way to page. The payload below is trimmed from
the live en.wikipedia response for ``CRISPR``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.wikipedia_tool import WikipediaSearchTool

pytestmark = pytest.mark.unit

PAYLOAD = {
    "batchcomplete": "",
    "continue": {"sroffset": 3, "continue": "-||"},
    "query": {
        "searchinfo": {"totalhits": 1276, "suggestion": "crisp"},
        "search": [
            {
                "ns": 0,
                "title": "CRISPR",
                "pageid": 2146034,
                "size": 116868,
                "wordcount": 13108,
                "snippet": "CRISPR ...",
                "timestamp": "2026-12-04T22:15:52Z",
            },
            {
                "ns": 0,
                "title": "Cas9",
                "pageid": 42134185,
                "size": 20000,
                "wordcount": 2500,
                "snippet": "Cas9 ...",
                "timestamp": "2026-11-01T00:00:00Z",
            },
            {
                "ns": 0,
                "title": "CRISPR gene editing",
                "pageid": 51015097,
                "size": 30000,
                "wordcount": 4000,
                "snippet": "CRISPR gene editing ...",
                "timestamp": "2026-10-01T00:00:00Z",
            },
        ],
    },
}


def _run(arguments):
    response = MagicMock(status_code=200)
    response.json.return_value = PAYLOAD
    tool = WikipediaSearchTool({"name": "Wikipedia_search"})
    with patch(
        "tooluniverse.wikipedia_tool.requests.get", return_value=response
    ) as get:
        return tool.run(arguments), get


def test_true_match_total_is_surfaced_not_the_page_size():
    result, _ = _run({"query": "CRISPR", "limit": 3})
    # The page size and the full match set are two different numbers.
    assert result["returned"] == 3
    assert result["total_results"] == 3
    assert result["total_hits"] == 1276
    assert result["suggestion"] == "crisp"


def test_pageid_is_returned_for_every_row():
    result, _ = _run({"query": "CRISPR", "limit": 3})
    assert [row["pageid"] for row in result["results"]] == [
        2146034,
        42134185,
        51015097,
    ]


def test_more_pages_are_disclosed_and_offset_is_forwarded():
    result, get = _run({"query": "CRISPR", "limit": 3, "offset": 0})
    assert result["has_more"] is True
    assert result["next_offset"] == 3
    assert result["truncated"] is True
    assert result["result_set_complete"] is False
    # The caller's offset reached the request as sroffset.
    assert get.call_args.kwargs["params"]["sroffset"] == 0


def test_last_page_reports_a_complete_set():
    payload = {
        "query": {"searchinfo": {"totalhits": 3}, "search": PAYLOAD["query"]["search"]}
    }
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    tool = WikipediaSearchTool({"name": "Wikipedia_search"})
    with patch("tooluniverse.wikipedia_tool.requests.get", return_value=response):
        result = tool.run({"query": "CRISPR", "limit": 10})
    assert result["has_more"] is False
    assert result["next_offset"] is None
    assert result["result_set_complete"] is True
