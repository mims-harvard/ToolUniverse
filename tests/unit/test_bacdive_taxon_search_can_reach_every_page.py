"""BacDive_search_by_taxon could only ever return the first 100 strains.

BacDive serves ``/taxon/{genus}/{species}`` in zero-based pages of 100 strain
IDs. Measured live on 2026-12-29, ``Bacillus subtilis`` reports ``count: 294``
over three pages (``?page=0`` -> 962..134701, ``?page=1`` -> 134853..138990,
``?page=2`` -> 138992..179252, 94 of them). The wrapper sent no ``page``
argument and declared none, so the other 194 strains were unreachable through
the tool: it reported ``total_matching: 294`` and then offered no way to get
past the first page. ``metadata.next_page`` held BacDive's own URL, which a
caller of the tool cannot fetch.

Both assertions below fail on current origin/main: the request carries no
``params`` at all, and the metadata has no ``page`` or ``next_page_number``.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.bacdive_tool import BacDiveTool

pytestmark = pytest.mark.unit


def _tool():
    return BacDiveTool(
        {
            "name": "BacDive_search_by_taxon",
            "type": "BacDiveTool",
            "fields": {"operation": "search_by_taxon"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _response(payload, status_code=200):
    response = MagicMock(status_code=status_code)
    response.json.return_value = payload
    return response


# Shape mirrors the live /taxon/Bacillus/subtilis answer: a bare list of ids.
SECOND_PAGE = {
    "count": 294,
    "next": "https://api.bacdive.dsmz.de/v2/taxon/Bacillus/subtilis?page=2",
    "previous": "https://api.bacdive.dsmz.de/v2/taxon/Bacillus/subtilis?page=0",
    "results": [134853, 134854, 134856],
}


def test_taxon_search_forwards_the_requested_page():
    with patch(
        "tooluniverse.bacdive_tool.requests.get",
        return_value=_response(SECOND_PAGE),
    ) as get:
        result = _tool().run(
            {"genus": "Bacillus", "species": "subtilis", "page": 1, "limit": 3}
        )

    assert get.call_args.kwargs["params"] == {"page": 1}
    assert [d["bacdive_id"] for d in result["data"]] == [134853, 134854, 134856]


def test_taxon_search_reports_how_to_reach_the_remaining_strains():
    with patch(
        "tooluniverse.bacdive_tool.requests.get",
        return_value=_response(SECOND_PAGE),
    ):
        result = _tool().run(
            {"genus": "Bacillus", "species": "subtilis", "page": 1, "limit": 3}
        )

    metadata = result["metadata"]
    assert metadata["total_matching"] == 294
    assert metadata["page"] == 1
    assert metadata["has_more"] is True
    assert metadata["next_page_number"] == 2


def test_taxon_search_reports_a_page_past_the_end_as_an_error():
    with patch(
        "tooluniverse.bacdive_tool.requests.get",
        return_value=_response({}, status_code=400),
    ):
        result = _tool().run({"genus": "Bacillus", "species": "subtilis", "page": 9})

    assert result["status"] == "error"
    assert "page 9" in result["error"]


def test_taxon_search_rejects_a_negative_page_without_calling_bacdive():
    with patch("tooluniverse.bacdive_tool.requests.get") as get:
        result = _tool().run({"genus": "Bacillus", "page": -1})
    assert result["status"] == "error"
    get.assert_not_called()
