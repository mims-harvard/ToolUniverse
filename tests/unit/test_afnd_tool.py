"""Unit tests for the AFND (Allele Frequency Net Database) tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import patch, MagicMock

import pytest
import requests

from tooluniverse.afnd_tool import AFNDTool

pytestmark = pytest.mark.unit


def _tool():
    return AFNDTool(
        {
            "name": "AFND_search_hla_allele_frequencies",
            "type": "AFNDTool",
            "fields": {"operation": "search_hla_allele_frequencies"},
        }
    )


_SAMPLE_ENVELOPE = {
    "content": [
        {
            "allele": "A*01:01",
            "geneFrequency": 0.125,
            "phenoFrequency": 0.0,
            "countryCode": "ARM",
            "population": "Armenia combined Regions",
            "populationId": "3238",
            "populationStandard": "Gold",
            "sampleSize": 100,
            "sampleYear": "2011",
            "typeStudy": "Bone Marrow Registry",
            "dataset": None,
            "ethnicity": "Arab",
            "calculatedFrequency": None,
            "notes": "",
        }
    ],
    "totalElements": 437,
    "currentPage": 1,
    "size": 50,
    "totalPages": 9,
}


def _mock_response(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json.return_value = json_data if json_data is not None else {}
    return resp


def test_search_success_passes_through_all_fields():
    tool = _tool()
    with patch("tooluniverse.afnd_tool.requests.get") as mock_get:
        mock_get.return_value = _mock_response(200, _SAMPLE_ENVELOPE)
        result = tool.run({"allele": "A*01:01", "size": 50})

    assert result["status"] == "success"
    assert result["totalElements"] == 437
    assert result["totalPages"] == 9
    # Whole record passed through, no field dropped.
    record = result["content"][0]
    assert record["allele"] == "A*01:01"
    assert record["geneFrequency"] == 0.125
    assert record["populationStandard"] == "Gold"
    assert "calculatedFrequency" in record
    # Filter + pagination params were forwarded.
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["allele"] == "A*01:01"
    assert kwargs["params"]["size"] == 50
    assert kwargs["params"]["currentPage"] == 1
    assert kwargs["timeout"] == 30
    assert "User-Agent" in kwargs["headers"]


def test_operation_defaults_from_config_without_operation_arg():
    tool = _tool()
    with patch("tooluniverse.afnd_tool.requests.get") as mock_get:
        mock_get.return_value = _mock_response(200, _SAMPLE_ENVELOPE)
        result = tool.run({"locus": "DRB1"})
    assert result["status"] == "success"


def test_requires_at_least_one_filter():
    tool = _tool()
    with patch("tooluniverse.afnd_tool.requests.get") as mock_get:
        result = tool.run({"size": 10})
    assert result["status"] == "error"
    assert "filter" in result["error"].lower()
    mock_get.assert_not_called()


def test_size_clamped_and_page_floored():
    tool = _tool()
    with patch("tooluniverse.afnd_tool.requests.get") as mock_get:
        mock_get.return_value = _mock_response(200, _SAMPLE_ENVELOPE)
        tool.run({"allele": "A*01:01", "size": 9999, "currentPage": 0})
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["size"] == 500
    assert kwargs["params"]["currentPage"] == 1


def test_http_500_returns_error_dict():
    tool = _tool()
    with patch("tooluniverse.afnd_tool.requests.get") as mock_get:
        mock_get.return_value = _mock_response(500, {})
        result = tool.run({"allele": "A*01:01"})
    assert result["status"] == "error"
    assert "500" in result["error"]


def test_timeout_returns_error_dict_not_raise():
    tool = _tool()
    with patch("tooluniverse.afnd_tool.requests.get") as mock_get:
        mock_get.side_effect = requests.exceptions.Timeout()
        result = tool.run({"allele": "A*01:01"})
    assert result["status"] == "error"
    assert "timed out" in result["error"].lower()


def test_unknown_operation_returns_error():
    """An unrecognised operation yields an error dict rather than raising."""
    tool = _tool()
    result = tool.run({"operation": "bogus", "allele": "A*01:01"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]
