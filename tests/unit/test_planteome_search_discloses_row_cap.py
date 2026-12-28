"""Planteome search promised 1-100 rows; the service gives 10 and said nothing.

``Planteome_search_terms`` and ``Planteome_search_annotations`` both declared
"Max terms to return, 1-100. Default 20." and the tool clamped `limit` to 100,
but the endpoint behind them answers with exactly 10 rows -- so even the default
of 20 could not be met. Measured against browser.planteome.org on 2026-12-28:

* ``/api/search/ontology?q=pollen+development`` -> 10 hits, and the same 10 for
  every broad query tried ("leaf", "a", "drought stress").
* ``/api/search/annotation?q=AT4G32150`` -> 10 hits, likewise for AT1G01010 and
  "transport".
* The response carries no result total, and no paging parameter exists: rows,
  start, limit, size, page, offset, count, n, fl and sort are all ignored and
  the response's own ``arguments`` echo keeps only ``q`` and ``fq``.
* "pollen development" really has 21 matching ontology terms (counted through
  the browser's Solr core), so 11 were cut with no sign to the caller.

Before this change ``metadata`` was ``{"query": ..., "returned": 10, "source":
...}``: no total, no cap, nothing saying the answer was short. The tool now
caps `limit` at the row the service actually serves and every answer states
whether its rows are the whole result set.

Why the rows and not a total: the browser's Solr core does honour rows/start
and reports numFound, but its relevance model could not be reproduced -- the
candidate qf weightings tried returned a different hit set (numFound 25 and 21
against the API's own ranking) and a different top 10. A reordered long answer
under a guessed ranking is worse than an honest short one, so the endpoint the
tool documents was kept and the cut is disclosed instead.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import planteome_tool
from tooluniverse.planteome_tool import PlanteomeTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "planteome_tools.json"
)

# The row count /api/search/* returns for any query, measured live.
PLANTEOME_SERVICE_ROWS = 10

SEARCH_TOOLS = ("Planteome_search_terms", "Planteome_search_annotations")


def _config(name):
    return next(c for c in json.loads(CONFIG_PATH.read_text()) if c["name"] == name)


def _hits(n, key="id"):
    return [
        {key: f"GO:{i:07d}", "annotation_class_label": f"term {i}"} for i in range(n)
    ]


def _run(tool_name, arguments, hits):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"status": "success", "data": hits}
    resp.raise_for_status.return_value = None
    with patch("tooluniverse.planteome_tool.requests.get", return_value=resp) as get:
        result = PlanteomeTool(_config(tool_name)).run(arguments)
    return result, get


def test_module_constant_matches_the_service_row_count():
    assert (
        getattr(planteome_tool, "PLANTEOME_SEARCH_MAX_ROWS", None)
        == PLANTEOME_SERVICE_ROWS
    )


@pytest.mark.parametrize("tool_name", SEARCH_TOOLS)
def test_declared_range_no_longer_promises_a_hundred(tool_name):
    """The config may not advertise rows the endpoint will never serve."""
    limit = _config(tool_name)["parameter"]["properties"]["limit"]
    assert "1-100" not in limit["description"]
    assert "Default 20" not in limit["description"]
    assert "1-10" in limit["description"]
    assert limit["default"] == PLANTEOME_SERVICE_ROWS


@pytest.mark.parametrize("tool_name", SEARCH_TOOLS)
def test_full_page_is_reported_as_possibly_cut(tool_name):
    """A full 10 rows means "there may be more", and the caller must be told."""
    result, _ = _run(tool_name, {"query": "pollen development", "limit": 50}, _hits(10))

    metadata = result["metadata"]
    assert metadata["returned"] == 10
    assert metadata["service_max_rows"] == PLANTEOME_SERVICE_ROWS
    assert metadata["result_set_complete"] is False
    assert "note" in metadata, "a cut result set was reported with no disclosure"
    note = metadata["note"]
    assert "10" in note
    assert "total" in note.lower()
    # the clamp from the caller's 50 is visible, not silent
    assert metadata["limit"] == PLANTEOME_SERVICE_ROWS
    assert metadata["limit_requested"] == 50


@pytest.mark.parametrize("tool_name", SEARCH_TOOLS)
def test_short_page_is_reported_as_complete(tool_name):
    """Fewer rows than the cap is the whole result set, and carries no warning."""
    result, _ = _run(tool_name, {"query": "pollen intine formation"}, _hits(3))

    metadata = result["metadata"]
    assert metadata["returned"] == 3
    assert metadata["result_set_complete"] is True
    assert "note" not in metadata
    assert len(result["data"]) == 3


@pytest.mark.parametrize("tool_name", SEARCH_TOOLS)
def test_limit_above_the_cap_cannot_ask_for_more_rows(tool_name):
    """`limit` is clamped to the cap instead of promising rows past it."""
    result, get = _run(tool_name, {"query": "leaf", "limit": 100}, _hits(10))

    assert len(result["data"]) == PLANTEOME_SERVICE_ROWS
    # the endpoint takes no paging parameter, so only `q` is sent
    assert set(get.call_args.kwargs["params"]) == {"q"}


@pytest.mark.parametrize("tool_name", SEARCH_TOOLS)
def test_caller_cut_below_the_cap_is_disclosed_too(tool_name):
    """A caller's own `limit` of 5 over 10 hits is still an incomplete answer."""
    result, _ = _run(tool_name, {"query": "leaf", "limit": 5}, _hits(10))

    metadata = result["metadata"]
    assert metadata["returned"] == 5
    assert metadata["truncated_by_limit"] is True
    assert metadata["result_set_complete"] is False
