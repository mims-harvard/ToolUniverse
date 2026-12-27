"""Mocked regressions for the L1000FWD lookup tools."""

from unittest.mock import Mock

import pytest

from tooluniverse.l1000fwd_lookup_tool import L1000FWDLookupTool

pytestmark = pytest.mark.unit


def _run(operation, arguments):
    """Dispatch as the framework does: inject the configured operation."""
    tool = L1000FWDLookupTool(
        {"name": f"L1000FWD_{operation}", "fields": {"operation": operation}}
    )
    return tool.run({**arguments, "operation": operation})


def _response(payload, status_code=200):
    response = Mock()
    response.status_code = status_code
    response.json.return_value = payload
    return response


def test_get_signature_shapes_gene_content(monkeypatch):
    captured = {}

    def get(url, headers, timeout):
        captured.update({"url": url, "headers": headers, "timeout": timeout})
        return _response(
            {
                "sig_id": "CPC014_VCAP_6H:BRD-K53972329-001-01-3:10",
                "cell_id": "VCAP",
                "pert_desc": "CT-INCB",
                "pert_id": "BRD-K53972329",
                "pert_dose": 10.0,
                "pert_time": 6,
                "up_genes": ["SSPN", "ELANE"],
                "down_genes": ["PCK2", "RAB4A"],
                "combined_genes": ["SSPN", "PCK2"],
                "distil_id": ["CPC014_VCAP_6H_X1_F1B3_DUO52HI53LO:D14"],
                "batch": "CPC014_VCAP_6H",
                "pvalue": 0.0,
                "mean_cosine_dist_centered_by_batch": 0.78,
            }
        )

    monkeypatch.setattr("tooluniverse.l1000fwd_lookup_tool.requests.get", get)
    result = _run(
        "get_signature", {"sig_id": "CPC014_VCAP_6H:BRD-K53972329-001-01-3:10"}
    )
    # sig_id must be URL-encoded (the colon is escaped) in the request path.
    assert "CPC014_VCAP_6H%3A" in captured["url"]
    assert captured["timeout"] == 30
    assert result["status"] == "success"
    assert result["data"]["cell_line"] == "VCAP"
    assert result["data"]["perturbagen"] == "CT-INCB"
    assert result["data"]["up_genes"] == ["SSPN", "ELANE"]
    assert result["data"]["down_genes"] == ["PCK2", "RAB4A"]


def test_get_signature_missing_id_is_error():
    result = _run("get_signature", {})
    assert result["status"] == "error"
    assert "sig_id" in result["error"]


def test_get_signature_unknown_id_returns_error(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.l1000fwd_lookup_tool.requests.get",
        lambda url, headers, timeout: _response("Internal Server Error", 500),
    )
    result = _run("get_signature", {"sig_id": "NOT_A_REAL_SIG"})
    assert result["status"] == "error"
    assert "NOT_A_REAL_SIG" in result["error"]


def test_resolve_drug_returns_pert_ids(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.l1000fwd_lookup_tool.requests.get",
        lambda url, headers, timeout: _response(
            [
                {"Name": "TRICHOSTATIN-A", "pert_id": "BRD-K68202742"},
                {"Name": "TRICHOSTATIN-A", "pert_id": "BRD-A19037878"},
            ]
        ),
    )
    result = _run("resolve_drug", {"drug_name": "trichostatin"})
    assert result["status"] == "success"
    assert result["metadata"]["match_count"] == 2
    assert result["data"][0]["pert_id"] == "BRD-K68202742"


def test_resolve_drug_empty_match_is_success(monkeypatch):
    """An empty synonyms list is a successful 'no match', not an error."""
    monkeypatch.setattr(
        "tooluniverse.l1000fwd_lookup_tool.requests.get",
        lambda url, headers, timeout: _response([]),
    )
    result = _run("resolve_drug", {"drug_name": "zzqqxx123"})
    assert result["status"] == "success"
    assert result["data"] == []
    assert result["metadata"]["match_count"] == 0


def test_missing_operation_is_error():
    """With no configured/injected operation the tool errors, never raises."""
    tool = L1000FWDLookupTool({"name": "L1000FWD_x"})
    result = tool.run({"sig_id": "x"})
    assert result["status"] == "error"
    assert "operation" in result["error"]
