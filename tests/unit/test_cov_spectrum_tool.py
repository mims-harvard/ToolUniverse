"""Mocked unit tests for the CoV-Spectrum (GenSpectrum LAPIS) tools.

These never hit the network: ``requests.get`` is patched so the tests assert the
wrapper's request construction, response shaping, and error handling.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.cov_spectrum_tool import CoVSpectrumTool

pytestmark = pytest.mark.unit


def _resp(json_data, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = json_data
    if status >= 400:
        err = requests.exceptions.HTTPError(response=resp)
        resp.raise_for_status.side_effect = err
    else:
        resp.raise_for_status.return_value = None
    return resp


def _aggregated_tool():
    return CoVSpectrumTool(
        {
            "name": "CoVSpectrum_aggregate_prevalence",
            "fields": {"operation": "aggregated"},
        }
    )


def _mutations_tool():
    return CoVSpectrumTool(
        {"name": "CoVSpectrum_lineage_mutations", "fields": {"operation": "mutations"}}
    )


def test_aggregated_builds_params_and_shapes_rows():
    payload = {
        "data": [
            {"count": 72, "date": "2022-07-13"},
            {"count": 57, "date": "2022-07-08"},
        ],
        "info": {"dataVersion": "123", "lapisVersion": "0.9.3"},
    }
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get", return_value=_resp(payload)
    ) as mock_get:
        out = _aggregated_tool().run(
            {
                "pango_lineage": "BA.5*",
                "amino_acid_mutations": "S:L452R,S:F486V",
                "country": "USA",
                "group_by": "date",
                "date_from": "2022-07-01",
            }
        )
    assert out["status"] == "success"
    assert out["data"] == payload["data"]
    assert out["metadata"]["grouped_by"] == ["date"]
    assert out["metadata"]["returned"] == 2
    assert out["metadata"]["api_info"]["dataVersion"] == "123"
    _, kwargs = mock_get.call_args
    params = kwargs["params"]
    assert params["pangoLineage"] == "BA.5*"
    assert params["aminoAcidMutations"] == ["S:L452R", "S:F486V"]
    assert params["country"] == "USA"
    assert params["fields"] == ["date"]
    assert params["dateFrom"] == "2022-07-01"


def test_aggregated_total_count_for_single_ungrouped_row():
    payload = {"data": [{"count": 4096}], "info": {}}
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get", return_value=_resp(payload)
    ):
        out = _aggregated_tool().run({"pango_lineage": "XBB.1.5"})
    assert out["status"] == "success"
    assert out["metadata"]["total_count"] == 4096


def test_aggregated_rejects_bad_group_field():
    out = _aggregated_tool().run({"group_by": "lineage_bogus"})
    assert out["status"] == "error"
    assert "group_by" in out["error"]


def test_aggregated_rejects_non_integer_limit():
    out = _aggregated_tool().run({"limit": "lots"})
    assert out["status"] == "error"
    assert "limit" in out["error"]


def test_mutations_shapes_rows_and_detects_more():
    # Tool requests limit+1 to detect a further page; return 3 for a cap of 2.
    payload = {
        "data": [
            {
                "mutation": "E:T9I",
                "sequenceName": "E",
                "position": 9,
                "mutationFrom": "T",
                "mutationTo": "I",
                "proportion": 0.99,
                "count": 15252,
                "coverage": 15274,
            },
            {
                "mutation": "M:D3N",
                "sequenceName": "M",
                "position": 3,
                "mutationFrom": "D",
                "mutationTo": "N",
                "proportion": 0.97,
                "count": 13153,
                "coverage": 13545,
            },
            {
                "mutation": "M:Q19E",
                "sequenceName": "M",
                "position": 19,
                "mutationFrom": "Q",
                "mutationTo": "E",
                "proportion": 0.98,
                "count": 14006,
                "coverage": 14195,
            },
        ],
        "info": {},
    }
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get", return_value=_resp(payload)
    ) as mock_get:
        out = _mutations_tool().run(
            {"pango_lineage": "BA.5", "min_proportion": 0.9, "limit": 2}
        )
    assert out["status"] == "success"
    assert len(out["data"]) == 2
    assert out["data"][0] == {
        "mutation": "E:T9I",
        "gene": "E",
        "position": 9,
        "from": "T",
        "to": "I",
        "proportion": 0.99,
        "count": 15252,
        "coverage": 15274,
    }
    assert out["metadata"]["has_more"] is True
    assert out["metadata"]["mutation_type"] == "aminoAcidMutations"
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["minProportion"] == 0.9
    assert kwargs["params"]["limit"] == 3  # cap + 1 sentinel


def test_mutations_nucleotide_endpoint_selected():
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get",
        return_value=_resp({"data": [], "info": {}}),
    ) as mock_get:
        out = _mutations_tool().run(
            {"pango_lineage": "BA.5", "mutation_type": "nucleotide"}
        )
    assert out["status"] == "success"
    url = mock_get.call_args[0][0]
    assert url.endswith("/sample/nucleotideMutations")


def test_mutations_zero_proportion_is_preserved():
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get",
        return_value=_resp({"data": [], "info": {}}),
    ) as mock_get:
        _mutations_tool().run({"pango_lineage": "BA.5", "min_proportion": 0})
    assert mock_get.call_args[1]["params"]["minProportion"] == 0


def test_mutations_rejects_bad_min_proportion():
    out = _mutations_tool().run({"pango_lineage": "BA.5", "min_proportion": 2})
    assert out["status"] == "error"
    assert "min_proportion" in out["error"]


def test_http_error_returns_error_dict():
    """A LAPIS 4xx becomes an error dict, never a raised exception."""
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get",
        return_value=_resp({"error": "bad field"}, status=400),
    ):
        out = _aggregated_tool().run({"group_by": "country"})
    assert out["status"] == "error"
    assert "400" in out["error"]


def test_timeout_returns_error_dict():
    """A request timeout becomes an error dict, never a raised exception."""
    with patch(
        "tooluniverse.cov_spectrum_tool.requests.get",
        side_effect=requests.exceptions.Timeout,
    ):
        out = _aggregated_tool().run({"pango_lineage": "BA.5"})
    assert out["status"] == "error"
    assert "timed out" in out["error"]
