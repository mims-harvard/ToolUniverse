"""Unit tests for MSigPortalTool (mSigPortal mutational-signature API wrapper).

All HTTP is mocked: these tests exercise operation routing (including the
no-operation path that relies on fields.operation), parameter validation,
response shaping, and error handling, without hitting the live API.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.msigportal_tool import MSigPortalTool

pytestmark = pytest.mark.unit


def _make_tool(operation):
    return MSigPortalTool(
        {
            "name": f"mSigPortal_{operation}",
            "type": "MSigPortalTool",
            "fields": {"operation": operation},
            "parameter": {
                "type": "object",
                "properties": {"operation": {"type": "string", "enum": [operation]}},
                "required": [],
            },
        }
    )


def _mock_get(payload):
    resp = MagicMock()
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


PROFILE_ROWS = [
    {
        "id": 1,
        "signatureSetName": "COSMIC_v3.4_Signatures_GRCh37_SBS96",
        "signatureName": "SBS4",
        "mutationType": "A[C>A]A",
        "contribution": 0.0421,
        "profile": "SBS",
        "matrix": 96,
    },
    {
        "id": 2,
        "signatureSetName": "COSMIC_v3.4_Signatures_GRCh37_SBS96",
        "signatureName": "SBS4",
        "mutationType": "A[C>A]C",
        "contribution": 0.0332,
        "profile": "SBS",
        "matrix": 96,
    },
]

ETIOLOGY_ROWS = [
    {
        "id": 4,
        "category": "CancerSpecificSignatures_2022",
        "etiology": "Smoking",
        "signature": "SBS4",
        "json": {"description": "Aetiology: associated with smoking."},
    }
]

OPTIONS_ROWS = [
    {
        "source": "Reference_signatures",
        "profile": "ID",
        "matrix": 83,
        "signatureSetName": "COSMIC_v3.4_Signatures_GRCh37_ID83",
        "signatureName": "ID1",
    }
]


def test_get_signature_profile_no_operation_arg_uses_fields():
    """The documented example never passes `operation`; fields.operation must
    route it and the full row set must be preserved."""
    tool = _make_tool("get_signature_profile")
    with patch.object(
        requests.Session, "get", return_value=_mock_get(PROFILE_ROWS)
    ) as mock:
        result = tool.run(
            {
                "signatureSetName": "COSMIC_v3.4_Signatures_GRCh37_SBS96",
                "signatureName": "SBS4",
            }
        )
    assert result["status"] == "success"
    assert result["data"] == PROFILE_ROWS
    assert result["metadata"]["count"] == 2
    assert result["metadata"]["signature_names"] == ["SBS4"]
    # None-valued params must be stripped from the outgoing request.
    sent_params = mock.call_args.kwargs["params"]
    assert "signatureName" in sent_params
    assert None not in sent_params.values()


def test_get_signature_profile_requires_set_name():
    tool = _make_tool("get_signature_profile")
    with patch.object(requests.Session, "get") as mock:
        result = tool.run({"signatureName": "SBS1"})
    assert result["status"] == "error"
    assert "signatureSetName" in result["error"]
    mock.assert_not_called()


def test_list_signature_sets_reports_has_more_and_unique_sets():
    tool = _make_tool("list_signature_sets")
    with patch.object(requests.Session, "get", return_value=_mock_get(OPTIONS_ROWS)):
        result = tool.run({"source": "Reference_signatures", "limit": 1})
    assert result["status"] == "success"
    assert result["metadata"]["count"] == 1
    assert result["metadata"]["has_more"] is True  # len == limit
    assert result["metadata"]["signature_set_names"] == [
        "COSMIC_v3.4_Signatures_GRCh37_ID83"
    ]


def test_get_signature_etiology_returns_rows():
    tool = _make_tool("get_signature_etiology")
    with patch.object(requests.Session, "get", return_value=_mock_get(ETIOLOGY_ROWS)):
        result = tool.run({"signature": "SBS4"})
    assert result["status"] == "success"
    assert result["data"][0]["etiology"] == "Smoking"
    assert result["metadata"]["categories"] == ["CancerSpecificSignatures_2022"]


def test_unknown_operation_errors():
    """An unrecognized operation returns an error dict, not a raise."""
    tool = _make_tool("get_signature_profile")
    result = tool.run({"operation": "no_such_op"})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]


def test_bad_limit_rejected():
    """A non-integer limit is rejected before any HTTP call."""
    tool = _make_tool("list_signature_sets")
    with patch.object(requests.Session, "get") as mock:
        result = tool.run({"limit": "abc"})
    assert result["status"] == "error"
    assert "limit" in result["error"]
    mock.assert_not_called()


def test_timeout_returns_error_dict():
    """A request timeout is surfaced as a structured error dict."""
    tool = _make_tool("get_signature_etiology")
    with patch.object(
        requests.Session, "get", side_effect=requests.exceptions.Timeout()
    ):
        result = tool.run({"signature": "SBS1"})
    assert result["status"] == "error"
    assert "timed out" in result["error"]


def test_http_error_returns_error_dict():
    """An upstream HTTP error is reported with its status code."""
    tool = _make_tool("list_signature_sets")
    err_resp = MagicMock()
    err_resp.status_code = 503
    http_err = requests.exceptions.HTTPError(response=err_resp)
    with patch.object(requests.Session, "get", side_effect=http_err):
        result = tool.run({})
    assert result["status"] == "error"
    assert "503" in result["error"]
