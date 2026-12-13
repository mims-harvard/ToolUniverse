"""Regression tests for DDBJ_get_entry field coverage (mocked HTTP).

``DDBJ_get_entry`` is a detail tool -- named for retrieving a DDBJ record --
yet it surfaced four of the library/platform fields of a DRA experiment while
dropping two from the same group, ``libraryLayout`` (SINGLE vs PAIRED) and
``librarySelection`` (cDNA/PCR/RANDOM), which are defining properties of a
sequencing library. It surfaced ``organism`` for a BioSample while dropping the
sample's own ``strain``, ``isolate``, ``host``, collection date and geographic
origin -- the descriptors a BioSample exists to carry. And it dropped
``publication`` on every record type, so a caller could not cite the study.

The fix widens the selection and declares the new fields. On origin/main these
keys are absent from the returned ``data`` dict, so every assertion here fails.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

_EXPERIMENT = {
    "identifier": "DRX000349",
    "type": "sra-experiment",
    "title": "exp",
    "libraryStrategy": ["OTHER"],
    "librarySource": ["OTHER"],
    "librarySelection": ["cDNA"],
    "libraryLayout": "SINGLE",
    "libraryName": "illumina single library",
    "libraryConstructionProtocol": "none provided",
    "instrumentModel": ["Illumina Genome Analyzer II"],
    "platform": ["ILLUMINA"],
    "dbXrefs": [],
}

_BIOSAMPLE = {
    "identifier": "SAMD00000001",
    "type": "biosample",
    "title": "sample",
    "organism": {"identifier": "1126627", "name": "Bradyrhizobium sp. DOA9"},
    "strain": "DOA9",
    "isolate": None,
    "host": "Aeschynomene americana",
    "model": ["MIGS.ba"],
    "collectionDate": "N/A",
    "geoLocName": "Thailand",
    "dbXrefs": [],
}

_BIOPROJECT = {
    "identifier": "PRJDB1968",
    "type": "bioproject",
    "title": "project",
    "publication": [
        {
            "id": "10.1038/ncomms5322",
            "title": None,
            "date": None,
            "reference": None,
            "url": "https://doi.org/10.1038/ncomms5322",
        }
    ],
    "dbXrefs": [],
}


def _tool():
    from tooluniverse.ddbj_tool import DDBJTool

    return DDBJTool(
        {"name": "DDBJ_get_entry", "type": "DDBJTool", "fields": {"operation": "get_entry"}}
    )


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestDDBJGetEntryFields(unittest.TestCase):
    def test_experiment_carries_library_layout_and_selection(self):
        with patch(
            "tooluniverse.ddbj_tool.requests.get", return_value=_resp(_EXPERIMENT)
        ):
            data = _tool().run({"accession": "DRX000349"})["data"]
        self.assertEqual(data["library_layout"], "SINGLE")
        self.assertEqual(data["library_selection"], ["cDNA"])
        self.assertEqual(data["library_name"], "illumina single library")
        self.assertEqual(
            data["library_construction_protocol"], "none provided"
        )

    def test_biosample_carries_its_defining_descriptors(self):
        with patch(
            "tooluniverse.ddbj_tool.requests.get", return_value=_resp(_BIOSAMPLE)
        ):
            data = _tool().run({"accession": "SAMD00000001"})["data"]
        self.assertEqual(data["strain"], "DOA9")
        self.assertEqual(data["host"], "Aeschynomene americana")
        self.assertEqual(data["geo_location"], "Thailand")
        self.assertEqual(data["collection_date"], "N/A")
        self.assertEqual(data["sample_model"], ["MIGS.ba"])
        self.assertIn("isolate", data)

    def test_publication_provenance_is_surfaced(self):
        with patch(
            "tooluniverse.ddbj_tool.requests.get", return_value=_resp(_BIOPROJECT)
        ):
            data = _tool().run({"accession": "PRJDB1968"})["data"]
        self.assertEqual(len(data["publication"]), 1)
        self.assertEqual(data["publication"][0]["id"], "10.1038/ncomms5322")
        self.assertEqual(
            data["publication"][0]["url"], "https://doi.org/10.1038/ncomms5322"
        )


if __name__ == "__main__":
    unittest.main()
