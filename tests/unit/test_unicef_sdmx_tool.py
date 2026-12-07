"""Unit tests for the UNICEF Data Warehouse (SDMX) tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import patch, MagicMock

import pytest
import requests

from tooluniverse.unicef_sdmx_tool import UNICEFSDMXTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return UNICEFSDMXTool(
        {
            "name": f"UNICEF_{operation}",
            "type": "UNICEFSDMXTool",
            "fields": {"operation": operation},
        }
    )


def _json_response(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.url = "https://sdmx.data.unicef.org/mock"
    resp.json.return_value = json_data if json_data is not None else {}
    return resp


def _text_response(status_code=200, text=""):
    resp = MagicMock()
    resp.status_code = status_code
    resp.url = "https://sdmx.data.unicef.org/mock"
    resp.text = text
    return resp


_DATAFLOW_LIST = {
    "data": {
        "dataflows": [
            {
                "id": "CME",
                "name": "Child Mortality",
                "version": "1.0",
                "agencyID": "UNICEF",
            },
            {
                "id": "NUTRITION",
                "name": "Nutrition",
                "version": "1.0",
                "agencyID": "UNICEF",
            },
        ]
    }
}

_DSD = {
    "data": {
        "dataStructures": [
            {
                "dataStructureComponents": {
                    "dimensionList": {
                        "dimensions": [
                            {"id": "INDICATOR", "position": 2},
                            {"id": "REF_AREA", "position": 1},
                            {"id": "SEX", "position": 3},
                        ],
                        "timeDimensions": [{"id": "TIME_PERIOD"}],
                    }
                }
            }
        ]
    }
}

_CONSTRAINT = {
    "data": {
        "contentConstraints": [
            {
                "cubeRegions": [
                    {
                        "keyValues": [
                            {"id": "REF_AREA", "values": ["AFG", "BGD"]},
                            {"id": "INDICATOR", "values": ["CME_MRY0"]},
                            {"id": "SEX", "values": ["_T"]},
                        ]
                    }
                ]
            }
        ]
    }
}

_CSV = (
    "REF_AREA,Geographic area,INDICATOR,Indicator,SEX,Sex,TIME_PERIOD,OBS_VALUE,LOWER_BOUND,UPPER_BOUND\n"
    "AFG,Afghanistan,CME_MRY0,Infant mortality rate,_T,Total,2018,58.3,49.3,68.2\n"
    "AFG,Afghanistan,CME_MRY0,Infant mortality rate,_T,Total,2019,56.6,46.8,67.3\n"
    "AFG,Afghanistan,CME_MRY0,Infant mortality rate,_T,Total,2020,54.9,44.5,66.7\n"
)


def test_list_dataflows_filters_and_passes_fields():
    """Keyword filters datasets; UA and 30s timeout are set."""
    tool = _tool("list_dataflows")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.return_value = _json_response(200, _DATAFLOW_LIST)
        result = tool.run({"operation": "list_dataflows", "keyword": "child"})
    assert result["status"] == "success"
    assert len(result["data"]) == 1
    row = result["data"][0]
    assert row["dataflow_id"] == "CME"
    assert row["name"] == "Child Mortality"
    assert row["version"] == "1.0"
    assert row["agency_id"] == "UNICEF"
    _, kwargs = mock_get.call_args
    assert kwargs["timeout"] == 30
    assert "User-Agent" in kwargs["headers"]


def test_list_dataflows_no_keyword_returns_all():
    """No keyword returns every dataflow."""
    tool = _tool("list_dataflows")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.return_value = _json_response(200, _DATAFLOW_LIST)
        result = tool.run({"operation": "list_dataflows"})
    assert result["status"] == "success"
    assert len(result["data"]) == 2


def test_get_dimensions_orders_and_merges_codes():
    """Dimensions sort by position and merge dataflow-scoped codes."""
    tool = _tool("get_dimensions")

    def side_effect(url, params=None, headers=None, timeout=None):
        if "availableconstraint" in url:
            return _json_response(200, _CONSTRAINT)
        return _json_response(200, _DSD)

    with patch("tooluniverse.unicef_sdmx_tool.requests.get", side_effect=side_effect):
        result = tool.run({"operation": "get_dimensions", "dataflow_id": "CME"})
    assert result["status"] == "success"
    dims = result["data"]["dimensions"]
    # Dimensions sorted by position: REF_AREA(1), INDICATOR(2), SEX(3)
    assert [d["id"] for d in dims] == ["REF_AREA", "INDICATOR", "SEX"]
    assert result["data"]["key_template"] == "REF_AREA.INDICATOR.SEX"
    assert dims[0]["values_in_dataflow"] == ["AFG", "BGD"]
    assert dims[0]["n_values_in_dataflow"] == 2
    assert result["data"]["time_dimension"] == ["TIME_PERIOD"]


def test_get_dimensions_survives_missing_constraint():
    """A failed constraint call still yields ordered dimensions."""
    tool = _tool("get_dimensions")

    def side_effect(url, params=None, headers=None, timeout=None):
        if "availableconstraint" in url:
            return _json_response(404, {})
        return _json_response(200, _DSD)

    with patch("tooluniverse.unicef_sdmx_tool.requests.get", side_effect=side_effect):
        result = tool.run({"operation": "get_dimensions", "dataflow_id": "CME"})
    assert result["status"] == "success"
    dims = result["data"]["dimensions"]
    assert [d["id"] for d in dims] == ["REF_AREA", "INDICATOR", "SEX"]
    assert dims[0]["values_in_dataflow"] == []


def test_get_data_parses_csv_keeps_all_columns():
    """CSV is parsed and every column (code, label, bounds) is kept."""
    tool = _tool("get_data")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.return_value = _text_response(200, _CSV)
        result = tool.run(
            {
                "operation": "get_data",
                "dataflow_id": "CME",
                "key": "AFG.CME_MRY0..",
                "top": 100,
            }
        )
    assert result["status"] == "success"
    assert result["metadata"]["count"] == 3
    assert result["metadata"]["total_available"] == 3
    assert result["metadata"]["truncated"] is False
    row = result["data"][0]
    # Every CSV column (code + label + bounds) is preserved.
    assert row["REF_AREA"] == "AFG"
    assert row["Geographic area"] == "Afghanistan"
    assert row["Indicator"] == "Infant mortality rate"
    assert row["OBS_VALUE"] == "58.3"
    assert row["LOWER_BOUND"] == "49.3"
    assert row["UPPER_BOUND"] == "68.2"
    # labels=both requested
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["labels"] == "both"
    assert kwargs["params"]["format"] == "csv"


def test_get_data_caps_and_discloses_truncation():
    """Row cap is applied and truncation is disclosed in metadata."""
    tool = _tool("get_data")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.return_value = _text_response(200, _CSV)
        result = tool.run(
            {"operation": "get_data", "dataflow_id": "CME", "key": "AFG", "top": 2}
        )
    assert result["status"] == "success"
    assert result["metadata"]["count"] == 2
    assert result["metadata"]["total_available"] == 3
    assert result["metadata"]["truncated"] is True
    assert "truncation_note" in result["metadata"]


def test_get_data_year_filter_forwarded():
    """start_year/end_year map to SDMX startPeriod/endPeriod."""
    tool = _tool("get_data")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.return_value = _text_response(200, _CSV)
        tool.run(
            {
                "operation": "get_data",
                "dataflow_id": "CME",
                "key": "AFG",
                "start_year": 2018,
                "end_year": 2020,
            }
        )
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["startPeriod"] == "2018"
    assert kwargs["params"]["endPeriod"] == "2020"


def test_get_data_missing_dataflow_id_errors():
    """Missing dataflow_id errors without any HTTP call."""
    tool = _tool("get_data")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        result = tool.run({"operation": "get_data"})
    assert result["status"] == "error"
    assert "dataflow_id" in result["error"]
    mock_get.assert_not_called()


def test_get_data_404_returns_error_dict():
    """A 404 becomes an error dict, not an exception."""
    tool = _tool("get_data")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.return_value = _text_response(404, "")
        result = tool.run(
            {"operation": "get_data", "dataflow_id": "NOPE", "key": "AFG"}
        )
    assert result["status"] == "error"
    assert "404" in result["error"]


def test_timeout_returns_error_dict_not_raise():
    """A timeout becomes an error dict, not an exception."""
    tool = _tool("list_dataflows")
    with patch("tooluniverse.unicef_sdmx_tool.requests.get") as mock_get:
        mock_get.side_effect = requests.exceptions.Timeout()
        result = tool.run({"operation": "list_dataflows"})
    assert result["status"] == "error"
    assert "timed out" in result["error"].lower()


def test_unknown_operation_returns_error():
    """An unknown operation yields an error dict."""
    tool = _tool("list_dataflows")
    result = tool.run({"operation": "bogus"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]


def test_missing_operation_returns_error():
    """A missing operation yields an error dict."""
    tool = _tool("list_dataflows")
    result = tool.run({})
    assert result["status"] == "error"
    assert "operation" in result["error"].lower()
