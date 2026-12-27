"""Guard: PDBe_get_compound_summary surfaces chemistry the API answered.

Measured live on 2026-12-12 against the PDBe Graph API compound/summary
endpoint, before the fix. The summary record carries, and the wrapper dropped:

* ``synonyms`` -- common/trade names from ChEMBL, DrugBank, wwPDB (CFF: 64,
  ATP: 9). Distinct from the IUPAC-style ``systematic_names`` the tool did
  return; none of the synonyms reached the caller.
* ``phys_chem_properties`` -- the computed descriptor block (crippen_clog_p,
  tpsa, num_rings, num_rotatable_bonds, num_hbd/num_hba, exactmw, ...), dropped
  whole, though the tool's description promises "chemical-evidence analysis".
* ``stereoisomers`` -- related stereoisomer components (ATP -> HEJ).
* ``revision_date`` -- when the chemistry was last revised (HEM: 2026-11-20),
  while ``creation_date`` was kept.
* ``one_letter_code`` and the polymer/carbohydrate fields.

Asserted against a mocked response so the projection is tested without the
network; fails against the pre-fix wrapper.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pdbe_compound_tool import PDBECompoundTool

pytestmark = pytest.mark.unit


def _response(payload):
    response = MagicMock()
    response.raise_for_status = MagicMock()
    response.json.return_value = payload
    return response


def _compound():
    return {
        "ATP": [
            {
                "name": "ADENOSINE-5'-TRIPHOSPHATE",
                "formula": "C10 H16 N5 O13 P3",
                "weight": 507.181,
                "formal_charge": 0,
                "compound_type": "NON-POLYMER",
                "one_letter_code": "X",
                "creation_date": "1999-07-08T00:00:00",
                "revision_date": "2011-06-04T00:00:00",
                "smiles": [
                    {"program": "OpenEye", "version": "1.5.0", "name": "c1nc..."}
                ],
                "systematic_names": [
                    {"program": "ACDLabs", "version": "10.04", "name": "adenosine ..."}
                ],
                "synonyms": [
                    {"origin": "ChEMBL", "value": "Adenosine 5'-triphosphoric acid"},
                    {"origin": "DrugBank", "value": "Striadyne"},
                ],
                "stereoisomers": [
                    {"chem_comp_id": "HEJ", "name": "9-{5-O-...}"},
                ],
                "phys_chem_properties": {
                    "crippen_clog_p": -2.438,
                    "tpsa": 279.13,
                    "num_rotatable_bonds": 15,
                    "num_hbd": 7,
                    "num_hba": 18,
                },
                "cross_links": [{"resource": "BRENDA", "resource_id": "12415"}],
                "first_observed_in": ["1b0u"],
            }
        ]
    }


def test_summary_surfaces_synonyms_descriptors_and_stereoisomers():
    tool = PDBECompoundTool({"fields": {"endpoint": "get_summary"}})
    with patch(
        "tooluniverse.pdbe_compound_tool.requests.get",
        return_value=_response(_compound()),
    ):
        data = tool.run({"comp_id": "ATP"})["data"]

    assert [s["value"] for s in data["synonyms"]] == [
        "Adenosine 5'-triphosphoric acid",
        "Striadyne",
    ]
    assert data["synonym_count"] == 2
    assert data["phys_chem_properties"]["tpsa"] == 279.13
    assert data["phys_chem_properties"]["num_hbd"] == 7
    assert data["stereoisomers"][0]["chem_comp_id"] == "HEJ"
    assert data["revision_date"] == "2011-06-04T00:00:00"
    assert data["one_letter_code"] == "X"
    # The SMILES/name generator version is provenance the wrapper used to drop.
    assert data["smiles"][0]["version"] == "1.5.0"
    assert data["systematic_names"][0]["version"] == "10.04"
