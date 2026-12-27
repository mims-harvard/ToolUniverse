"""Regression tests for EGA study/dataset field coverage (mocked HTTP).

``EGA_get_study`` and ``EGA_get_dataset`` are detail tools -- each resolves one
accession to its public record. Two detail fields the EGA metadata API answers
were never read:

- A study's ``abstract`` is a distinct field from its short ``description``
  blurb and is usually the longer of the two: of 400 studies sampled, 197 carry
  an abstract that differs from the description and 142 carry substantially
  more text in it. It is the scientific summary a reader of a data-availability
  accession came for, and it was dropped.
- A dataset's ``is_in_beacon`` (whether the dataset is queryable through the
  GA4GH Beacon network) and ``is_deprecated`` (whether EGA withdrew it) were
  both dropped, even though the sibling ``get_study`` operation already returns
  ``is_deprecated``.

On origin/main these keys are absent from the returned ``data`` dict, so the
assertions here fail.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

# Real EGAS00001000002 shape (text trimmed); abstract differs from description.
_STUDY = {
    "accession_id": "EGAS00001000002",
    "title": "Breast Cancer 560 whole genomes",
    "description": "This study's purpose is to use data generated in whole "
    "genome and exome Breast Cancer sequencing.",
    "abstract": "All cancers arise due to somatically acquired mutations in "
    "their genomes which are of several types.",
    "study_type": "Cancer Genomics",
    "pubmed_ids": None,
    "external_links": [{"label": "project", "url": "https://example.org/x"}],
    "is_released": True,
    "released_date": "2013-01-01T00:00:00+01:00",
    "is_deprecated": False,
}

_DATASET = {
    "accession_id": "EGAD00000000001",
    "title": "WTCCC1 1958BC control dataset",
    "description": "WTCCC1 project samples from 1958 British Birth Cohort",
    "dataset_types": None,
    "technologies": ["Affymetrix 500K"],
    "num_samples": 1504,
    "access_type": "controlled",
    "is_in_beacon": True,
    "is_released": True,
    "released_date": "2016-11-29T01:00:00+01:00",
    "is_deprecated": True,
    "policy_accession_id": "EGAP00001000391",
}


def _tool(op):
    from tooluniverse.ega_tool import EGATool

    return EGATool({"name": "EGA_" + op, "type": "EGATool", "fields": {"operation": op}})


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestEGAFieldCoverage(unittest.TestCase):
    def test_study_carries_abstract_distinct_from_description(self):
        with patch("tooluniverse.ega_tool.requests.get", return_value=_resp(_STUDY)):
            data = _tool("get_study").run({"accession": "EGAS00001000002"})["data"]
        self.assertEqual(data["abstract"], _STUDY["abstract"])
        self.assertNotEqual(data["abstract"], data["description"])
        self.assertEqual(data["external_links"], _STUDY["external_links"])

    def test_dataset_carries_beacon_and_deprecation_flags(self):
        with patch("tooluniverse.ega_tool.requests.get", return_value=_resp(_DATASET)):
            data = _tool("get_dataset").run({"accession": "EGAD00000000001"})["data"]
        self.assertEqual(data["is_in_beacon"], True)
        self.assertEqual(data["is_deprecated"], True)


if __name__ == "__main__":
    unittest.main()
