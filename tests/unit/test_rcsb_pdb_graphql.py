"""RCSB PDB tools: explicit GraphQL paths, labelled rows, and errors for unknown IDs."""

import json
from pathlib import Path

import pytest

from tooluniverse import rcsb_pdb_tool
from tooluniverse.rcsb_pdb_tool import RCSBTool, selection

pytestmark = pytest.mark.unit

CONFIG = Path(rcsb_pdb_tool.__file__).parent / "data" / "rcsb_pdb_tools.json"
TOOLS = {t["name"]: t for t in json.loads(CONFIG.read_text(encoding="utf-8"))}


class Reply:
    def __init__(self, body, status=200):
        self.body, self.status_code, self.headers = body, status, {}

    def json(self):
        return self.body


@pytest.fixture
def rcsb(monkeypatch):
    """Answer GraphQL queries from a list; record what was asked."""
    asked, answers = [], []

    def post(_session, method, url, json=None, timeout=None):
        assert (method, url) == ("POST", rcsb_pdb_tool.GRAPHQL_URL)
        asked.append(json["query"])
        return Reply(answers.pop(0))

    monkeypatch.setattr(rcsb_pdb_tool, "request_with_retry", post)
    monkeypatch.setattr(
        rcsb_pdb_tool.requests, "get", lambda url, timeout: Reply({}, 404)
    )
    return asked, answers


def test_selection_nests_dotted_paths():
    assert selection(["a.b", "a.c.d", "e"]) == "rcsb_id a { b c { d } } e"


@pytest.mark.parametrize(
    "name",
    [
        "get_source_organism_by_pdb_id",
        "get_sequence_lengths_by_pdb_id",
        "get_sequence_by_pdb_id",
        "get_mutation_annotations_by_pdb_id",
        "get_taxonomy_by_pdb_id",
        "get_host_organism_by_pdb_id",
    ],
)
def test_rows_per_entity_say_which_entity_and_chains(rcsb, name):
    asked, answers = rcsb
    answers.append({"data": {"entries": [{"rcsb_id": "4HHB"}]}})
    RCSBTool(TOOLS[name]).run({"pdb_id": "4hhb"})
    entity = asked[0].split("polymer_entities {", 1)[1]
    assert 'entries(entry_ids: ["4HHB"])' in asked[0]
    assert " rcsb_id " in entity and "auth_asym_ids" in entity


def test_ligand_bond_counts_name_the_ligand(rcsb):
    asked, answers = rcsb
    answers.append({"data": {"entries": [{"rcsb_id": "1HSG"}]}})
    RCSBTool(TOOLS["get_ligand_bond_count_by_pdb_id"]).run({"pdb_id": "1HSG"})
    ligands = asked[0].split(" nonpolymer_entities {", 1)[1]
    assert "chem_comp { id name }" in ligands
    assert "rcsb_chem_comp_info { bond_count }" in ligands


def test_smiles_tool_returns_stereochemistry():
    fields = TOOLS["get_ligand_smiles_by_chem_comp_id"]["fields"]["return_fields"]
    assert "rcsb_chem_comp_descriptor.SMILES_stereo" in fields


def test_unknown_entry_is_an_error(rcsb):
    _, answers = rcsb
    answers.append({"data": {"entries": []}})
    out = RCSBTool(TOOLS["get_structure_title_by_pdb_id"]).run({"pdb_id": "0ZZZ"})
    assert out["status"] == "error" and "0ZZZ" in out["error"]


def test_withdrawn_entry_names_its_replacement(rcsb, monkeypatch):
    _, answers = rcsb
    answers.append({"data": {"entries": []}})
    removed = {
        "rcsb_repository_holdings_removed": {
            "id_codes_replaced_by": ["2HHB", "4HHB"],
            "remove_date": "1984-07-18T00:00:00.000+00:00",
        }
    }
    monkeypatch.setattr(
        rcsb_pdb_tool.requests, "get", lambda url, timeout: Reply(removed)
    )
    out = RCSBTool(TOOLS["get_structure_title_by_pdb_id"]).run({"pdb_id": "1HHB"})
    assert "replaced by 2HHB, 4HHB" in out["error"]


def test_entry_id_given_to_an_entity_tool_lists_the_entities(rcsb):
    _, answers = rcsb
    answers += [
        {"data": {"polymer_entities": []}},
        {
            "data": {
                "entries": [
                    {
                        "rcsb_entry_container_identifiers": {
                            "polymer_entity_ids": ["1", "2"]
                        }
                    }
                ]
            }
        },
    ]
    out = RCSBTool(TOOLS["get_ec_number_by_entity_id"]).run({"entity_id": "4HHB"})
    assert out["status"] == "error"
    assert "4HHB_1, 4HHB_2" in out["error"]


def test_component_id_is_answered_from_the_component(rcsb):
    asked, answers = rcsb
    comp = {"rcsb_id": "ATP", "chem_comp": {"id": "ATP", "pdbx_formal_charge": 0}}
    answers += [{"data": {"entries": []}}, {"data": {"chem_comps": [comp]}}]
    out = RCSBTool(TOOLS["get_chem_comp_charge_and_ambiguity"]).run({"pdb_id": "ATP"})
    assert out == {"data": {"chem_comps": [comp]}, "status": "success"}
    assert 'chem_comps(comp_ids: ["ATP"])' in asked[1]


def test_refused_query_is_an_error(rcsb):
    _, answers = rcsb
    answers.append({"errors": [{"message": "Field 'x' is undefined"}]})
    out = RCSBTool(TOOLS["get_structure_title_by_pdb_id"]).run({"pdb_id": "4HHB"})
    assert out["status"] == "error" and "undefined" in out["error"]


def test_missing_ids_of_a_list_are_named(rcsb):
    _, answers = rcsb
    answers.append({"data": {"entries": [{"rcsb_id": "4HHB"}]}})
    out = RCSBTool(TOOLS["get_structure_title_by_pdb_id"]).run(
        {"pdb_id": ["4HHB", "0ZZZ"]}
    )
    assert out["not_found"] == ["0ZZZ"]
