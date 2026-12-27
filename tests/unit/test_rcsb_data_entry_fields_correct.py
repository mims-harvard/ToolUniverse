"""Guard against RCSB Data API wrapper silent failures (field axis).

Each assertion below names a field whose value was previously wrong or
missing, with the reason it is the substance of what the tool promises:

* ``deposited_model_count`` was populated from
  ``rcsb_entry_info.deposited_modeled_polymer_monomer_count`` -- the count of
  modeled residues, a different quantity -- so "how many models does this
  structure have" returned the monomer count (4HHB reported 574; it has 1
  model, 574 modeled monomers). This is a wrong value, not a gap.
* ``number_of_molecules`` (copies of the ligand bound in the structure) was
  dropped from the non-polymer entity, which is named for "what ligands are
  bound".
* The non-polymer annotation list was capped at 10 silently; the full count
  and a truncation flag are now disclosed so "any DrugBank or other database
  annotations" cannot quietly become "the first 10".
"""

from unittest.mock import Mock

import pytest

from tooluniverse.rcsb_data_tool import RCSBDataTool

pytestmark = pytest.mark.unit


def _mock_get(monkeypatch, payload):
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    monkeypatch.setattr(
        "tooluniverse.rcsb_data_tool.requests.get", Mock(return_value=response)
    )


def test_entry_model_count_is_the_model_count_not_the_monomer_count(monkeypatch):
    """deposited_model_count must be the model count, not the monomer count."""
    # 4HHB shape: 1 deposited model, 574 modeled polymer monomers.
    _mock_get(
        monkeypatch,
        {
            "rcsb_id": "4HHB",
            "struct": {"title": "HEMOGLOBIN"},
            "exptl": [{"method": "X-RAY DIFFRACTION"}],
            "rcsb_accession_info": {},
            "cell": {},
            "symmetry": {},
            "rcsb_entry_info": {
                "deposited_model_count": 1,
                "deposited_modeled_polymer_monomer_count": 574,
            },
        },
    )
    data = RCSBDataTool({"fields": {"endpoint": "entry"}}).run({"pdb_id": "4HHB"})[
        "data"
    ]
    # Would be 574 before the fix, because the key read the monomer count.
    assert data["deposited_model_count"] == 1
    assert data["deposited_modeled_polymer_monomer_count"] == 574


def test_nonpolymer_entity_surfaces_copies_and_discloses_the_annotation_cap(
    monkeypatch,
):
    """number_of_molecules is surfaced and the annotation cap is disclosed."""
    _mock_get(
        monkeypatch,
        {
            "rcsb_id": "4HHB_3",
            "pdbx_entity_nonpoly": {
                "name": "PROTOPORPHYRIN IX CONTAINING FE",
                "comp_id": "HEM",
            },
            "rcsb_nonpolymer_entity": {
                "formula_weight": 0.616,
                "pdbx_number_of_molecules": 4,
            },
            "rcsb_nonpolymer_entity_container_identifiers": {
                "auth_asym_ids": ["A", "B", "C", "D"],
            },
            # More than the cap of 10 so the truncation flag must fire.
            "rcsb_nonpolymer_entity_annotation": [
                {"type": "DrugBank", "annotation_id": str(i)} for i in range(12)
            ],
        },
    )
    data = RCSBDataTool({"fields": {"endpoint": "nonpolymer_entity"}}).run(
        {"pdb_id": "4HHB", "entity_id": "3"}
    )["data"]
    # Four heme groups, one per globin chain -- previously dropped.
    assert data["number_of_molecules"] == 4
    assert data["annotation_count"] == 12
    assert data["annotations_truncated"] is True
    assert len(data["annotations"]) == 10
