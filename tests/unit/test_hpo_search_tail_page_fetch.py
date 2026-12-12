"""Regression tests for HPO_search_terms tail-page fetch with non-aligned offsets.

When ``offset`` is not a multiple of ``max_results``, the requested window
``[offset, min(offset + max_results, total_available))`` spans upstream
``page = offset // max_results`` and ``page + 1`` whenever
``(page + 1) * max_results < total_available``. Previously, ``_search_terms``
checked ``offset + max_results < total_available``, skipping ``page + 1``
whenever the remaining results fit in a single page and truncating the tail
with ``has_more=True``.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.hpo_tool import HPOTool

pytestmark = pytest.mark.unit


def _hpo_search_tool():
    return HPOTool(
        {
            "name": "HPO_search_terms",
            "type": "HPOTool",
            "fields": {"endpoint": "search_terms"},
        }
    )


def _mock_jax_pages(total_count):
    all_terms = [
        {
            "id": f"HP:{i:07d}",
            "name": f"term {i}",
            "definition": f"def {i}",
            "descendantCount": i,
            "synonyms": [],
        }
        for i in range(total_count)
    ]

    def fake_get(url, params=None, timeout=None):
        page = params["page"]
        limit = params["limit"]
        start = page * limit
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status.return_value = None
        resp.json.return_value = {
            "terms": all_terms[start : start + limit],
            "totalCount": total_count,
        }
        return resp

    return fake_get


def test_non_aligned_offset_fetches_final_page_for_exact_tail():
    tool = _hpo_search_tool()
    with patch(
        "tooluniverse.hpo_tool.requests.get", side_effect=_mock_jax_pages(25)
    ) as get:
        result = tool.run(
            {"query": "ciliary dyskinesia", "max_results": 10, "offset": 15}
        )

    assert result["status"] == "success"
    assert [row["id"] for row in result["data"]] == [
        f"HP:{i:07d}" for i in range(15, 25)
    ]
    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [1, 2]
    meta = result["metadata"]
    assert meta["total_results"] == 10
    assert meta["total_available"] == 25
    assert meta["has_more"] is False
    assert meta["truncated"] is False
    assert meta["next_offset"] is None


def test_non_aligned_offset_fetches_final_page_for_partial_tail():
    tool = _hpo_search_tool()
    with patch(
        "tooluniverse.hpo_tool.requests.get", side_effect=_mock_jax_pages(23)
    ) as get:
        result = tool.run(
            {"query": "ciliary dyskinesia", "max_results": 10, "offset": 15}
        )

    assert result["status"] == "success"
    assert [row["id"] for row in result["data"]] == [
        f"HP:{i:07d}" for i in range(15, 23)
    ]
    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [1, 2]
    meta = result["metadata"]
    assert meta["total_results"] == 8
    assert meta["total_available"] == 23
    assert meta["has_more"] is False
    assert meta["truncated"] is False
    assert meta["next_offset"] is None


def test_non_aligned_offset_on_final_page_does_not_fetch_beyond_end():
    tool = _hpo_search_tool()
    with patch(
        "tooluniverse.hpo_tool.requests.get", side_effect=_mock_jax_pages(25)
    ) as get:
        result = tool.run(
            {"query": "ciliary dyskinesia", "max_results": 10, "offset": 22}
        )

    assert result["status"] == "success"
    assert [row["id"] for row in result["data"]] == [
        f"HP:{i:07d}" for i in range(22, 25)
    ]
    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [2]
    meta = result["metadata"]
    assert meta["total_results"] == 3
    assert meta["has_more"] is False
    assert meta["next_offset"] is None


def test_non_aligned_offset_at_page_end_does_not_fetch_empty_next_page():
    tool = _hpo_search_tool()
    with patch(
        "tooluniverse.hpo_tool.requests.get", side_effect=_mock_jax_pages(20)
    ) as get:
        result = tool.run(
            {"query": "ciliary dyskinesia", "max_results": 10, "offset": 15}
        )

    assert result["status"] == "success"
    assert [row["id"] for row in result["data"]] == [
        f"HP:{i:07d}" for i in range(15, 20)
    ]
    assert [call.kwargs["params"]["page"] for call in get.call_args_list] == [1]
    meta = result["metadata"]
    assert meta["total_results"] == 5
    assert meta["has_more"] is False
    assert meta["next_offset"] is None


@pytest.mark.network
def test_live_jax_hpo_search_non_aligned_tail_page():
    tool = _hpo_search_tool()
    probe = tool.run({"query": "ciliary dyskinesia", "max_results": 1, "offset": 0})
    assert probe["status"] == "success"
    total = probe["metadata"]["total_available"]
    assert total > 10

    limit = next(k for k in (10, 9, 8, 7) if total % k != 0)
    offset = total - limit
    result = tool.run(
        {"query": "ciliary dyskinesia", "max_results": limit, "offset": offset}
    )

    assert result["status"] == "success"
    assert len(result["data"]) == limit
    assert result["metadata"]["total_results"] == limit
    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["next_offset"] is None
