"""Paging and filters of the GtoPdb tools, over PubChem's copy.

This carries over the invariants of four files written against the retired
transports (test_gtopdb_search_pagination, test_gtopdb_interaction_pagination,
test_gtopdb_type_filter_applied, test_gtopdb_depth), whose stand-ins were a REST
service that is now key-gated and bulk CSVs that now redirect to a login page:

* every match is reachable through limit/offset, and the last page says so;
* a type filter removes records, and its vocabulary is matched insensitively;
* a value that cannot be filtered on is refused with the reason, never ignored;
* `approved: false` means all ligands, as the parameter says, not unapproved ones;
* ligand properties take either spelling of the ID, an unknown ID is an error,
  and a ligand without a structure answers with properties null and says so.
"""

import json
from pathlib import Path

import pytest

import tooluniverse.gtopdb_tool as gtopdb
from helpers import gtopdb_pubchem

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"
CONFIGS = {
    config["name"]: config
    for config in json.loads((DATA / "gtopdb_tools.json").read_text("utf-8"))
}


@pytest.fixture(autouse=True)
def _pubchem(monkeypatch):
    return gtopdb_pubchem.install(monkeypatch, gtopdb)


def _tool(name):
    return gtopdb.GtoPdbRESTTool(CONFIGS[name])


# --- paging ---------------------------------------------------------------
@pytest.mark.parametrize(
    "name, arguments, key",
    [
        ("GtoPdb_get_interactions", {"targetId": 1}, "interactions"),
        ("GtoPdb_search_ligands", {"approved": True}, "ligands"),
        ("GtoPdb_search_targets", {"name": "receptor"}, "targets"),
    ],
)
def test_every_match_is_reachable_through_limit_and_offset(name, arguments, key):
    tool = _tool(name)
    first = tool.run(dict(arguments, limit=1))["data"]
    assert first["total_matches"] >= 2, "needs more than one match to page over"

    seen, offset = [], 0
    while True:
        page = tool.run(dict(arguments, limit=1, offset=offset))["data"]
        assert page["returned"] == len(page[key])
        seen.extend(page[key])
        if not page["has_more"]:
            assert page["next_offset"] is None
            break
        offset = page["next_offset"]

    assert len(seen) == first["total_matches"]
    ids = [row.get("ligandId") or row.get("targetId") for row in seen]
    assert len(set(map(str, ids))) == len(ids) or key == "interactions"


def test_a_single_page_that_holds_everything_says_so():
    data = _tool("GtoPdb_get_interactions").run({"targetId": 1})["data"]

    assert data["result_set_complete"] is True
    assert data["has_more"] is False
    assert data["next_offset"] is None


def test_an_offset_past_the_end_is_an_empty_page_not_an_error():
    data = _tool("GtoPdb_get_interactions").run({"targetId": 1, "offset": 50})["data"]

    assert data["total_matches"] == 2
    assert data["returned"] == 0
    assert data["has_more"] is False


def test_the_config_declares_the_paging_it_applies():
    for name in (
        "GtoPdb_search_targets",
        "GtoPdb_search_ligands",
        "GtoPdb_get_interactions",
    ):
        props = CONFIGS[name]["parameter"]["properties"]
        assert props["offset"]["minimum"] == 0, name
        assert props["limit"]["maximum"] == gtopdb.MAX_LIMIT, name
        schema = CONFIGS[name]["return_schema"]["properties"]
        assert set(schema) >= {"total_matches", "has_more", "next_offset"}, name


# --- filters --------------------------------------------------------------
def test_a_ligand_type_filters_out_the_other_types():
    data = _tool("GtoPdb_search_ligands").run({"type": "Peptide"})["data"]

    assert [lig["ligandId"] for lig in data["ligands"]] == [9724]
    assert all(lig["type"] == "Peptide" for lig in data["ligands"])


@pytest.mark.parametrize(
    "spelling", ["Synthetic organic", "synthetic_organic", "SYNTHETIC ORGANIC"]
)
def test_the_type_vocabulary_is_matched_insensitively(spelling):
    data = _tool("GtoPdb_search_ligands").run({"type": spelling})["data"]

    assert data["total_matches"] == 2, spelling


def test_a_type_filter_says_that_it_misses_the_untyped_ligands():
    """About a quarter of the ligands carry no type in this copy."""
    data = _tool("GtoPdb_search_ligands").run({"type": "Peptide"})["data"]

    assert "carry no type" in data["note"]


@pytest.mark.parametrize(
    "value", ["Withdrawn", "Labelled", "Inorganic", "Endogenous peptide", "nonsense"]
)
def test_a_type_that_cannot_be_filtered_on_is_refused_with_the_reason(value):
    result = _tool("GtoPdb_search_ligands").run({"type": value})

    assert result["status"] == "error", value
    assert "Synthetic organic" in result["error"], "the error lists what does work"


def test_approved_true_keeps_only_approved_drugs():
    data = _tool("GtoPdb_search_ligands").run({"approved": True})["data"]

    assert all(lig["approved"] for lig in data["ligands"])
    assert data["total_matches"] == 4


def test_approved_false_means_all_ligands_as_the_parameter_says():
    """'approved drugs only (true) or all ligands (false/omit)'."""
    data = _tool("GtoPdb_search_ligands").run({"name": "serotonin", "approved": False})

    assert data["data"]["total_matches"] == 1
    assert data["data"]["ligands"][0]["approved"] is False


def test_a_target_type_filter_is_refused_rather_than_ignored():
    """GtoPdb's classification is behind its login; filtering would be a guess."""
    result = _tool("GtoPdb_search_targets").run({"name": "receptor", "type": "GPCR"})

    assert result["status"] == "error"
    assert "classification" in result["error"]
    assert "gene_symbol" in result["error"], "it has to say what to do instead"


def test_a_misspelt_filter_is_rejected_by_the_schema():
    for name, wrong in (
        ("GtoPdb_search_targets", {"target_name": "EGFR"}),
        ("GtoPdb_search_ligands", {"ligand_name": "aspirin"}),
        ("GtoPdb_get_interactions", {"gene": "EGFR"}),
        ("GtoPdb_get_ligand_properties", {"id": 4139}),
    ):
        error = _tool(name).validate_parameters(wrong)
        assert error is not None, f"{name} accepted {wrong} and would answer unfiltered"


def test_a_non_numeric_id_is_refused_rather_than_searched_for():
    result = _tool("GtoPdb_get_interactions").run({"targetId": "EGFR"})

    assert result["status"] == "error"
    assert "number" in result["error"]


# --- ligand properties ----------------------------------------------------
def test_either_spelling_of_the_ligand_id_works():
    tool = _tool("GtoPdb_get_ligand_properties")

    assert tool.run({"ligand_id": 4139}) == tool.run({"ligandId": 4139})


def test_the_property_names_are_the_ones_callers_already_read():
    """These came from the retired /molecularProperties and are read by name."""
    data = _tool("GtoPdb_get_ligand_properties").run({"ligand_id": 4139})["data"]

    assert set(data["properties"]) == {
        "hydrogenBondAcceptors",
        "hydrogenBondDonors",
        "rotatableBonds",
        "topologicalPolarSurfaceArea",
        "molecularWeight",
        "logP",
        "lipinskisRuleOfFive",
    }
    assert data["properties"]["molecularWeight"] == 180.16
    assert data["properties"]["logP"] == 1.2
    assert data["properties"]["lipinskisRuleOfFive"] == 0
    assert data["ligand"]["inchiKey"] == "BSYNRYMUTXBXSQ-UHFFFAOYSA-N"
    assert "differ" in data["note"], "PubChem's numbers are not GtoPdb's"


def test_a_ligand_with_no_structure_answers_with_properties_null():
    """Most antibodies and many peptides have no compound record."""
    data = _tool("GtoPdb_get_ligand_properties").run({"ligand_id": 13048})["data"]

    assert data["properties"] is None
    assert data["ligand"]["name"] == "ARMETL1"
    assert "no compound structure" in data["note"]


def test_a_missing_ligand_id_is_an_error():
    result = _tool("GtoPdb_get_ligand_properties").run({})

    assert result["status"] == "error"
    assert "ligand_id" in result["error"]


def test_a_rule_of_five_count_is_not_invented_from_missing_numbers():
    """Semaglutide has no XLogP in PubChem; 'breaks 3 of 4' would be wrong."""
    data = _tool("GtoPdb_get_ligand_properties").run({"ligand_id": 9724})["data"]

    assert data["properties"]["logP"] is None
    assert data["properties"]["lipinskisRuleOfFive"] is None
