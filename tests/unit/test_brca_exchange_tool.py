"""Unit tests for the BRCA Exchange tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.brca_exchange_tool import BRCAExchangeTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return BRCAExchangeTool(
        {
            "name": f"BRCAExchange_{operation}",
            "type": "BRCAExchangeTool",
            "fields": {"operation": operation},
        }
    )


_VARIANT_RECORD = {
    "id": 1396149,
    "Gene_Symbol": "BRCA1",
    "HGVS_cDNA": "NM_007294.4:c.68_69del",
    "HGVS_Protein": "NP_009225.1:p.(Glu23ValfsTer17)",
    "Pathogenicity_expert": "Pathogenic",
    "Pathogenicity_all": "Pathogenic (ClinVar); Pathogenic (ENIGMA)",
    "Clinical_significance_ENIGMA": "Pathogenic",
    "Genomic_Coordinate_hg38": "chr17:g.43124027:ACT>A",
    "CA_ID": "CA003783",
    "Synonyms": "185delAG,c.68_69delAG",
}

_SEARCH_ENVELOPE = {
    "count": 1,
    "deletedCount": 0,
    "synonyms": 1,
    "releaseName": None,
    "data": [_VARIANT_RECORD],
}

_COUNTS = {
    "total": 77279,
    "brca1": {"total": 37029, "pathogenic": 2237, "benign": 640},
    "brca2": {"total": 40250, "pathogenic": 2645, "benign": 704},
    "enigma": 7496,
}


def _resp(status_code=200, json_data=None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.raise_for_status.return_value = None
    resp.json.return_value = json_data if json_data is not None else {}
    return resp


def test_search_success_passes_through_full_record():
    tool = _tool("search_variants")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(200, _SEARCH_ENVELOPE)
        result = tool.run({"search_term": "c.68_69delAG"})

    assert result["status"] == "success"
    assert result["count"] == 1
    assert result["synonym_matches"] == 1
    assert result["returned"] == 1
    # Whole record passed through, no field dropped.
    v = result["variants"][0]
    assert v["Gene_Symbol"] == "BRCA1"
    assert v["Pathogenicity_expert"] == "Pathogenic"
    assert v["id"] == 1396149
    # Pagination params were forwarded, and the search is not narrowed to
    # one source.
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["search_term"] == "c.68_69delAG"
    assert kwargs["params"]["include"] == "all"
    assert kwargs["params"]["page_size"] == 10
    assert kwargs["params"]["page_num"] == 0
    assert kwargs["timeout"] == 30
    assert "User-Agent" in kwargs["headers"]


def test_search_missing_term_returns_error_without_request():
    tool = _tool("search_variants")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        result = tool.run({})
    assert result["status"] == "error"
    assert "search_term" in result["error"]
    mock_get.assert_not_called()


def test_search_page_size_clamped_and_order_by_forwarded():
    tool = _tool("search_variants")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(200, _SEARCH_ENVELOPE)
        tool.run(
            {
                "search_term": "BRCA1",
                "page_size": 9999,
                "page_num": -5,
                "order_by": "Gene_Symbol",
            }
        )
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["page_size"] == 100
    assert kwargs["params"]["page_num"] == 0
    assert kwargs["params"]["order_by"] == "Gene_Symbol"
    assert kwargs["params"]["direction"] == "ascending"


def test_get_variant_success():
    tool = _tool("get_variant")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(200, {"data": [_VARIANT_RECORD]})
        result = tool.run({"variant_id": 1396149})
    assert result["status"] == "success"
    assert result["variant"]["CA_ID"] == "CA003783"
    _, kwargs = mock_get.call_args
    assert kwargs["params"]["variant_id"] == 1396149


def test_get_variant_empty_data_returns_error():
    tool = _tool("get_variant")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(200, {"data": []})
        result = tool.run({"variant_id": 1})
    assert result["status"] == "error"
    assert "No variant" in result["error"]


def test_get_variant_bad_id_type():
    tool = _tool("get_variant")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        result = tool.run({"variant_id": "not-a-number"})
    assert result["status"] == "error"
    mock_get.assert_not_called()


def test_get_variant_counts_success():
    tool = _tool("get_variant_counts")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(200, _COUNTS)
        result = tool.run({})
    assert result["status"] == "success"
    assert result["counts"]["total"] == 77279
    assert result["counts"]["brca1"]["pathogenic"] == 2237


def test_timeout_returns_error_dict():
    tool = _tool("get_variant_counts")
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.side_effect = requests.exceptions.Timeout()
        result = tool.run({})
    assert result["status"] == "error"
    assert "timed out" in result["error"].lower()


def test_http_error_returns_error_dict():
    tool = _tool("get_variant")
    err = requests.exceptions.HTTPError()
    err.response = MagicMock(status_code=500)
    resp = _resp(500)
    resp.raise_for_status.side_effect = err
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = resp
        result = tool.run({"variant_id": 999999999})
    assert result["status"] == "error"
    assert "500" in result["error"]


def test_unknown_operation_returns_error():
    tool = _tool("bogus")
    result = tool.run({})
    assert result["status"] == "error"
    assert "Unknown operation" in result["error"]


def test_search_is_not_restricted_to_variants_with_an_enigma_record():
    """`include` filters rows, so asking for one source hid the rest.

    Measured live 2026-12-28: search_term='c.5096' returns 28 records with
    include=Variant_in_ENIGMA, 139 with include=all, and 0 with no include
    at all. The 111 variants that carry no ENIGMA record were reported as
    absent, which for a classification lookup reads as "no such variant".
    """
    tool = _tool("search_variants")
    # A record BRCA Exchange holds but that has no ENIGMA entry: exactly the
    # kind the ENIGMA-only filter dropped.
    envelope = {
        "count": 139,
        "synonyms": 135,
        "data": [dict(_VARIANT_RECORD, id=1367419, Variant_in_ENIGMA=False)],
    }
    with patch("tooluniverse.brca_exchange_tool.requests.get") as mock_get:
        mock_get.return_value = _resp(200, envelope)
        result = tool.run({"search_term": "c.5096"})

    _, kwargs = mock_get.call_args
    assert kwargs["params"]["include"] != "Variant_in_ENIGMA"
    assert result["count"] == 139
    assert result["variants"][0]["Variant_in_ENIGMA"] is False
