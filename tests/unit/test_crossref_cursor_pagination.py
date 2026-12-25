import json
from unittest.mock import Mock, patch

import pytest

from tooluniverse.crossref_tool import CrossrefRESTTool


def _config(name):
    with open("src/tooluniverse/data/crossref_tools.json") as handle:
        return next(item for item in json.load(handle) if item["name"] == name)


def _response(items, total, next_cursor="cursor-next"):
    response = Mock()
    response.status_code = 200
    response.text = ""
    response.json.return_value = {
        "message": {
            "items": items,
            "total-results": total,
            "items-per-page": len(items),
            "query": {"start-index": 0},
            "next-cursor": next_cursor,
        }
    }
    return response


@pytest.mark.parametrize(
    "name,query",
    [
        ("Crossref_search_works", "CRISPR"),
        ("Crossref_list_funders", "health"),
        ("Crossref_search_members", "elsevier"),
    ],
)
@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_crossref_lists_start_in_deep_cursor_mode(mock_request, name, query):
    mock_request.return_value = _response([{"id": 1}, {"id": 2}], 2064)
    result = CrossrefRESTTool(_config(name)).run({"query": query, "limit": 2})

    assert mock_request.call_args.kwargs["params"]["cursor"] == "*"
    assert result["metadata"]["total_results"] == 2064
    assert result["metadata"]["total_results_is_exact"] is True
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_cursor"] == "cursor-next"
    assert result["metadata"]["result_set_complete"] is False


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_continuation_cursor_is_forwarded_verbatim(mock_request):
    mock_request.return_value = _response([{"DOI": "a"}, {"DOI": "b"}], 49212)
    result = CrossrefRESTTool(_config("Crossref_search_works")).run(
        {"query": "CRISPR", "limit": 2, "cursor": "opaque-server-cursor"}
    )

    assert mock_request.call_args.kwargs["params"]["cursor"] == "opaque-server-cursor"
    assert result["metadata"]["next_cursor"] == "cursor-next"


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_small_initial_result_is_complete_even_if_crossref_emits_cursor(mock_request):
    mock_request.return_value = _response([{"id": 340}], 1, "unused-cursor")
    result = CrossrefRESTTool(_config("Crossref_search_members")).run(
        {"query": "plos", "limit": 20}
    )

    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["next_cursor"] is None
    assert result["metadata"]["result_set_complete"] is True


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_offset_paging_does_not_send_a_cursor(mock_request):
    """Offset and cursor paging are exclusive upstream; offset mode reports next_offset."""
    mock_request.return_value = _response([{"id": 1}, {"id": 2}], 10)
    result = CrossrefRESTTool(_config("Crossref_list_funders")).run(
        {"query": "health", "limit": 2, "offset": 4}
    )

    params = mock_request.call_args.kwargs["params"]
    assert "cursor" not in params
    assert params["offset"] == 4
    assert result["metadata"]["has_more"] is True
    assert result["metadata"]["next_offset"] == 6
    assert result["metadata"]["next_cursor"] is None
    assert result["metadata"]["result_set_complete"] is False


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_offset_and_cursor_together_are_rejected(mock_request):
    """A continuation cursor combined with offset is rejected before any request."""
    result = CrossrefRESTTool(_config("Crossref_search_works")).run(
        {"query": "CRISPR", "offset": 10, "cursor": "opaque"}
    )

    assert result["status"] == "error"
    mock_request.assert_not_called()


@pytest.mark.parametrize("extra", [{}, {"cursor": "opaque"}, {"offset": 4}])
@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_work_search_asks_for_the_best_match_first(mock_request, extra):
    """A cursor without a sort makes Crossref answer in index order."""
    mock_request.return_value = _response([{"DOI": "a"}], 10)
    CrossrefRESTTool(_config("Crossref_search_works")).run(
        {"query": "semaglutide obesity", "limit": 1, **extra}
    )

    params = mock_request.call_args.kwargs["params"]
    assert (params.get("sort"), params.get("order")) == ("relevance", "desc")


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_a_sort_the_caller_chose_is_kept(mock_request):
    mock_request.return_value = _response([{"DOI": "a"}], 10)
    CrossrefRESTTool(_config("Crossref_search_works")).run(
        {"query": "semaglutide", "sort": "published", "order": "asc"}
    )

    params = mock_request.call_args.kwargs["params"]
    assert (params["sort"], params["order"]) == ("published", "asc")


NIH = {"id": "100000002", "name": "National Institutes of Health", "alt-names": ["NIH"]}


@patch("tooluniverse.crossref_tool.request_with_retry")
@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_a_funder_called_exactly_that_is_named_wherever_it_ranks(first, everything):
    """NIH is number 95 of the 127 answers to "NIH"."""
    others = [{"id": str(n), "name": f"Other {n}", "alt-names": []} for n in range(94)]
    first.return_value = _response(others[:20], 127)
    everything.return_value = _response(others + [NIH], 127)
    result = CrossrefRESTTool(_config("Crossref_list_funders")).run({"query": "nih"})
    assert first.call_args.kwargs["params"]["rows"] == 20
    assert [f["id"] for f in result["metadata"]["exact_name_matches"]] == ["100000002"]
    assert len(result["data"]) == 20
