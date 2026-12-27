"""A service that refused the request is not a service with no data.

Four wrappers in this shard turned a transient upstream failure into a dead
tool or into "nothing found":

* CryoET: the portal's GraphQL endpoint answers HTTP 503 intermittently -- 3 of
  6 identical ``{datasets(limit:1){id title}}`` requests were refused on
  2026-12-24, the same request answering 200 in between -- and ``_gql`` made a
  single attempt, so half of all CryoET calls reported a dead service.
* DepMap: ``DepMap_get_cell_line`` by name folded a failed search into
  ``status: success`` with "Cell line 'A549' not found". The module's own
  comment records that about one DepMap request in seven answers HTTP 500.
* OpenAlex: three literature helpers used bare ``requests.get`` with no timeout
  and no retry, so a stalled request could hang a call with no limit and a 429
  from the shared anonymous budget was final.
* Metabolomics Workbench: a connection the service closed without a reply
  (seen live on the shipped exact-mass example) became "Tool unavailable".
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse import cryoet_tool, metabolomics_workbench_tool, openalex_tool
from tooluniverse.depmap_tool import DepMapTool

pytestmark = pytest.mark.unit


def _response(status_code=200, payload=None):
    response = MagicMock()
    response.status_code = status_code
    response.url = "https://example.invalid/"
    response.headers = {}
    response.text = "{}"
    response.json.return_value = payload if payload is not None else {}

    def _raise():
        if status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"{status_code} Server Error", response=response
            )

    response.raise_for_status.side_effect = _raise
    return response


def test_cryoet_retries_a_503_instead_of_declaring_the_portal_dead():
    answers = [
        _response(503),
        _response(503),
        _response(200, {"data": {"datasets": [{"id": 1, "title": "x"}]}}),
    ]
    with (
        patch.object(cryoet_tool.requests, "post", side_effect=answers) as request,
        patch("time.sleep"),
    ):
        result = cryoet_tool._gql("{datasets(limit:1){id title}}")
    assert request.call_count == 3
    assert result["data"]["datasets"][0]["id"] == 1


def test_cryoet_still_reports_a_service_that_stays_down():
    with (
        patch.object(cryoet_tool.requests, "post", return_value=_response(503)),
        patch("time.sleep"),
    ):
        with pytest.raises(requests.exceptions.HTTPError):
            cryoet_tool._gql("{datasets(limit:1){id title}}")


def test_depmap_name_lookup_failure_is_an_error_not_a_missing_cell_line():
    tool = DepMapTool(
        {
            "name": "DepMap_get_cell_line",
            "fields": {"operation": "get_cell_line"},
            "parameter": {},
        }
    )
    with patch.object(
        tool,
        "_search_cell_lines",
        return_value={"status": "error", "error": "DepMap API error: HTTP 500"},
    ):
        result = tool.run({"model_name": "A549"})
    assert result["status"] == "error", result
    assert "A549" in result["error"]
    assert "not a 'not found'" in result["error"]


def test_depmap_still_says_not_found_when_the_search_worked():
    tool = DepMapTool(
        {
            "name": "DepMap_get_cell_line",
            "fields": {"operation": "get_cell_line"},
            "parameter": {},
        }
    )
    with patch.object(
        tool,
        "_search_cell_lines",
        return_value={"status": "success", "data": {"cell_lines": []}},
    ):
        result = tool.run({"model_name": "NOSUCHLINE"})
    assert result["status"] == "success"
    assert result["data"] is None
    assert "not found" in result["message"]


def test_openalex_search_sends_a_timeout_and_retries_a_429():
    tool = openalex_tool.OpenAlexTool({"name": "openalex_literature_search"})
    answers = [
        _response(429),
        _response(200, {"results": [], "meta": {"count": 0}}),
    ]
    with (
        patch.object(openalex_tool._SESSION, "request", side_effect=answers) as request,
        patch("time.sleep"),
    ):
        tool.search_literature("deep learning", max_results=2)
    assert request.call_count == 2
    for call in request.call_args_list:
        assert call.kwargs.get("timeout"), "every OpenAlex request needs a timeout"


def test_metabolomics_workbench_retries_a_closed_connection():
    answers = [
        requests.exceptions.ConnectionError("Remote end closed connection"),
        _response(200, [{"Input m/z": "180.0634"}]),
    ]
    with (
        patch.object(
            metabolomics_workbench_tool.requests, "get", side_effect=answers
        ) as request,
        patch("time.sleep"),
    ):
        tool = metabolomics_workbench_tool.MetabolomicsWorkbenchTool(
            {"name": "MetabolomicsWorkbench_search_by_exact_mass", "parameter": {}}
        )
        result = tool._make_request("moverz/MB/180.0634/M+H/0.01")
    assert request.call_count == 2
    assert result["status"] == "success"
