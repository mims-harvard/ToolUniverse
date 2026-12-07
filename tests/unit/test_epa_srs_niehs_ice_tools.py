"""Mocked unit tests for the EPA SRS and NIEHS ICE tools."""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.epa_srs_tool import EPASRSTool
from tooluniverse.niehs_ice_tool import NIEHSICETool

pytestmark = pytest.mark.unit


def _response(payload, status_code=200, content_type="application/json"):
    resp = MagicMock(status_code=status_code)
    resp.headers = {"content-type": content_type}
    resp.json.return_value = payload
    return resp


# --------------------------------------------------------------------------
# EPA SRS
# --------------------------------------------------------------------------


def _srs(operation):
    return EPASRSTool(
        {
            "name": f"EPA_SRS_{operation}",
            "type": "EPASRSTool",
            "fields": {"operation": operation},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_srs_by_cas_wraps_list_and_counts():
    """by_cas hits the CAS path and wraps the record list with a count."""
    record = {"epaName": "Formaldehyde", "currentCasNumber": "50-00-0"}
    with patch(
        "tooluniverse.epa_srs_tool.requests.get", return_value=_response([record])
    ) as get:
        result = _srs("by_cas").run({"cas": "50-00-0"})
    assert get.call_args.args[0].endswith("/substance/cas/50-00-0")
    assert result["status"] == "success"
    assert result["count"] == 1
    assert result["data"][0]["epaName"] == "Formaldehyde"


def test_srs_by_name_forwards_name():
    """by_name hits the name path with the supplied query."""
    with patch(
        "tooluniverse.epa_srs_tool.requests.get",
        return_value=_response([{"epaName": "Atrazine"}]),
    ) as get:
        result = _srs("by_name").run({"name": "atrazine"})
    assert get.call_args.args[0].endswith("/substance/name/atrazine")
    assert result["status"] == "success"
    assert result["data"][0]["epaName"] == "Atrazine"


def test_srs_missing_argument_errors_without_request():
    """A missing identifier is rejected before any HTTP call."""
    with patch("tooluniverse.epa_srs_tool.requests.get") as get:
        result = _srs("by_cas").run({})
    assert result["status"] == "error"
    get.assert_not_called()


def test_srs_404_is_empty_not_error():
    """A 404 is reported as a successful empty result, not an error."""
    with patch(
        "tooluniverse.epa_srs_tool.requests.get",
        return_value=_response(None, status_code=404),
    ):
        result = _srs("by_cas").run({"cas": "00-00-0"})
    assert result["status"] == "success"
    assert result["count"] == 0
    assert result["data"] == []


def test_srs_timeout_returns_error_dict():
    """A request timeout returns an error dict rather than raising."""
    with patch(
        "tooluniverse.epa_srs_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        result = _srs("by_cas").run({"cas": "50-00-0"})
    assert result["status"] == "error"
    assert "Timeout" in result["error"]


# --------------------------------------------------------------------------
# NIEHS ICE
# --------------------------------------------------------------------------


def _ice():
    return NIEHSICETool(
        {
            "name": "NIEHS_ICE_search_chemical",
            "type": "NIEHSICETool",
            "fields": {"operation": "search_chemical"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _ice_payload():
    return {
        "endPoints": [
            {"assay": "AR Binding", "endpoint": "Receptor binding", "value": "Active"},
            {"assay": "ER Binding", "endpoint": "Receptor binding", "value": "Active"},
            {"assay": "Acute Oral Toxicity", "endpoint": "LD50", "value": "500"},
        ]
    }


def test_ice_requires_chemid():
    """A missing chemid is rejected before any HTTP call."""
    with patch("tooluniverse.niehs_ice_tool.requests.get") as get:
        result = _ice().run({})
    assert result["status"] == "error"
    get.assert_not_called()


def test_ice_returns_all_and_discloses_total():
    """With no filter, all endpoints are returned and totals disclosed."""
    with patch(
        "tooluniverse.niehs_ice_tool.requests.get",
        return_value=_response(_ice_payload()),
    ) as get:
        result = _ice().run({"chemid": "58-18-4"})
    assert get.call_args.kwargs["params"]["chemid"] == "58-18-4"
    assert result["status"] == "success"
    assert result["total_endpoints"] == 3
    assert result["returned"] == 3
    assert result["truncated"] is False


def test_ice_assay_filter_is_client_side_substring():
    """The assay filter narrows client-side by case-insensitive substring."""
    with patch(
        "tooluniverse.niehs_ice_tool.requests.get",
        return_value=_response(_ice_payload()),
    ):
        result = _ice().run({"chemid": "58-18-4", "assay": "binding"})
    assert result["total_endpoints"] == 3
    assert result["matched_endpoints"] == 2
    assert all("Binding" in r["assay"] for r in result["data"])


def test_ice_limit_truncates_and_discloses():
    """A limit caps returned records and sets truncated True."""
    with patch(
        "tooluniverse.niehs_ice_tool.requests.get",
        return_value=_response(_ice_payload()),
    ):
        result = _ice().run({"chemid": "58-18-4", "limit": 1})
    assert result["returned"] == 1
    assert result["truncated"] is True


def test_ice_non_json_means_no_records():
    """A plain-text usage response is treated as an empty result."""
    with patch(
        "tooluniverse.niehs_ice_tool.requests.get",
        return_value=_response(None, content_type="text/plain;charset=UTF-8"),
    ):
        result = _ice().run({"chemid": "not-a-chem"})
    assert result["status"] == "success"
    assert result["total_endpoints"] == 0
    assert result["data"] == []


def test_ice_429_returns_error():
    """An HTTP 429 rate-limit is surfaced as an error dict."""
    with patch(
        "tooluniverse.niehs_ice_tool.requests.get",
        return_value=_response(None, status_code=429),
    ):
        result = _ice().run({"chemid": "58-18-4"})
    assert result["status"] == "error"
    assert "429" in result["error"]
