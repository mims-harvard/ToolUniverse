"""`chemblId: null` for aspirin said GtoPdb has no ChEMBL id for it.

GtoPdb itself answers registered users only, so these tools read GtoPdb's copy
in PubChem, which does not carry the ligand's labelled flag, species, ChEMBL id,
UniProt id or INN. The builder knows -- its comment reads "Not in PubChem's
copy" -- and set them to None, but the reply said nothing, so they read as
facts about the ligand. GtoPdb's own record for aspirin is CHEMBL25.

Measured 2026-12-28: labelled, species, chemblId, uniprotId and inn were null
in all 25 ligands returned for aspirin, morphine, insulin, dopamine and
imatinib, and GtoPdb_search_ligands carried no note at all.
``GtoPdb_search_targets`` already carries one for the equivalent target fields.
"""

import pytest

from tooluniverse.gtopdb_tool import GtoPdbRESTTool

pytestmark = pytest.mark.unit


def _tool(operation):
    return GtoPdbRESTTool(
        {
            "name": f"GtoPdb_{operation}",
            "type": "GtoPdbRESTTool",
            "fields": {"operation": operation},
        }
    )


LIGAND = {
    "ligandId": 4139,
    "name": "aspirin",
    "rawName": "aspirin",
    "synonyms": "ACETYLSALICYLIC ACID|Acetophen",
    "type": "Synthetic organic",
    "approved": True,
    "whoEssential": True,
    "comment": None,
    "clinicalUse": None,
    "pubchemCid": "2244",
    "pubchemSid": "178100961",
    "smiles": None,
    "inchi": None,
    "inchiKey": None,
    "iupacName": None,
    "withdrawn": None,
    "labelled": None,
    "species": None,
    "chemblId": None,
    "uniprotId": None,
    "inn": None,
}


def test_search_ligands_says_which_nulls_are_absences_of_the_copy(monkeypatch):
    tool = _tool("search_ligands")
    monkeypatch.setattr(
        tool, "_ligand_ids", lambda term, start, rows: (1, ["178100961"])
    )
    monkeypatch.setattr(tool, "_ligand_records", lambda ids: [dict(LIGAND)])
    monkeypatch.setattr(tool, "_add_structures", lambda page: {})

    result = tool.run({"operation": "search_ligands", "name": "aspirin"})

    assert result["status"] == "success", result
    note = result["data"].get("note", "")
    for field in ("chemblId", "uniprotId", "inn", "species", "labelled"):
        assert field in note, f"{field} is always null and the reply does not say so"
    assert "not in this copy" in note
    # It says what to do instead, rather than only that the value is missing.
    assert "UniChem" in note or "ChEMBL_search_molecules" in note


def test_ligand_properties_carries_the_same_disclosure(monkeypatch):
    tool = _tool("ligand_properties")
    monkeypatch.setattr(
        tool, "_ligand_ids", lambda term, start, rows: (1, ["178100961"])
    )
    monkeypatch.setattr(tool, "_ligand_records", lambda ids: [dict(LIGAND)])
    monkeypatch.setattr(
        tool,
        "_add_structures",
        lambda page: {
            "2244": {
                "MolecularWeight": "180.16",
                "XLogP": 1.2,
                "HBondDonorCount": 1,
                "HBondAcceptorCount": 4,
                "RotatableBondCount": 3,
                "TPSA": 63.6,
            }
        },
    )

    result = tool.run({"operation": "ligand_properties", "ligand_id": "4139"})

    assert result["status"] == "success", result
    assert result["data"]["ligand"]["chemblId"] is None
    note = result["data"].get("note", "")
    assert "chemblId" in note and "not in this copy" in note


def test_a_ligand_with_no_pubchem_structure_also_says_so(monkeypatch):
    tool = _tool("ligand_properties")
    monkeypatch.setattr(
        tool, "_ligand_ids", lambda term, start, rows: (1, ["178100961"])
    )
    monkeypatch.setattr(tool, "_ligand_records", lambda ids: [dict(LIGAND)])
    monkeypatch.setattr(tool, "_add_structures", lambda page: {})

    result = tool.run({"operation": "ligand_properties", "ligand_id": "4139"})

    assert result["data"]["properties"] is None
    note = result["data"].get("note", "")
    assert "no compound structure" in note
    assert "chemblId" in note and "not in this copy" in note
