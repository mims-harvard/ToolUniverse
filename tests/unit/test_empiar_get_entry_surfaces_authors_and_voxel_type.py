"""Regression tests for EMPIAR_get_entry field coverage (mocked HTTP).

``EMPIAR_get_entry`` is a detail tool -- named for detailed retrieval of one
raw electron-microscopy entry. Several fields the EMPIAR REST API answers on
every entry were never read:

- the dataset's ``authors`` (dropped entirely) and ``corresponding_author``;
- each citation's ``authors`` and full bibliographic locus (``volume``,
  ``issue``, ``first_page``, ``last_page``) -- the handler returned title,
  journal, year, DOI and PubMed id but no authors and no locus;
- each imageset's ``voxel_type`` (the data type of the voxels, e.g.
  "32 BIT FLOAT"), its ``directory`` and any ``segmentations`` -- the
  descriptors a reader needs to interpret and locate the raw image stack this
  archive exists to serve;
- the sibling cross-reference lists ``idr_references``, ``empiar_references``,
  ``biostudies_references`` and ``grant_references`` -- the handler kept the
  EMDB (``cross_references``) and PDB links but dropped these same-class lists;
- ``version_history``.

On origin/main these keys are absent from the returned ``data`` dict, so the
assertions here fail.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

# Real EMPIAR-10002 shape (trimmed to the fields under test).
_ENTRY = {
    "EMPIAR-10002": {
        "title": "Beta-galactosidase cryo-EM dataset",
        "status": "REL",
        "deposition_date": "2015-01-01",
        "release_date": "2015-10-27",
        "update_date": "2015-10-27",
        "dataset_size": "1.0 TB",
        "experiment_type": "EMPIAR",
        "scale": "molecule",
        "entry_doi": "10.6019/EMPIAR-10002",
        "authors": [
            {"author": {"name": "Bai XC", "author_orcid": None}},
            {"author": {"name": "Scheres SH", "author_orcid": "0000-0002-0462-6540"}},
        ],
        "corresponding_author": {
            "author": {
                "first_name": "Sjors",
                "last_name": "Scheres",
                "author_orcid": "0000-0002-0462-6540",
                "organization": "MRC LMB",
                "country": "United Kingdom",
                "street": "Francis Crick Avenue",
            }
        },
        "cross_references": ["EMD-2984"],
        "related_pdb_entries": ["5A1A"],
        "idr_references": [{"name": "idr0001"}],
        "empiar_references": [],
        "biostudies_references": [{"name": "S-BIAD610"}],
        "grant_references": [],
        "version_history": [
            {"version_number": 1, "date": "2015-10-27", "status_code": "REL"}
        ],
        "imagesets": [
            {
                "name": "micrographs",
                "category": "micrographs - single frame",
                "data_format": "MRC",
                "voxel_type": "32 BIT FLOAT",
                "num_images_or_tilt_series": 1539,
                "directory": "data",
                "segmentations": [],
            }
        ],
        "citation": [
            {
                "title": "Ribosome structures",
                "authors": [
                    {"name": "Bai XC", "author_orcid": None},
                    {"name": "Scheres SH", "author_orcid": "0000-0002-0462-6540"},
                ],
                "journal": "eLife",
                "year": "2013",
                "volume": "2",
                "issue": "",
                "first_page": "e00461",
                "last_page": "e00461",
                "doi": "10.7554/eLife.00461",
                "pubmedid": "23427024",
            }
        ],
        "principal_investigator": [
            {
                "first_name": "Sjors",
                "last_name": "Scheres",
                "author_orcid": "0000-0002-0462-6540",
                "country": "United Kingdom",
                "organization": "MRC LMB",
            }
        ],
    }
}


def _tool():
    from tooluniverse.empiar_tool import EMPIARTool

    return EMPIARTool({"name": "EMPIAR_get_entry", "type": "EMPIARTool"})


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestEMPIARGetEntryFields(unittest.TestCase):
    def _data(self):
        tool = _tool()
        with patch.object(tool.session, "get", return_value=_resp(_ENTRY)):
            return tool.run({"empiar_id": "EMPIAR-10002"})["data"]

    def test_dataset_authors_and_corresponding_author(self):
        data = self._data()
        self.assertEqual([a["name"] for a in data["authors"]], ["Bai XC", "Scheres SH"])
        self.assertEqual(
            data["corresponding_author"]["author_orcid"], "0000-0002-0462-6540"
        )

    def test_citation_authors_and_locus(self):
        cit = self._data()["citation"][0]
        self.assertEqual(len(cit["authors"]), 2)
        self.assertEqual(cit["volume"], "2")
        self.assertEqual(cit["first_page"], "e00461")

    def test_imageset_voxel_type_and_location(self):
        img = self._data()["imagesets"][0]
        self.assertEqual(img["voxel_type"], "32 BIT FLOAT")
        self.assertEqual(img["directory"], "data")
        self.assertIn("segmentations", img)

    def test_sibling_cross_reference_lists(self):
        data = self._data()
        self.assertEqual(data["biostudies_references"], [{"name": "S-BIAD610"}])
        self.assertEqual(data["idr_references"], [{"name": "idr0001"}])
        self.assertIn("empiar_references", data)
        self.assertIn("version_history", data)


if __name__ == "__main__":
    unittest.main()
