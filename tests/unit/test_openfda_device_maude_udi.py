"""A MAUDE adverse-event device row must carry its UDI-DI.

openFDA's device/event records carry, per device, a `udi_di` (the UDI device
identifier) and its publishable form `udi_public`. Measured live 2026-12-12
against https://api.fda.gov/device/event.json?search=device.generic_name:
pacemaker, these are populated on the reports that reference a UDI
(e.g. '00885074200675').

`_search_adverse_events` returned the brand name, model number, catalog number
and manufacturer of each device but dropped `udi_di`/`udi_public`. The UDI-DI
is the key the GUDID / UDI database is looked up on -- the sibling
OpenFDADevice_search_udi tool matches on exactly this identifier (`primary_di`)
-- so a MAUDE row could not be joined to the device's registered UDI record,
the one cross-reference that ties a report to the physical device.

Hermetic: requests.get is stubbed and no network is touched.
"""

import sys
from pathlib import Path
from unittest.mock import patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

import requests  # noqa: E402

from tooluniverse.openfda_device_tool import OpenFDADeviceTool  # noqa: E402

pytestmark = pytest.mark.unit


# One device/event report with a device carrying a UDI-DI, as openFDA returns.
MAUDE_REPORT = {
    "report_number": "1234567-2024-00001",
    "mdr_report_key": "99999999",
    "event_type": "Injury",
    "product_problems": ["Device Malfunction"],
    "device": [
        {
            "brand_name": "SOME PACEMAKER",
            "generic_name": "PACEMAKER",
            "manufacturer_d_name": "SOME MFR",
            "model_number": "H170",
            "catalog_number": "CAT-1",
            "device_availability": "Returned To Manufacturer",
            "udi_di": "00885074200675",
            "udi_public": "00885074200675",
        }
    ],
    "patient": [],
}


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _fake_get(url, params=None, timeout=None):
    return _FakeResponse(
        {"meta": {"results": {"total": 1}}, "results": [MAUDE_REPORT]}
    )


def test_maude_device_row_carries_udi_di():
    tool = OpenFDADeviceTool(
        {
            "name": "test",
            "fields": {"operation": "search_adverse_events"},
        }
    )
    with patch.object(requests, "get", _fake_get):
        result = tool.run({"device_name": "pacemaker", "limit": 1})

    assert result["status"] == "success", result
    device = result["data"][0]["devices"][0]
    assert device.get("udi_di") == "00885074200675", (
        "udi_di dropped from a MAUDE device row -- the join key to the UDI "
        "database the sibling search_udi tool is looked up on"
    )
    assert device.get("udi_public") == "00885074200675"
