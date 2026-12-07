"""Mocked tests for the OpenFDA_search_tobacco_problems config-driven tool.

Covers the FDA Center for Tobacco Products problem-report endpoint wired through
BaseRESTTool with openFDA skip pagination. No network access: the HTTP layer is
mocked so the test asserts how the config forwards parameters and shapes the
envelope, not openFDA's live content.
"""

import json
from unittest.mock import Mock, patch

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

TOOL_NAME = "OpenFDA_search_tobacco_problems"


def _config():
    with open("src/tooluniverse/data/openfda_tools.json") as handle:
        return next(item for item in json.load(handle) if item["name"] == TOOL_NAME)


def _report(report_id):
    return {
        "date_submitted": "07/25/2019",
        "report_id": report_id,
        "nonuser_affected": "Yes",
        "tobacco_products": ["Electronic cigarette or vaping product"],
        "reported_health_problems": ["Nicotine poisoning", "Vomiting"],
        "reported_product_problems": ["No information provided"],
        "number_health_problems": 2,
        "number_product_problems": 0,
        "number_tobacco_products": 1,
    }


def _response(count, total, skip, limit):
    response = Mock()
    response.status_code = 200
    response.text = ""
    response.headers = {"content-type": "application/json"}
    response.json.return_value = {
        "meta": {"results": {"skip": skip, "limit": limit, "total": total}},
        "results": [_report(900 + i) for i in range(count)],
    }
    return response


def test_endpoint_and_default_page_are_wired_to_tobacco():
    """The config points at the tobacco problem endpoint with openFDA paging."""
    config = _config()
    assert config["fields"]["endpoint"] == "https://api.fda.gov/tobacco/problem.json"
    assert config["fields"]["pagination"] == "openfda_skip"
    assert config["parameter"]["required"] == ["search"]
    assert config["parameter"]["properties"]["limit"]["default"] == 5


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_search_forwards_params_and_shapes_success_envelope(mock_request):
    """A search forwards the query and returns a no-error success envelope."""
    mock_request.return_value = _response(5, 1226, 0, 5)
    result = BaseRESTTool(_config()).run({"search": "tobacco_products:cigarette"})

    params = mock_request.call_args.kwargs["params"]
    assert params["search"] == "tobacco_products:cigarette"
    assert params["limit"] == 5
    assert params["skip"] == 0

    assert result["status"] == "success"
    assert "error" not in result
    report = result["data"]["results"][0]
    assert report["report_id"] == 900
    assert "Vomiting" in report["reported_health_problems"]
    assert result["metadata"]["total_results"] == 1226
    assert result["metadata"]["next_skip"] == 5
    assert result["metadata"]["has_more"] is True


@patch("tooluniverse.base_rest_tool.request_with_retry")
def test_skip_is_forwarded_for_pagination(mock_request):
    """A caller-supplied skip is forwarded and advances next_skip."""
    mock_request.return_value = _response(2, 1226, 10, 2)
    result = BaseRESTTool(_config()).run(
        {"search": "nonuser_affected:Yes", "limit": 2, "skip": 10}
    )
    assert mock_request.call_args.kwargs["params"]["skip"] == 10
    assert result["metadata"]["next_skip"] == 12


def test_invalid_limit_is_rejected_before_network():
    """An out-of-range limit yields an error dict, never a raised exception."""
    result = BaseRESTTool(_config()).run({"search": "x", "limit": 500})
    assert result["status"] == "error"
    assert result["parameter"] == "limit"
    assert "error" in result
