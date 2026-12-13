"""CryoET_get_dataset is a DETAIL tool and must carry the sample's own
characterization, not only its organism/tissue/cell triple.

The tool's description promises "full metadata ... complete dataset
information including organism taxonomy, tissue/cell identifiers". Measured
live 2026-12-13, the GraphQL ``Dataset`` type has 35 scalar fields and the
``_get_dataset`` query asked for 24 of them, dropping the fields that say what
the sample actually is:

- ``diseaseName`` / ``diseaseOntologyId`` -- dataset 10174 is
  "HIV infectious disease" (MONDO:0005109); 'normal' (PATO:0000461) otherwise.
- ``developmentStageName`` / ``developmentStageOntologyId`` -- 10174 is
  "newborn stage (0-28 days)" (HsapDv:0000262), 10004 the C. elegans L1 larval
  stage (WBls:0000818).
- ``cellStrainId`` -- 10174 CVCL_2959 (Cellosaurus), 10000 NCBITaxon:284812,
  10004 WBStrain00050783. The join key for the strain the tool already names,
  dropped while ``tissueId`` and ``cellTypeId`` were kept.
- ``assayLabel`` / ``assayOntologyId`` -- the imaging assay (EFO:0002909).
- ``cellComponentName`` / ``cellComponentId`` and ``keyPhotoThumbnailUrl``.

All ten are populated on real datasets (measured on 10053, 10174, 10000,
10004), so a detail record naming the organism and tissue but not the disease
or developmental stage was a silent field-axis drop.

This is a source + schema guard (the query is built in Python, so no
``fields.query`` for the GraphQL coverage detector to read). It needs no
network. The query selected none of these names on the parent commit.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "src" / "tooluniverse" / "data" / "cryoet_tools.json"
SOURCE = (ROOT / "src" / "tooluniverse" / "cryoet_tool.py").read_text()

# Each field, with the reason it is the substance of what this DETAIL tool's
# own description promises -- not a lean list row.
REQUIRED_FIELDS = {
    "diseaseName": "the disease the sample is characterised against",
    "diseaseOntologyId": "the MONDO/PATO id for the disease",
    "developmentStageName": "the organism's developmental stage",
    "developmentStageOntologyId": "the ontology id for the stage",
    "cellStrainId": "the strain cross-reference id (join key for cellStrainName)",
    "assayLabel": "the imaging assay",
    "assayOntologyId": "the EFO id for the assay",
    "cellComponentName": "the subcellular component targeted",
    "cellComponentId": "the ontology id for the component",
    "keyPhotoThumbnailUrl": "the dataset's thumbnail image url",
}


def _get_dataset_query_block():
    block = SOURCE.split("def _get_dataset", 1)[1]
    return block.split("def _list_runs", 1)[0]


def test_get_dataset_query_selects_the_sample_characterization_fields():
    """The detail query must request every dropped characterization field."""
    block = _get_dataset_query_block()
    for field, why in REQUIRED_FIELDS.items():
        assert field in block, f"{field} ({why}) is not selected by _get_dataset"


def test_get_dataset_schema_declares_the_new_fields():
    """The return_schema must declare each newly surfaced field."""
    config = None
    for tool in json.loads(CONFIG.read_text()):
        if tool.get("name") == "CryoET_get_dataset":
            config = tool
            break
    assert config is not None, "CryoET_get_dataset is not in the config"
    props = config["return_schema"]["oneOf"][0]["properties"]["dataset"]["properties"]
    for field, why in REQUIRED_FIELDS.items():
        assert field in props, f"return_schema omits {field} ({why})"


def test_get_dataset_description_discloses_disease_and_stage():
    """The description must tell the agent disease and stage are returned."""
    config = None
    for tool in json.loads(CONFIG.read_text()):
        if tool.get("name") == "CryoET_get_dataset":
            config = tool
            break
    desc = config["description"].lower()
    assert "disease" in desc
    assert "developmental stage" in desc
