"""A site that does not answer is given up within about a minute.

CellMarker waited 180 s four times (12 minutes) for its table, and DDBJ 60 s, so the
weekly health check stopped both families after ten minutes without a reason.
"""

from unittest.mock import patch

import pytest
import requests

from tooluniverse import cellmarker_tool
from tooluniverse.ddbj_tool import DDBJTool

pytestmark = pytest.mark.unit


def _longest(timeout, attempts=1):
    connect, read = timeout if isinstance(timeout, tuple) else (timeout, timeout)
    return attempts * max(connect, read)


def test_cellmarker_gives_up_within_a_minute(tmp_path):
    session = cellmarker_tool._session()
    retries = session.get_adapter("https://x").max_retries
    attempts = (
        max(retries.total if n is None else n for n in (retries.connect, retries.read))
        + 1
    )
    with (
        patch.object(cellmarker_tool, "_session", return_value=session),
        patch.object(session, "get", side_effect=requests.ConnectTimeout("x")) as get,
        pytest.raises(RuntimeError, match="Could not download"),
    ):
        cellmarker_tool._download_marker_table(str(tmp_path / "t"), 180)
    assert _longest(get.call_args.kwargs["timeout"], attempts) <= 60


@pytest.mark.parametrize(
    "operation, arguments",
    [
        ("get_entry", {"accession": "DRP000001"}),
        ("get_cross_references", {"accession": "DRP000001"}),
        ("search_entries", {"entry_type": "gea", "keywords": "x"}),
    ],
)
def test_ddbj_gives_up_within_half_a_minute(operation, arguments):
    tool = DDBJTool({"name": "t", "fields": {"operation": operation}})
    with patch("requests.get", side_effect=requests.Timeout("x")) as get:
        answer = tool.run(arguments)
    assert answer["status"] == "error"
    assert "timed out after 30s" in answer["error"]
    assert _longest(get.call_args.kwargs["timeout"]) <= 30
