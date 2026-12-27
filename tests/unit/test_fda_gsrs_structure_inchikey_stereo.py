"""Regression test for FDA GSRS get_structure key mapping (mocked HTTP).

The GSRS /structure endpoint exposes the InChIKey under ``_inchiKey`` (leaving
plain ``inchiKey`` null) and spells stereochemistry lowercase
(``stereochemistry``). get_structure read ``inchiKey`` and ``stereoChemistry``,
so both came back empty on every chemical substance under ``status: success``
-- even though the InChIKey is the core identifier the operation is named for.
This test locks in that both are read from the keys the API actually sends.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

# Shaped like the live /structure response for aspirin: real values under
# _inchiKey and lowercase stereochemistry; the camelCase keys are null/absent.
_STRUCTURE = {
    "id": "4b9639ec-1bb2-4f87-8830-f4f41a862891",
    "smiles": "CC(=O)Oc1ccccc1C(=O)O",
    "formula": "C9H8O4",
    "molfile": "\n  molfile\n",
    "_inchiKey": "BSYNRYMUTXBXSQ-UHFFFAOYSA-N",
    "inchiKey": None,
    "mwt": 180.1578,
    "charge": 0,
    "stereochemistry": "ACHIRAL",
    "opticalActivity": "NONE",
    "atropisomerism": "No",
}


def _resp(json_body):
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    r.json.return_value = json_body
    return r


class TestGetStructureKeyMapping(unittest.TestCase):
    def test_inchikey_and_stereochemistry_surfaced(self):
        from tooluniverse.fda_gsrs_tool import FDAGSRSTool

        tool = FDAGSRSTool(
            {
                "name": "t",
                "type": "FDAGSRSTool",
                "fields": {"operation": "get_structure"},
            }
        )
        with patch(
            "tooluniverse.fda_gsrs_tool.requests.get",
            return_value=_resp(_STRUCTURE),
        ):
            result = tool._get_structure({"unii": "R16CO5Y76E"})
        data = result["data"]
        self.assertEqual(data["inchiKey"], "BSYNRYMUTXBXSQ-UHFFFAOYSA-N")
        self.assertEqual(data["stereoChemistry"], "ACHIRAL")
        # Correctly-keyed fields are unaffected.
        self.assertEqual(data["opticalActivity"], "NONE")
        self.assertEqual(data["formula"], "C9H8O4")


if __name__ == "__main__":
    unittest.main()
