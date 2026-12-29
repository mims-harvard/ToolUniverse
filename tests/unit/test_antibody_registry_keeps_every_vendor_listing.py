"""One RRID, two vendors, one of them dropped without a word.

``/api/antibodies/{id}`` answers with a LIST: the Antibody Registry registers
one RRID against every vendor that sells the antibody. AB_2298772 -- the RRID
used as the example in this tool's own description and schema -- comes back as
two listings, Millipore MAB377 and Sigma-Aldrich MAB377, with different names,
clonality and defining citations (measured live 2026-12-28; 2 of 59 sampled
RRIDs resolve to more than one). The wrapper returned ``records[0]`` and said
nothing, so a methods-section check against the current supplier of an antibody
whose vendor was acquired silently read the old listing as the whole record.

The registry also marks withdrawn products ``discDate: "Discontinued"`` -- 7 of
the first 100 "phospho" search hits carry it -- and the field was in neither
tool's output, so a discontinued antibody read exactly like one still for sale.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.antibody_registry_tool import AntibodyRegistryTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return AntibodyRegistryTool(
        {
            "name": f"AntibodyRegistry_{operation}",
            "type": "AntibodyRegistryTool",
            "fields": {"operation": operation},
        }
    )


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    return r


# /api/antibodies/2298772, trimmed to the fields the wrapper reports.
TWO_LISTINGS = [
    {
        "abId": 2298772,
        "abName": "Anti-NeuN",
        "abTarget": "NeuN",
        "clonality": "monoclonal",
        "cloneId": "A60",
        "vendorName": "Millipore",
        "catalogNum": "MAB377",
        "definingCitation": "23296594, 19399893",
        "discDate": None,
    },
    {
        "abId": 2298772,
        "abName": "Anti-NeuN Antibody, clone A60",
        "abTarget": "NeuN",
        "clonality": "unknown",
        "cloneId": "clone A60",
        "vendorName": "Sigma-Aldrich",
        "catalogNum": "MAB377",
        "definingCitation": None,
        "discDate": None,
    },
]


def test_every_vendor_listing_of_one_rrid_reaches_the_caller():
    tool = _tool("get_by_rrid")
    with patch(
        "tooluniverse.antibody_registry_tool.requests.get",
        return_value=_resp(TWO_LISTINGS),
    ):
        result = tool.run({"operation": "get_by_rrid", "rrid": "AB_2298772"})

    assert result["status"] == "success"
    data = result["data"]
    assert data["vendorName"] == "Millipore"
    assert data["vendor_listing_count"] == 2
    assert result["metadata"]["vendor_listing_count"] == 2
    assert len(data["additional_vendor_listings"]) == 1
    assert data["additional_vendor_listings"][0]["vendorName"] == "Sigma-Aldrich"
    assert data["additional_vendor_listings"][0]["clonality"] == "unknown"
    assert "Sigma-Aldrich" in result["metadata"]["note"]


def test_a_single_listing_still_says_how_many_there_are():
    tool = _tool("get_by_rrid")
    with patch(
        "tooluniverse.antibody_registry_tool.requests.get",
        return_value=_resp([TWO_LISTINGS[0]]),
    ):
        result = tool.run({"operation": "get_by_rrid", "rrid": "AB_2298772"})

    assert result["data"]["vendor_listing_count"] == 1
    assert result["data"]["additional_vendor_listings"] == []
    assert "note" not in result["metadata"]


def test_a_withdrawn_product_says_it_is_discontinued():
    tool = _tool("get_by_rrid")
    record = dict(TWO_LISTINGS[0], discDate="Discontinued")
    with patch(
        "tooluniverse.antibody_registry_tool.requests.get",
        return_value=_resp([record]),
    ):
        result = tool.run({"operation": "get_by_rrid", "rrid": "AB_2298772"})

    assert result["data"]["discontinued"] == "Discontinued"
    # The registry's own field name is not leaked in place of a plain one.
    assert "discDate" not in result["data"]


def test_search_reports_discontinued_and_accepts_limit():
    """`limit` was accepted and ignored: size=10 answered a request for 50."""
    tool = _tool("search")
    payload = {
        "items": [dict(TWO_LISTINGS[0], discDate="Discontinued")],
        "totalElements": 1,
        "page": 1,
    }
    asked = {}

    def get(url, params=None, **_kwargs):
        asked.update(params or {})
        return _resp(payload)

    with patch("tooluniverse.antibody_registry_tool.requests.get", side_effect=get):
        result = tool.run({"operation": "search", "query": "phospho", "limit": 50})

    assert result["status"] == "success"
    assert asked["size"] == 50
    assert result["metadata"]["size"] == 50
    assert result["data"][0]["discontinued"] == "Discontinued"
