"""Open Targets queries ask for what the tool's own description promises."""

import json
from pathlib import Path

import pytest
from graphql import parse, visit
from graphql.language import Visitor

pytestmark = pytest.mark.unit

_DATA = Path(__file__).resolve().parents[2] / "src/tooluniverse/data"
_TOOLS = {
    t["name"]: t for t in json.loads((_DATA / "opentarget_tools.json").read_text())
}


def _paths(name):
    """Every selected field as a dotted path, and the arguments each one is given."""
    found = {}

    class Walk(Visitor):
        stack = []

        def enter_field(self, node, *_):
            self.stack = self.stack + [node.name.value]
            found[".".join(self.stack)] = {a.name.value for a in node.arguments or ()}

        def leave_field(self, *_):
            self.stack = self.stack[:-1]

    visit(parse(_TOOLS[name]["query_schema"]), Walk())
    return found


@pytest.mark.parametrize(
    "name",
    [
        "OpenTargets_get_drug_indications_by_chemblId",
        "OpenTargets_get_associated_diseases_by_drug_chemblId",
    ],
)
def test_indications_carry_the_clinical_stage(name):
    # Metformin has 247 rows and 2 approvals; without the stage they look alike.
    assert "drug.indications.rows.maxClinicalStage" in _paths(name)


def test_phenotypes_are_paged_counted_and_qualified():
    name = "OpenTargets_get_associated_phenotypes_by_disease_efoId"
    paths = _paths(name)
    assert paths["disease.phenotypes"] == {"page"}
    assert "disease.phenotypes.count" in paths
    assert "disease.phenotypes.rows.evidence.qualifierNot" in paths
    assert {"size", "index"} <= set(_TOOLS[name]["parameter"]["properties"])


def test_drugs_by_target_include_the_mechanism():
    paths = _paths("OpenTargets_get_associated_drugs_by_target_ensemblID")
    prefix = "target.drugAndClinicalCandidates.rows.drug.mechanismsOfAction.rows"
    assert f"{prefix}.mechanismOfAction" in paths


def test_mouse_models_name_the_phenotype():
    paths = _paths("OpenTargets_get_biological_mouse_models_by_ensemblID")
    assert "target.mousePhenotypes.modelPhenotypeLabel" in paths


@pytest.mark.parametrize(
    "name, field",
    [
        (
            "OpenTargets_get_publications_by_disease_efoId",
            "disease.literatureOcurrences",
        ),
        (
            "OpenTargets_get_publications_by_target_ensemblID",
            "target.literatureOcurrences",
        ),
        ("OpenTargets_get_publications_by_drug_chemblId", "drug.literatureOcurrences"),
        ("OpenTargets_get_evidence_by_datasource", "disease.evidences"),
    ],
)
def test_cursor_paged_lists_can_be_continued(name, field):
    paths = _paths(name)
    assert "cursor" in paths[field]
    assert f"{field}.cursor" in paths
    assert "cursor" in _TOOLS[name]["parameter"]["properties"]


def test_every_declared_variable_is_a_parameter():
    for name, tool in _TOOLS.items():
        document = parse(tool["query_schema"])
        variables = {
            v.variable.name.value for v in document.definitions[0].variable_definitions
        }
        assert variables <= set(tool["parameter"]["properties"]), name
