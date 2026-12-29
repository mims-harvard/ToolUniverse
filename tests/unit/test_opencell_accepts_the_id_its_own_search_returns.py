"""OpenCell rejected the cell_line_id its own search tool handed back.

``OpenCell_search_target`` returns ``published_cell_line_id`` as a float
whenever the hit list contains nulls -- the service serialises that column with
pandas, so RABGAP1 comes back as ``447.0``. The two tools the description tells
the caller to use next ("Use the cell_line_id in get_cell_line /
get_interactors") interpolated that value into the path, asked for
``/lines/447.0``, got 404, and answered:

    OpenCell_get_cell_line(cell_line_id=447.0)
      -> "No OpenCell cell line found for id '447.0'. Resolve a gene to its
          cell_line_id with the 'search_target' operation first."
    OpenCell_get_interactors(cell_line_id=447.0)
      -> "No IP-MS pulldown is available for cell_line_id '447.0'
          (unknown line or no interaction data)."

Both are false. Line 447 is RABGAP1 (``/api/lines/447`` returns its record,
with ``best_pulldown: {"id": 3094}``), and the second answer asserts a
scientific fact -- that the target has no measured interactors -- about a line
that has 32 significant hits. The first tells the caller to redo the step that
produced the value.

On current origin/main both tests below fail: the request path carries
``447.0`` and the answer is the error above.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.opencell_tool import OpenCellTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return OpenCellTool(
        {
            "name": f"OpenCell_{operation}",
            "type": "OpenCellTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _response(payload, status_code=200):
    response = MagicMock(status_code=status_code)
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


_LINE_447 = {
    "best_pulldown": {"id": 3094},
    "metadata": {"cell_line_id": 447, "target_name": "RABGAP1"},
}


def test_a_float_cell_line_id_asks_for_the_integer_path():
    with patch(
        "tooluniverse.opencell_tool.requests.get", return_value=_response(_LINE_447)
    ) as get:
        result = _tool("get_cell_line").run(
            {"operation": "get_cell_line", "cell_line_id": 447.0}
        )

    assert get.call_args[0][0].endswith("/lines/447")
    assert result["status"] == "success"
    assert result["data"]["metadata"]["target_name"] == "RABGAP1"


def test_interactors_resolve_a_float_cell_line_id_too():
    hits = {"hits": [], "pulldown": {}}
    with patch(
        "tooluniverse.opencell_tool.requests.get",
        side_effect=[_response(_LINE_447), _response(hits)],
    ) as get:
        result = _tool("get_interactors").run(
            {"operation": "get_interactors", "cell_line_id": 447.0}
        )

    assert get.call_args_list[0][0][0].endswith("/lines/447")
    assert result["status"] == "success"
    assert result["data"]["pulldown_id"] == 3094


def test_an_integer_id_is_unchanged():
    with patch(
        "tooluniverse.opencell_tool.requests.get", return_value=_response(_LINE_447)
    ) as get:
        _tool("get_cell_line").run({"operation": "get_cell_line", "cell_line_id": 447})
    assert get.call_args[0][0].endswith("/lines/447")


def test_a_genuinely_missing_line_is_still_reported_as_missing():
    with patch(
        "tooluniverse.opencell_tool.requests.get",
        return_value=_response({}, status_code=404),
    ):
        result = _tool("get_cell_line").run(
            {"operation": "get_cell_line", "cell_line_id": 999999}
        )
    assert result["status"] == "error"
    assert "999999" in result["error"]
