"""Paleobiology_get_fossils sent "{limit}" to PBDB when limit was omitted.

The endpoint is a template and `limit` is optional with a declared default of
20, but the tool only replaced placeholders for arguments the caller passed.
Omitting `limit` built
``...occs/list.json?taxon_name=Tyrannosaurus&limit=%7Blimit%7D&...`` and PBDB
answered HTTP 400, so the declared default did nothing at all.

The same request also could not say how many occurrences exist: PBDB reports
`records_found` only when the request asks for it with `rowcount`, and the
endpoint did not, so a page of 2 out of 14 looked like the whole fossil record.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tooluniverse.paleobiology_tool import PaleobiologyRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"


def _config():
    tools = json.loads((DATA / "paleobiology_tools.json").read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == "Paleobiology_get_fossils")


def _tool(payload):
    tool = PaleobiologyRESTTool(_config())
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    tool.session = MagicMock()
    tool.session.get.return_value = response
    return tool


def test_omitting_limit_sends_the_declared_default_not_the_placeholder():
    tool = _tool({"records_found": 14, "records_returned": 14, "records": []})
    tool.run({"taxon": "Tyrannosaurus"})
    url = tool.session.get.call_args[0][0]
    assert "{limit}" not in url and "%7Blimit%7D" not in url, url
    assert "limit=20" in url, url


def test_a_placeholder_without_a_value_is_refused_rather_than_sent():
    config = _config()
    config["fields"]["endpoint"] += "&extra={nowhere}"
    tool = PaleobiologyRESTTool(config)
    tool.session = MagicMock()
    result = tool.run({"taxon": "Tyrannosaurus"})
    assert result["status"] == "error"
    assert "nowhere" in result["error"]
    tool.session.get.assert_not_called()


def test_the_request_asks_pbdb_for_the_total():
    tool = _tool({"records_found": 14, "records_returned": 2, "records": [{}, {}]})
    tool.run({"taxon": "Tyrannosaurus", "limit": 2})
    assert "rowcount" in tool.session.get.call_args[0][0]


def test_a_short_page_reports_the_total_and_that_more_exist():
    tool = _tool({"records_found": 14, "records_returned": 2, "records": [{}, {}]})
    metadata = tool.run({"taxon": "Tyrannosaurus", "limit": 2})["metadata"]
    assert metadata["returned"] == 2
    assert metadata["total_results"] == 14
    assert metadata["total_results_is_exact"] is True
    assert metadata["has_more"] is True
    assert metadata["next_offset"] == 2
    assert metadata["result_set_complete"] is False


def test_a_taxon_pbdb_does_not_hold_says_so_instead_of_an_empty_page():
    warning = "The name 'Nonexistentgenuszzz' did not match any name in the taxonomy"
    tool = _tool(
        {
            "records_found": 0,
            "records_returned": 0,
            "warnings": [warning],
            "records": [],
        }
    )
    metadata = tool.run({"taxon": "Nonexistentgenuszzz"})["metadata"]
    assert metadata["upstream_warnings"] == [warning]


def test_a_taxon_name_with_a_reserved_character_is_escaped():
    tool = _tool({"records_found": 0, "records_returned": 0, "records": []})
    tool.run({"taxon": "Canis lupus & co"})
    url = tool.session.get.call_args[0][0]
    assert "taxon_name=Canis%20lupus%20%26%20co" in url, url


def test_offset_is_declared_so_the_next_page_can_be_asked_for():
    properties = _config()["parameter"]["properties"]
    assert "offset" in properties
    assert "{offset}" in _config()["fields"]["endpoint"]


def test_the_schema_declares_no_field_pbdb_never_sends():
    properties = _config()["return_schema"]["properties"]
    # "count" was declared and PBDB has no such key; records_found is the real
    # name and arrives only with rowcount.
    assert "count" not in properties
    assert "records_found" in properties
