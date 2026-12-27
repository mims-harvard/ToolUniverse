"""`get_approved_products` must surface the Reference Standard designation.

A Drugs@FDA product carries three distinct bioequivalence flags:
`reference_drug` (the Reference Listed Drug), `te_code` (the therapeutic
equivalence code) and `reference_standard` (the product used as the
bioequivalence comparator for ANDA submissions). Measured live 2026-12-12
against https://api.fda.gov/drug/drugsfda.json, `reference_standard` is a
separate flag, not a synonym of `reference_drug`:

    NDA020812 product 002 -> reference_drug=Yes, reference_standard=Yes
    NDA020812 product 001 -> reference_drug=Yes, reference_standard=No

`_get_approved_products` returned `reference_drug` and `te_code` but dropped
`reference_standard`, so the third leg of the equivalence story was silently
absent from a tool whose own description promises product details including
therapeutic-equivalence information.

Hermetic: `requests.get` is stubbed and the other egress doors are blocked.
"""

import socket
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import requests  # noqa: E402

from tooluniverse.openfda_approval_tool import OpenFDAApprovalTool  # noqa: E402

pytestmark = pytest.mark.unit


# NDA020812 as openFDA returns it: two products that agree on reference_drug
# but disagree on reference_standard, so dropping the latter is not harmless.
NDA020812 = {
    "application_number": "NDA020812",
    "sponsor_name": "SOME SPONSOR",
    "openfda": {},
    "submissions": [],
    "products": [
        {
            "product_number": "001",
            "brand_name": "DRUG A",
            "active_ingredients": [{"name": "INGREDIENT", "strength": "10MG"}],
            "dosage_form": "TABLET",
            "route": "ORAL",
            "marketing_status": "Prescription",
            "reference_drug": "Yes",
            "reference_standard": "No",
            "te_code": "AB",
        },
        {
            "product_number": "002",
            "brand_name": "DRUG A",
            "active_ingredients": [{"name": "INGREDIENT", "strength": "20MG"}],
            "dosage_form": "TABLET",
            "route": "ORAL",
            "marketing_status": "Prescription",
            "reference_drug": "Yes",
            "reference_standard": "Yes",
            "te_code": "AB",
        },
    ],
}


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def _blocked(*args, **kwargs):  # pragma: no cover - only runs on a leak
        raise AssertionError("network call attempted in a hermetic test")

    monkeypatch.setattr(requests, "request", _blocked)
    monkeypatch.setattr(requests.Session, "request", _blocked)
    monkeypatch.setattr(socket, "create_connection", _blocked)
    monkeypatch.setattr(requests, "get", _blocked)


def _serve(results):
    def _fake_get(url, params=None, timeout=None):
        params = params or {}
        return _FakeResponse(
            {
                "meta": {
                    "results": {
                        "skip": params.get("skip", 0),
                        "limit": params.get("limit"),
                        "total": len(results),
                    }
                },
                "results": results,
            }
        )

    return _fake_get


def test_get_approved_products_surfaces_reference_standard():
    tool = OpenFDAApprovalTool({"name": "test", "parameter": {}})
    with patch.object(requests, "get", _serve([NDA020812])):
        result = tool.run(
            {
                "operation": "get_approved_products",
                "application_number": "NDA020812",
            }
        )

    assert result["status"] == "success", result
    products = result["data"]["products"]
    assert len(products) == 2

    by_number = {p["product_number"]: p for p in products}
    # The flag must reach the caller for every product...
    for prod in products:
        assert "reference_standard" in prod, (
            "reference_standard dropped from an approved-product record while "
            "reference_drug and te_code were kept"
        )
    # ...and it must carry the per-product value, not be collapsed into
    # reference_drug (which is 'Yes' for both products here).
    assert by_number["001"]["reference_standard"] == "No"
    assert by_number["002"]["reference_standard"] == "Yes"
    assert by_number["001"]["reference_drug"] == "Yes"
    assert by_number["002"]["reference_drug"] == "Yes"
