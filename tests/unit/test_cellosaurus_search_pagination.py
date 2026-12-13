"""Cellosaurus search must use Solr rows/start, not size/offset."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.cellosaurus_tool import CellosaurusSearchTool

pytestmark = pytest.mark.unit


def test_search_sends_rows_and_start_instead_of_size_and_offset():
    tool = CellosaurusSearchTool({"name": "cellosaurus_search_cell_lines"})
    payload = {
        "Cellosaurus": {
            "cell-line-list": [
                {"accession-list": [{"value": "CVCL_0030"}]},
                {"accession-list": [{"value": "CVCL_1276"}]},
            ]
        }
    }
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    response.text = "##   response.numFound: 2872\n"

    with patch(
        "tooluniverse.cellosaurus_tool.requests.get", return_value=response
    ) as get:
        result = tool.run({"q": "HeLa", "size": 2, "offset": 2})

    # The search request is first; a second, txt rows=0 request fetches the
    # total match count (numFound) the JSON endpoint omits.
    params = get.call_args_list[0].kwargs["params"]
    assert params == {"q": "HeLa", "start": 2, "rows": 2}
    assert "size" not in params
    assert "offset" not in params
    assert result["success"] is True
    assert result["results"]["size"] == 2
    assert result["results"]["offset"] == 2
    assert len(result["results"]["cell_lines"]) == 2


def test_total_is_the_numfound_count_not_the_page_size():
    """The JSON /search/cell-line endpoint returns only the requested page and
    no hit count, and ``total`` used to be len(cell_lines) -- the page size --
    so a HeLa search with rows=2 reported "total": 2 while 2,872 cell lines
    match. numFound is exposed only by the txt format, so the wrapper now makes
    a cheap rows=0 txt request for it. ``returned`` carries the page size."""
    tool = CellosaurusSearchTool({"name": "cellosaurus_search_cell_lines"})
    search_resp = MagicMock()
    search_resp.json.return_value = {
        "Cellosaurus": {
            "cell-line-list": [
                {"accession-list": [{"value": "CVCL_0030"}]},
                {"accession-list": [{"value": "CVCL_1276"}]},
            ]
        }
    }
    search_resp.raise_for_status.return_value = None
    count_resp = MagicMock()
    count_resp.raise_for_status.return_value = None
    count_resp.text = (
        "##   query.rows: 0\n##   response.numFound: 2872\n\nID   HeLa\n"
    )

    with patch(
        "tooluniverse.cellosaurus_tool.requests.get",
        side_effect=[search_resp, count_resp],
    ) as get:
        result = tool.run({"q": "HeLa", "size": 2, "offset": 0})

    res = result["results"]
    assert res["total"] == 2872
    assert res["returned"] == 2
    assert res["has_more"] is True
    assert res["next_offset"] == 2
    # the second call is the txt count request
    assert get.call_args_list[1].kwargs["params"]["rows"] == 0
    assert get.call_args_list[1].kwargs["params"]["format"] == "txt"
