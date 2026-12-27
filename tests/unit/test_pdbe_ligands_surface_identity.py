"""Guard: PDBe ligand/residue listings surface the identity keys the API answered.

Measured live on 2026-12-12 against the PDBe entry REST API, before the fix:

* ligand_monomers rows carry ``struct_asym_id`` (the mmCIF label asym id, the
  join key to residue_listing and other PDBe endpoints), ``residue_number``
  (the PDBe number, distinct from author_residue_number), the author
  ``author_insertion_code``, the bound-molecule ``bm_id`` and
  ``alternate_conformers``. The wrapper kept only the author chain and number,
  so a ligand instance could not be uniquely located or cross-referenced.
* each ligand annotation carries ``interacting_entity.ec_number`` and its label
  ``struct_asym_id``; only the auth chain and UniProt reached the caller.
* residue_listing rows carry ``author_insertion_code``. Without it the two
  residues 1igy/B reports at author number 82 (insertion codes A and B)
  collapse to one indistinguishable "82".

Asserted against mocked responses so the projection is tested without the
network; fails against the pre-fix wrapper.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pdbe_ligands_tool import PDBeLigandsTool

pytestmark = pytest.mark.unit


def _response(payload):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status = MagicMock()
    response.json.return_value = payload
    return response


def test_ligand_monomers_surface_full_identity_and_interaction_ec():
    payload = {
        "1m17": [
            {
                "chain_id": "A",
                "struct_asym_id": "B",
                "entity_id": 2,
                "residue_number": 1,
                "author_residue_number": 999,
                "author_insertion_code": "",
                "alternate_conformers": 0,
                "bm_id": "bm1",
                "branch_name": "",
                "chem_comp_id": "AQ4",
                "chem_comp_name": "erlotinib-like",
                "weight": 393.436,
                "carbohydrate_polymer": False,
                "annotations": [
                    {
                        "type": "drug-like",
                        "interacting_entity": {
                            "entity_id": 1,
                            "struct_asym_id": "A",
                            "auth_asym_id": "A",
                            "best_unp_accession": "P00533",
                            "ec_number": "2.7.10.1",
                        },
                    }
                ],
            }
        ]
    }
    tool = PDBeLigandsTool({"fields": {"endpoint": "ligand_monomers"}})
    with patch(
        "tooluniverse.pdbe_ligands_tool.requests.get",
        return_value=_response(payload),
    ):
        lig = tool.run({"pdb_id": "1m17"})["data"]["ligands"][0]

    assert lig["struct_asym_id"] == "B"
    assert lig["residue_number"] == 1
    assert lig["author_insertion_code"] == ""
    assert lig["bm_id"] == "bm1"
    assert lig["alternate_conformers"] == 0
    ann = lig["annotations"][0]
    assert ann["interacting_ec_number"] == "2.7.10.1"
    assert ann["interacting_struct_asym_id"] == "A"


def test_residue_listing_surfaces_author_insertion_code():
    payload = {
        "1igy": {
            "molecules": [
                {
                    "entity_id": 1,
                    "chains": [
                        {
                            "chain_id": "B",
                            "struct_asym_id": "B",
                            "residues": [
                                {
                                    "residue_number": 83,
                                    "residue_name": "SER",
                                    "author_residue_number": 82,
                                    "author_insertion_code": "A",
                                    "observed_ratio": 1.0,
                                },
                                {
                                    "residue_number": 84,
                                    "residue_name": "SER",
                                    "author_residue_number": 82,
                                    "author_insertion_code": "B",
                                    "observed_ratio": 1.0,
                                },
                            ],
                        }
                    ],
                }
            ]
        }
    }
    tool = PDBeLigandsTool({"fields": {"endpoint": "residue_listing"}})
    with patch(
        "tooluniverse.pdbe_ligands_tool.requests.get",
        return_value=_response(payload),
    ):
        residues = tool.run({"pdb_id": "1igy", "chain_id": "B"})["data"]["molecules"][
            0
        ]["chains"][0]["residues"]

    # Two residues at author number 82 are distinguishable only by insertion code.
    assert [r["author_residue_number"] for r in residues] == [82, 82]
    assert [r["author_insertion_code"] for r in residues] == ["A", "B"]
