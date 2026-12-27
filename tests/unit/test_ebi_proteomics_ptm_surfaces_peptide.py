"""Regression test for EBIProteins_get_proteomics_ptm peptide coverage.

The proteomics-PTM endpoint answers each feature as an observed peptide that
carries one or more modifications: the record holds the ``peptide`` sequence
and a ``unique`` flag (whether that peptide maps to this protein alone) beside
the ``ptms`` list. The two sibling handlers in this module --
``EBIProteins_get_proteomics_peptides`` and ``EBIProteins_get_hpp_peptides``,
over the same feature shape -- both return ``peptide`` and ``unique``; only the
PTM handler dropped them. So a PTM site arrived with the modification name and
its span but no way to tell which observed peptide carried it, nor whether that
peptide is shared with another protein.

Measured on P04637: 101 of 101 PTM features carry both fields. On origin/main
the handler's feature dict has neither key, so these assertions fail.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

# One real P04637 proteomics-ptm feature (fields trimmed to those under test).
_PTM_RESPONSE = {
    "accession": "P04637",
    "entryName": "P53_HUMAN",
    "features": [
        {
            "type": "PROTEOMICS_PTM",
            "begin": "1",
            "end": "24",
            "peptide": "MEEPQSDPSVEPPLSQETFSDLWK",
            "unique": False,
            "ptms": [
                {
                    "name": "Phosphorylation",
                    "position": 6,
                    "sources": ["PRIDE"],
                    "dbReferences": [],
                }
            ],
            "evidences": [],
            "xrefs": [],
        }
    ],
}


def _tool():
    from tooluniverse.ebi_proteins_ext_tool import EBIProteinsExtTool

    return EBIProteinsExtTool(
        {
            "name": "EBIProteins_get_proteomics_ptm",
            "type": "EBIProteinsExtTool",
            "fields": {"endpoint": "proteomics_ptm"},
        }
    )


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = payload
    r.raise_for_status.return_value = None
    return r


class TestProteomicsPTMPeptide(unittest.TestCase):
    def test_ptm_feature_carries_peptide_and_unique(self):
        with patch(
            "tooluniverse.ebi_proteins_ext_tool.requests.get",
            return_value=_resp(_PTM_RESPONSE),
        ):
            data = _tool().run({"accession": "P04637"})["data"]
        feature = data["features"][0]
        # The modification list was always present; the peptide it sits on was
        # the dropped field.
        self.assertEqual(feature["peptide"], "MEEPQSDPSVEPPLSQETFSDLWK")
        self.assertIn("unique", feature)
        self.assertEqual(feature["unique"], False)
        self.assertEqual(len(feature["ptms"]), 1)


if __name__ == "__main__":
    unittest.main()
