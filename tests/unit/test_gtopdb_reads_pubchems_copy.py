"""GtoPdb's data comes from PubChem's copy, and says what that copy lacks.

GtoPdb closed in December 2026: /services answers 401 and every /DATA download
redirects to login.jsp, which the previous version read as a table with no rows,
so every search answered `total_matches: 0`. GtoPdb deposits the same records in
PubChem, openly, under its own target and ligand IDs. These tools read that copy.

The invariants here outlived two transports and are checked against the new one:
an exact hit comes first, a filter the caller gave narrows the answer, an empty
result says why, an unknown ID is an error rather than an empty success, and a
service that is down is an error rather than "nothing found".
"""

import json
from pathlib import Path

import pytest
import requests

import tooluniverse.gtopdb_tool as gtopdb
from helpers import gtopdb_pubchem

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"
CONFIGS = {
    config["name"]: config
    for config in json.loads((DATA / "gtopdb_tools.json").read_text("utf-8"))
}


@pytest.fixture
def calls(monkeypatch):
    return gtopdb_pubchem.install(monkeypatch, gtopdb)


def _tool(name):
    return gtopdb.GtoPdbRESTTool(CONFIGS[name])


def test_nothing_is_fetched_from_gtopdbs_own_site(calls):
    """Its downloads need a login; the stand-in fails the test if one is tried."""
    _tool("GtoPdb_get_interactions").run({"gene_symbol": "EGFR"})

    assert calls and all("ncbi.nlm.nih.gov" in url for url in calls), calls


def test_a_gene_filter_is_narrowed_to_that_gene(calls):
    """PubChem matches a filter as text: 'PTGS1' also returns PTGS2's rows."""
    result = _tool("GtoPdb_get_interactions").run({"gene_symbol": "PTGS1"})

    symbols = {row["targetGeneSymbol"] for row in result["data"]["interactions"]}
    assert symbols == {"PTGS1"}, symbols


def test_another_depositors_rows_are_left_out(calls):
    """The source filter is a text match too, so the source is checked again."""
    result = _tool("GtoPdb_get_interactions").run({"targetId": 1})

    names = [row["ligandName"] for row in result["data"]["interactions"]]
    assert "not GtoPdb" not in names, names
    assert len(names) == 2


def test_an_affinity_range_keeps_both_ends_and_a_single_value_is_not_a_range(calls):
    rows = _tool("GtoPdb_get_interactions").run({"targetId": 1})["data"]["interactions"]
    ranged = next(row for row in rows if row["ligandName"] == "5-hydroxytryptamine")
    single = next(row for row in rows if row["ligandName"] == "risperidone")

    assert (ranged["affinityLow"], ranged["affinityHigh"]) == ("9.1", "9.7")
    assert ranged["affinityMedian"] is None, "GtoPdb's median is not in this copy"
    assert ranged["affinity"] == "9.1 - 9.7"
    assert (single["affinityMedian"], single["affinityHigh"]) == ("6.2", None)


def test_the_species_a_measurement_is_in_is_kept(calls):
    rows = _tool("GtoPdb_get_interactions").run({"targetId": 1})["data"]["interactions"]

    assert {row["targetSpecies"] for row in rows} == {"Human", "Rat"}
    rat = next(row for row in rows if row["targetSpecies"] == "Rat")
    assert rat["targetGeneSymbol"] == "Htr1a", "the species' own spelling"
    assert rat["targetUniprotId"] == "P19327", "the rat protein, not the human one"


def test_a_species_filter_that_empties_the_answer_says_which_species_there_are(calls):
    data = _tool("GtoPdb_get_interactions").run({"targetId": 1, "species": "Dog"})[
        "data"
    ]

    assert data["total_matches"] == 0
    assert "Human" in data["note"] and "Rat" in data["note"]


def test_a_ligand_without_interactions_is_not_read_as_an_absent_drug(calls):
    """GtoPdb curates selected targets: silence is not evidence of no binding."""
    data = _tool("GtoPdb_get_interactions").run({"ligandId": 7093})["data"]

    assert data["total_matches"] == 0
    assert "not evidence" in data["note"]
    assert "ChEMBL_search_activities" in data["note"], "a way on has to be named"


def test_an_exact_hit_is_not_buried_under_the_other_matches(calls):
    """Searching "EGFR" led with PKR1 before, because EGFR is in its synonyms."""
    targets = _tool("GtoPdb_search_targets").run({"name": "EGFR"})["data"]["targets"]

    assert targets[0]["geneSymbol"] == "EGFR", [t["geneSymbol"] for t in targets]


def test_a_target_is_one_record_over_its_species(calls):
    targets = _tool("GtoPdb_search_targets").run({"name": "5-HT1A"})["data"]["targets"]

    assert len(targets) == 1, "one target, not one row per interaction"
    assert targets[0]["species"] == ["Human", "Rat"]
    assert targets[0]["interactionCount"] == 2
    assert targets[0]["geneSymbol"] == "HTR1A", "the human spelling"


def test_what_the_copy_lacks_is_null_and_said_in_the_answer(calls):
    data = _tool("GtoPdb_search_targets").run({"name": "5-HT1A"})["data"]

    assert data["targets"][0]["type"] is None
    assert data["targets"][0]["familyName"] is None
    assert "types and families are not" in data["note"]


def test_a_greek_subtype_is_searched_without_the_word_rather_than_coming_back_empty(
    calls,
):
    """GtoPdb writes "β2-adrenoceptor"; people type "beta-adrenoceptor"."""
    data = _tool("GtoPdb_search_targets").run({"name": "beta-COX"})["data"]

    assert data["total_matches"] == 2
    assert "beta was dropped" in data["note"]


def test_a_ligand_carries_gtopdbs_own_text_and_flags(calls):
    ligands = _tool("GtoPdb_search_ligands").run({"name": "aspirin"})["data"]["ligands"]

    assert [lig["ligandId"] for lig in ligands] == [4139]
    assert ligands[0]["approved"] is True
    assert ligands[0]["whoEssential"] is True
    assert ligands[0]["type"] == "Synthetic organic"
    assert "cyclooxygenase inhibitor" in ligands[0]["comment"]
    assert "treat pain" in ligands[0]["clinicalUse"]
    assert ligands[0]["smiles"] == "CC(=O)OC1=CC=CC=C1C(=O)O"
    assert ligands[0]["synonyms"] == "ACETYLSALICYLIC ACID"
    assert "GTPL4139" not in ligands[0]["synonyms"], "an internal id is not a name"


def test_a_ligand_with_no_type_in_the_copy_is_null_rather_than_guessed(calls):
    ligands = _tool("GtoPdb_search_ligands").run({"name": "ARMETL1"})["data"]["ligands"]

    assert ligands[0]["type"] is None
    assert ligands[0]["pubchemCid"] is None, "PubChem has no structure for it"
    assert ligands[0]["smiles"] is None


def test_an_interaction_says_whether_its_ligand_is_an_approved_drug(calls):
    rows = _tool("GtoPdb_get_interactions").run({"gene_symbol": "EGFR"})["data"][
        "interactions"
    ]

    assert rows[0]["approvedLigand"] is True
    assert rows[0]["ligandType"] == "Synthetic organic"
    assert rows[0]["selectivity"] is None, "not in this copy, and not asserted to be no"


def test_a_failed_status_lookup_does_not_read_as_an_unapproved_drug(monkeypatch):
    gtopdb_pubchem.install(monkeypatch, gtopdb, failing="esearch")
    # The interactions themselves come from the table, which is up.
    data = _tool("GtoPdb_get_interactions").run({"gene_symbol": "EGFR"})["data"]

    assert data["interactions"][0]["approvedLigand"] is None
    assert "does not mean" in data["note"]


def test_a_search_with_no_filter_is_refused(calls):
    for name in (
        "GtoPdb_search_ligands",
        "GtoPdb_search_targets",
        "GtoPdb_get_interactions",
    ):
        assert _tool(name).run({})["status"] == "error", name


def test_an_unknown_ligand_id_is_an_error_not_an_empty_success(calls):
    result = _tool("GtoPdb_get_ligand_properties").run({"ligand_id": 999999})

    assert result["status"] == "error"
    assert "999999" in result["error"]


def test_a_service_that_is_down_is_an_error_not_nothing_found(monkeypatch):
    gtopdb_pubchem.install(monkeypatch, gtopdb, failing="table")

    result = _tool("GtoPdb_get_interactions").run({"gene_symbol": "EGFR"})

    assert result["status"] == "error"
    assert "HTTP 500" in result["error"]
    assert "says nothing about what GtoPdb holds" in result["error"]


def test_missing_structure_data_is_an_error_not_a_ligand_without_structure(
    calls, monkeypatch
):
    answer = gtopdb.request_with_retry

    def without_properties(session, method, url, **kwargs):
        response = answer(session, method, url, **kwargs)
        if "/rest/pug/" in url:
            response.json = lambda: {}
        return response

    monkeypatch.setattr(gtopdb, "request_with_retry", without_properties)

    result = _tool("GtoPdb_get_ligand_properties").run({"ligand_id": 4139})

    assert result["status"] == "error"


def test_a_network_failure_comes_back_as_an_envelope(monkeypatch):
    """run() must never raise, whatever the network does."""

    def boom(session, method, url, **kwargs):
        raise requests.exceptions.ConnectionError("no route to host")

    monkeypatch.setattr(gtopdb, "request_with_retry", boom)

    result = _tool("GtoPdb_search_ligands").run({"name": "aspirin"})

    assert result["status"] == "error"
    assert "PubChem" in result["error"]


def test_every_answer_names_where_the_data_came_from(calls):
    for name, arguments in (
        ("GtoPdb_search_targets", {"name": "EGFR"}),
        ("GtoPdb_search_ligands", {"name": "aspirin"}),
        ("GtoPdb_get_interactions", {"gene_symbol": "EGFR"}),
        ("GtoPdb_get_ligand_properties", {"ligand_id": 4139}),
    ):
        data = _tool(name).run(arguments)["data"]
        assert "PubChem" in data["source"] and "GtoPdb" in data["source"], name
        assert "CC BY-SA" in data["license"], name


def test_the_disease_tools_are_retired_with_their_evidence():
    assert "GtoPdb_search_diseases" not in CONFIGS
    assert "GtoPdb_get_disease_associations" not in CONFIGS

    retired = json.loads((DATA / "broken_apis" / "gtopdb_rest.json").read_text("utf-8"))
    assert retired["retry_after"]
    for name in ("GtoPdb_search_diseases", "GtoPdb_get_disease_associations"):
        assert name in retired["affected_tools"]


def test_no_tool_still_points_at_the_site_that_needs_a_login():
    source = (
        Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "gtopdb_tool.py"
    ).read_text("utf-8")

    assert "guidetopharmacology.org" not in source.split('"""', 2)[2], (
        "a guidetopharmacology.org URL outside the module docstring means a tool "
        "is still calling the site that asks for a login"
    )


def test_an_interaction_listed_in_two_halves_is_counted_once(calls, monkeypatch):
    """Rat beta-2 adrenoceptor, live: 153 rows for 143 interactions."""
    whole = dict(gtopdb_pubchem.ROWS[4])
    gene_half = {k: v for k, v in whole.items() if k not in ("protacxn", "protname")}
    protein_half = {k: v for k, v in whole.items() if k != "genename"}
    other_value = dict(protein_half, actvalue="7.7")
    monkeypatch.setattr(
        gtopdb_pubchem, "ROWS", [protein_half, other_value, gene_half, whole]
    )
    found = _tool("GtoPdb_get_interactions").run({"targetId": 1})["data"]
    assert found["total_matches"] == 3  # the joined one, 7.7, and the whole row
    joined = [i for i in found["interactions"] if i["affinity"] == "6.2"]
    assert {(i["targetGeneSymbol"], i["targetUniprotId"]) for i in joined} == {
        ("Htr1a", "P19327")
    }
    target = _tool("GtoPdb_search_targets").run({"name": "5-HT1A"})["data"]["targets"][
        0
    ]
    assert target["interactionCount"] == 3


def test_the_subunits_of_a_complex_are_not_joined(calls, monkeypatch):
    half = {k: v for k, v in gtopdb_pubchem.ROWS[4].items() if k != "genename"}
    gene = {k: v for k, v in gtopdb_pubchem.ROWS[4].items() if k != "protacxn"}
    rows = [half, dict(half, protacxn="P00002"), gene]
    monkeypatch.setattr(gtopdb_pubchem, "ROWS", rows)
    found = _tool("GtoPdb_get_interactions").run({"targetId": 1})["data"][
        "interactions"
    ]
    assert {i["targetUniprotId"] for i in found} == {"P19327", "P00002", None}
