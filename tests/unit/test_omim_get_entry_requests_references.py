"""Regression tests for OMIM_get_entry section coverage.

``OMIM_get_entry`` is the detail tool for an OMIM record and its description
promises "text description, clinical features, inheritance, molecular genetics,
and references". The OMIM API only returns a section when that section is named
in the ``include`` request parameter, and the old default --
``text,clinicalSynopsis,geneMap`` -- asked for none of the molecular-genetics
or bibliographic sections. So every call silently dropped exactly what the
description said it returned: measured on cystic fibrosis (219700) the entry
carries 301 references the caller never received, and on CFTR (602421) 138
allelic variants and 289 references.

The fix widens the default ``include`` to request ``allelicVariantList``,
``referenceList`` and ``externalLinks`` as well. These tests assert the request
the wrapper builds, so they fail on origin/main (whose default include names
none of the three) and pass after the fix. A live test exercises the real API
when a key is present.
"""

import json
import os
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "omim_tools.json"
)


def _entry_config():
    cfg = json.loads(_CONFIG.read_text())
    return next(c for c in cfg if c["name"] == "OMIM_get_entry")


def _tool():
    from tooluniverse.omim_tool import OMIMTool

    t = OMIMTool(_entry_config())
    # Credential resolution is independent of this test; pretend a key exists so
    # run() reaches the HTTP call under mock.
    t.credential = lambda name: "TESTKEY" if name == "OMIM_API_KEY" else None
    return t


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


_REQUIRED_SECTIONS = ("allelicVariantList", "referenceList", "externalLinks")


class TestOMIMGetEntryRequestsReferences(unittest.TestCase):
    def test_default_include_names_the_promised_sections(self):
        captured = {}

        def fake_get(url, params=None, timeout=None, headers=None):
            captured["params"] = params
            return _resp({"omim": {"entryList": [{"entry": {"mimNumber": 219700}}]}})

        with patch("tooluniverse.omim_tool.requests.get", side_effect=fake_get):
            _tool().run({"operation": "get_entry", "mim_number": "219700"})

        include = captured["params"]["include"]
        for section in _REQUIRED_SECTIONS:
            self.assertIn(
                section,
                include,
                f"{section} must be in the default include; got {include!r}",
            )

    def test_config_default_include_names_the_promised_sections(self):
        cfg = _entry_config()
        default = cfg["parameter"]["properties"]["include"]["default"]
        for section in _REQUIRED_SECTIONS:
            self.assertIn(section, default)

    def test_returned_sections_reach_the_caller(self):
        payload = {
            "omim": {
                "entryList": [
                    {
                        "entry": {
                            "mimNumber": 219700,
                            "referenceList": [{"reference": {"referenceNumber": 1}}],
                            "allelicVariantList": [{"allelicVariant": {"number": 1}}],
                            "externalLinks": {"uniProtIDs": "P13569"},
                        }
                    }
                ]
            }
        }
        with patch(
            "tooluniverse.omim_tool.requests.get", return_value=_resp(payload)
        ):
            data = _tool().run(
                {"operation": "get_entry", "mim_number": "219700"}
            )["data"]
        self.assertEqual(len(data["referenceList"]), 1)
        self.assertEqual(len(data["allelicVariantList"]), 1)
        self.assertEqual(data["externalLinks"]["uniProtIDs"], "P13569")

    @unittest.skipUnless(
        os.environ.get("OMIM_API_KEY"), "OMIM_API_KEY not set; live check skipped"
    )
    def test_live_entry_carries_references(self):
        from tooluniverse.omim_tool import OMIMTool

        data = OMIMTool(_entry_config()).run(
            {"operation": "get_entry", "mim_number": "219700"}
        )["data"]
        self.assertIn("referenceList", data)
        self.assertGreater(len(data["referenceList"]), 50)


if __name__ == "__main__":
    unittest.main()
