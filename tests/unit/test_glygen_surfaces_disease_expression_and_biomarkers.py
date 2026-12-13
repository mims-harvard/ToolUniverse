"""GlyGen glycoprotein detail dropped its disease-expression and biomarker data.

`_protein_detail` carried `expression_tissue` (where the protein is expressed)
but silently dropped its exact parallel, `expression_disease` -- GlyGen's
BioXpress differential-expression records, the direction of the change and
whether it is significant per Disease Ontology term. P14210 (HGF) answers 12 of
them. It also dropped `biomarkers` entirely -- not even as a count -- GlyGen's
BiomarkerKB glyco-biomarkers (role + condition), the glycoprotein-to-disease
link no UniProt tool in the catalogue carries.

Measured live on 2026-12-12 before the fix: /protein/detail/P14210/ answered
`expression_disease` (12 rows) and `biomarkers` (1 row), and neither reached
the caller. A tissue-expression answer with the disease half missing read as
the whole of what GlyGen says about where the protein turns up.

Guarded as a measured list with the reason beside each entry, the shape
devtu-silent-failures prescribes: a mocked /protein/detail response carrying
both sections, asserting the wrapper surfaces them (with counts and a
truncation flag) and keeps expression_tissue.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.glygen_tool import GlyGenTool

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).parents[2]


def _config(name):
    path = _ROOT / "src/tooluniverse/data/glygen_tools.json"
    return next(item for item in json.loads(path.read_text()) if item["name"] == name)


# One record's worth of the two sections the upstream answers and the wrapper
# dropped, each with the reason it is the substance of the answer.
_RAW = {
    "uniprot_canonical_ac": "P14210-1",
    "mass": {"chemical_mass": 83133},
    "protein_names": [{"name": "Hepatocyte growth factor"}],
    "gene_names": [{"name": "HGF"}],
    "species": [{"name": "Homo sapiens"}],
    "sequence": {"sequence": "M" * 728},
    "glycosylation": [],
    # Carried before the fix -- must stay carried.
    "expression_tissue": [
        {"tissue": {"name": "liver"}, "present": "yes", "score": 5, "evidence": []},
    ],
    # Dropped before the fix: the disease half of GlyGen's expression data.
    "expression_disease": [
        {
            "name": "Prostate cancer [DO disease name]",
            "url": "https://disease-ontology.org/term/DOID:10283",
            "trend": "down",
            "significant": "No",
            "disease": [{"disease_id": "DOID:10283"}],
            "evidence": [{"database": "BioXpress", "id": "P14210"}],
        },
        {
            "name": "Breast cancer [DO disease name]",
            "url": "https://disease-ontology.org/term/DOID:1612",
            "trend": "up",
            "significant": "Yes",
            "disease": [{"disease_id": "DOID:1612"}],
            "evidence": [{"database": "BioXpress", "id": "P14210"}],
        },
    ],
    # Dropped before the fix entirely -- not even a count.
    "biomarkers": [
        {
            "biomarker_id": "AN6385-1",
            "biomarker_canonical_id": "AN6385",
            "biomarker": ["increased HGF level"],
            "assessed_biomarker_entity": ["Hepatocyte growth factor"],
            "best_biomarker_role": ["prognostic"],
            "condition": {"id": "DOID:9351"},
            "evidence": [{"database": "BiomarkerKB", "id": "AN6385-1"}],
        },
    ],
}


def _run():
    tool = GlyGenTool(_config("GlyGen_get_glycoprotein"))
    response = Mock(status_code=200)
    response.json.return_value = _RAW
    response.raise_for_status.return_value = None
    with patch("tooluniverse.glygen_tool.requests.post", return_value=response):
        return tool.run({"uniprot_ac": "P14210"})["data"]


def test_disease_expression_runs_parallel_to_tissue_expression():
    """expression_disease is surfaced beside the still-carried expression_tissue."""
    data = _run()
    # The field that was already carried stays carried.
    assert len(data["expression_tissue"]) == 1
    # The parallel field that was dropped now reaches the caller, whole, with
    # the direction and significance that are the point of a disease-expression
    # record.
    disease = data["expression_disease"]
    assert data["expression_disease_count"] == 2
    assert data["expression_disease_truncated"] is False
    assert [d["trend"] for d in disease] == ["down", "up"]
    assert [d["significant"] for d in disease] == ["No", "Yes"]
    assert disease[0]["disease"][0]["disease_id"] == "DOID:10283"
    assert disease[0]["evidence"][0]["database"] == "BioXpress"


def test_biomarkers_are_surfaced_with_role_and_condition():
    """biomarkers reach the caller with role, condition and evidence."""
    data = _run()
    biomarkers = data["biomarkers"]
    assert data["biomarker_count"] == 1
    assert data["biomarkers_truncated"] is False
    bm = biomarkers[0]
    assert bm["biomarker_id"] == "AN6385-1"
    assert bm["best_biomarker_role"] == ["prognostic"]
    assert bm["condition"]["id"] == "DOID:9351"
    assert bm["evidence"][0]["database"] == "BiomarkerKB"


def test_both_sections_are_declared_in_the_return_schema():
    """The schema and description disclose both newly surfaced sections."""
    schema = json.dumps(_config("GlyGen_get_glycoprotein").get("return_schema"))
    for field in (
        '"expression_disease"',
        '"expression_disease_count"',
        '"biomarkers"',
        '"biomarker_count"',
    ):
        assert field in schema, f"{field} is returned and undeclared"
    description = _config("GlyGen_get_glycoprotein")["description"]
    assert "BioXpress" in description and "BiomarkerKB" in description, (
        "the disclosure is only useful if the description says the data is there"
    )
