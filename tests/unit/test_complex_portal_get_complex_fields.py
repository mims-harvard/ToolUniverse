"""ComplexPortal_get_complex returned null name, species, taxonomy and description.

The Complex Portal record uses ``complexAc``/``name``/``species`` ("Mus musculus;
10090") and lists the description under ``functions`` and the type under
``complexAssemblies``; the tool read ``complexAC``/``complexName``/``organismName``/
``organismTaxId``/``description``/``complexType``. GO cross-references are labelled
"gene ontology" but were only recognised as "go", so ``go_annotations`` was always
empty. The record below is trimmed from the live response for CPX-100.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.complex_portal_tool import ComplexPortalTool

pytestmark = pytest.mark.unit

RECORD = {
    "ac": "CPX-100",
    "complexAc": "CPX-100",
    "name": "Cathepsin-B - cystatin-A complex",
    "systematicName": "Ctsb:Csta",
    "synonyms": ["Ctsb-Csta complex"],
    "species": "Mus musculus; 10090",
    "functions": ["Complex of cathepsin-B with its inhibitor cystatin-A."],
    "complexAssemblies": ["Heterodimer"],
    "predictedComplex": False,
    "properties": ["Displacement of the occluding loop ..."],
    "evidenceType": {"identifier": "ECO:0005544"},
    "participants": [
        {
            "identifier": "P35173",
            "name": "Csta",
            "description": "Cystatin-A",
            "stochiometry": "1",
            "interactorType": "protein",
        }
    ],
    "crossReferences": [
        {
            "database": "gene ontology",
            "identifier": "GO:0005764",
            "description": "lysosome",
        },
        {"database": "intact", "identifier": "EBI-1", "description": "IntAct"},
        {"database": "efo", "identifier": "EFO:0000001", "description": "a disease"},
    ],
}


def _get(record):
    response = MagicMock()
    response.json.return_value = record
    tool = ComplexPortalTool(
        {"name": "ComplexPortal_get_complex", "fields": {"operation": "get_complex"}}
    )
    with patch("tooluniverse.complex_portal_tool.requests.get", return_value=response):
        return tool.run({"operation": "get_complex", "complex_id": "CPX-100"})


def test_current_record_fills_identity_species_and_description():
    data = _get(RECORD)["data"]
    assert data["complex_id"] == "CPX-100"
    assert data["name"] == "Cathepsin-B - cystatin-A complex"
    assert data["systematic_name"] == "Ctsb:Csta"
    assert (data["species"], data["taxonomy_id"]) == ("Mus musculus", "10090")
    assert (
        data["description"] == "Complex of cathepsin-B with its inhibitor cystatin-A."
    )
    assert data["complex_type"] == "Heterodimer"
    assert data["predicted"] is False
    assert data["synonyms"] == ["Ctsb-Csta complex"]


def test_subunits_and_gene_ontology_cross_references_are_kept():
    data = _get(RECORD)["data"]
    assert [s["name"] for s in data["subunits"]] == ["Csta"]
    assert [g["identifier"] for g in data["go_annotations"]] == ["GO:0005764"]
    assert [x["database"] for x in data["cross_references"]] == ["intact"]
    assert [d["identifier"] for d in data["diseases"]] == ["EFO:0000001"]


# Complex Portal returns curated disease associations, bound ligands and
# per-participant sequence features at the top level, separate from the
# structured crossReferences. The handler used to read only the EFO/Orphanet/
# MONDO crossReferences (which carry the ontology id but a null description) and
# the participants' linkedFeatures, so the disease NAMES, the ligand list and
# the non-binding features were dropped from a success. Values trimmed from the
# live records for CPX-2158 (Hemoglobin HbA), CPX-16 and CPX-1.
CURATED_RECORD = {
    "complexAc": "CPX-2158",
    "name": "Hemoglobin HbA complex",
    "species": "Homo sapiens; 9606",
    # Native curated disease statements: the name + ontology id + description.
    # The last entry has no structured cross-reference at all.
    "diseases": [
        "Sickle cell anemia [MONDO:0011382]: a chronic hemolytic disease.",
        "Causes a range of cancers when overexpressed.",
    ],
    "ligands": ["Calcium ions (Ca+2) (CHEBI:29108)"],
    "agonists": [],
    "antagonists": [],
    "comments": ["A curator comment."],
    "participants": [
        {
            "identifier": "P69905",
            "name": "HBA1",
            "interactorType": "protein",
            "linkedFeatures": [
                {"featureAc": "F1", "name": "binding region", "participantId": "P68871"}
            ],
            "otherFeatures": [
                {
                    "featureAc": "EBI-10021638",
                    "name": "ser-465",
                    "featureType": "opser",
                    "featureTypeMI": "MI:0176",
                    "participantId": "P69905",
                }
            ],
        }
    ],
    # The structured disease cross-reference: id present, description null.
    "crossReferences": [
        {
            "database": "efo",
            "identifier": "MONDO:0011382",
            "description": None,
            "qualifier": "additional information",
        }
    ],
}


def test_curated_disease_annotations_carry_the_names_the_xref_list_drops():
    """The disease NAME/description live in the native `diseases` field; the
    structured `diseases` xref list carries only the ontology id with a null
    description, so reading it alone returns unnameable associations."""
    data = _get(CURATED_RECORD)["data"]
    # The substance: named diseases, including one with no structured xref.
    assert data["disease_annotations"] == [
        "Sickle cell anemia [MONDO:0011382]: a chronic hemolytic disease.",
        "Causes a range of cancers when overexpressed.",
    ]
    # The pre-fix behaviour, still available, is description-less ontology ids.
    assert [d["identifier"] for d in data["diseases"]] == ["MONDO:0011382"]
    assert data["diseases"][0]["description"] is None


def test_ligands_and_other_features_are_surfaced():
    """Bound ligands/cofactors and the participants' non-binding sequence
    features (PTM sites) are part of the record and must reach the caller."""
    data = _get(CURATED_RECORD)["data"]
    assert data["ligands"] == ["Calcium ions (Ca+2) (CHEBI:29108)"]
    assert data["agonists"] == [] and data["antagonists"] == []
    assert data["comments"] == ["A curator comment."]
    subunit = data["subunits"][0]
    # linkedFeatures was already read; its sibling otherFeatures was dropped.
    assert [f["name"] for f in subunit["linked_features"]] == ["binding region"]
    assert [f["name"] for f in subunit["other_features"]] == ["ser-465"]
    assert subunit["other_features"][0]["feature_type"] == "opser"


def test_older_record_keys_still_work():
    old = {
        "complexAC": "CPX-9",
        "complexName": "Old complex",
        "organismName": "Homo sapiens",
        "organismTaxId": 9606,
        "description": "Old description",
        "complexType": "Heteromer",
    }
    data = _get(old)["data"]
    assert (data["complex_id"], data["name"], data["species"]) == (
        "CPX-9",
        "Old complex",
        "Homo sapiens",
    )
    assert data["taxonomy_id"] == 9606
    assert (
        data["description"] == "Old description" and data["complex_type"] == "Heteromer"
    )
