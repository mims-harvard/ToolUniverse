"""CTD's own batchQuery answers again: the three directions declared dead work.

Also covers the organism mix (CTD curates human, mouse and rat against the same
gene) and the fall-back when ctdbase.org serves its anti-robot page instead of a
report.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse import ctd_tool
from tooluniverse.ctd_tool import CTDTool

CONFIGS = {
    t["name"]: t
    for t in json.loads(
        (Path(__file__).parents[2] / "src/tooluniverse/data/ctd_tools.json").read_text()
    )
}

CGIXNS = (
    "# Input\tChemicalName\tChemicalID\tCasRN\tGeneSymbol\tGeneID\tOrganism"
    "\tOrganismID\tInteraction\tInteractionActions\tPubMedIDs\n"
    "d002945\tCisplatin\tD002945\t15663-27-1\tA1CF\t29974\tHomo sapiens\t9606"
    "\tCisplatin results in decreased expression of A1CF mRNA"
    "\tdecreases^expression\t27392435|30000000\n"
    "d002945\tCisplatin\tD002945\t15663-27-1\tTP53\t7157\tMus musculus\t10090"
    "\tCisplatin affects the activity of TP53 protein\taffects^activity\t1\n"
    "d002945\tCisplatin\tD002945\t15663-27-1\tTP53\t7157\tHomo sapiens\t9606"
    "\tCisplatin results in increased expression of TP53 protein"
    "\tincreases^expression|increases^activity\t2\n"
    "d002945\tCisplatin\tD002945\t15663-27-1\tMDM2\t4193\t\t"
    "\tCisplatin affects the reaction\tdecreases^expression|increases^activity\t3\n"
)

GENE_DISEASES = (
    "# Input\tDiseaseName\tDiseaseID\tGeneSymbol\tGeneID\tDiseaseCategories"
    "\tDirectEvidence\tOmimIDs\tPubMedIDs\n"
    "tp53\tAdenocarcinoma\tMESH:D000230\tTP53\t7157\tCancer\ttherapeutic\t114480"
    "\t1|2\n"
    "tp53\tAsthma\tMESH:D001249\tTP53\t7157\tImmune system disease|Respiratory"
    " tract disease\tmarker/mechanism\t\t3\n"
)

NOT_FOUND = (
    "# Input\tChemicalName\tChemicalId\tCasRN\tGeneSymbol\tGeneId\tOrganism"
    "\tOrganismId\tPubMedIds\nnosuch [Object not found]\t\t\t\t\t\t\t\t\n"
)

ROBOT_PAGE = "<!DOCTYPE html>\n<html><body>Are you a robot?</body></html>"


class Reply:
    def __init__(self, text, status=200):
        self.text, self.status_code = text, status

    def raise_for_status(self):
        assert self.status_code < 400, self.status_code

    def json(self):
        return json.loads(self.text)


def call(name, body, **arguments):
    tool = CTDTool(CONFIGS[name])
    sent = {}

    def get(url, params=None, timeout=None, headers=None):
        sent.update(params or {})
        sent["url"] = url
        return Reply(body)

    with patch.object(ctd_tool.requests, "get", get):
        return tool.run(arguments), sent


def test_chemical_gene_interactions_carry_direction_and_evidence():
    out, sent = call(
        "CTD_get_chemical_gene_interactions", CGIXNS, input_terms="D002945"
    )
    assert out["status"] == "success", out
    assert sent["report"] == "cgixns" and sent["inputType"] == "chem"
    first = out["data"][0]
    assert first["source_id"] == "MESH:D002945"
    assert first["target_id"] == "NCBIGene:29974"
    assert first["object_direction_qualifier"] == "decreased"
    assert first["interaction_actions"] == ["decreases^expression"]
    assert first["pubmed_ids"] == ["27392435", "30000000"]
    assert out["data"][2]["object_direction_qualifier"] == "increased"
    # Actions that pull both ways leave no single direction.
    assert out["data"][3]["object_direction_qualifier"] is None
    assert out["metadata"]["total_results"] == 4


def test_gene_chemicals_is_the_same_report_from_the_other_side():
    out, sent = call("CTD_get_gene_chemicals", CGIXNS, input_terms="TP53")
    assert sent["inputType"] == "gene" and sent["report"] == "cgixns"
    assert out["data"][0]["target_name"] == "A1CF"


def test_species_are_counted_and_can_be_filtered():
    out, _ = call(
        "CTD_get_gene_chemicals", CGIXNS, input_terms="TP53", organism="Homo sapiens"
    )
    assert out["metadata"]["organism_counts"] == {
        "Homo sapiens": 2,
        "Mus musculus": 1,
        "unspecified": 1,
    }
    assert {row["organism"] for row in out["data"]} == {"Homo sapiens"}
    assert out["metadata"]["total_results"] == 2
    by_taxon, _ = call(
        "CTD_get_gene_chemicals", CGIXNS, input_terms="TP53", organism="10090"
    )
    assert [row["target_name"] for row in by_taxon["data"]] == ["TP53"]
    none, _ = call(
        "CTD_get_gene_chemicals", CGIXNS, input_terms="TP53", organism="Gallus gallus"
    )
    assert none["data"] == [] and "Homo sapiens" in none["metadata"]["note"]


def test_gene_diseases_returns_curated_associations():
    out, sent = call("CTD_get_gene_diseases", GENE_DISEASES, input_terms="TP53")
    assert sent["report"] == "diseases_curated"
    first, second = out["data"]
    assert first["source_id"] == "NCBIGene:7157"
    assert first["target_id"] == "MESH:D000230"
    assert first["qualified_predicate"] == "biolink:treats"
    assert first["omim_ids"] == ["114480"]
    assert second["disease_categories"] == [
        "Immune system disease",
        "Respiratory tract disease",
    ]
    assert second["qualified_predicate"] == "biolink:contributes_to"


def test_paging_reports_the_whole_set():
    out, _ = call(
        "CTD_get_chemical_gene_interactions", CGIXNS, input_terms="D002945", limit=2
    )
    assert len(out["data"]) == 2
    assert (out["metadata"]["has_more"], out["metadata"]["next_offset"]) == (True, 2)
    rest, _ = call(
        "CTD_get_chemical_gene_interactions",
        CGIXNS,
        input_terms="D002945",
        limit=2,
        offset=2,
    )
    assert rest["metadata"]["has_more"] is False


@pytest.mark.parametrize(
    "name", ["CTD_get_chemical_gene_interactions", "CTD_get_gene_diseases"]
)
def test_an_unknown_term_is_an_error_not_an_empty_success(name):
    out, _ = call(name, NOT_FOUND, input_terms="nosuch")
    assert out["status"] == "error" and "nosuch" in out["error"]


@pytest.mark.parametrize(
    "name", ["CTD_get_chemical_gene_interactions", "CTD_get_gene_diseases"]
)
def test_the_anti_robot_page_is_not_read_as_no_associations(name):
    out, _ = call(name, ROBOT_PAGE, input_terms="D002945")
    assert out["status"] == "error"
    assert "not evidence" in out["error"] or "UNAVAILABLE" in out["error"].upper()


def test_chemical_diseases_come_from_ctd_itself():
    body = (
        "# Input\tChemicalName\tChemicalID\tCasRN\tDiseaseName\tDiseaseID"
        "\tDiseaseCategories\tOmimIDs\tPubMedIDs\tDirectEvidence\n"
        "bisphenol a\tbisphenol A\tC006780\t80-05-7\tAsthma\tMESH:D001249"
        "\tImmune system disease\t\t1|2\tmarker/mechanism\n"
    )
    out, sent = call("CTD_get_chemical_diseases", body, input_terms="bisphenol A")
    assert sent["url"] == ctd_tool.CTD_BATCH_QUERY
    edge = out["data"][0]
    assert (edge["source_id"], edge["target_id"]) == ("MESH:C006780", "MESH:D001249")
    assert edge["target_name"] == "Asthma"
    assert out["metadata"]["backend"] == ctd_tool.CTD_SOURCE


def test_disease_chemicals_put_the_disease_first():
    body = (
        "# Input\tChemicalName\tChemicalID\tCasRN\tDiseaseName\tDiseaseID"
        "\tDiseaseCategories\tOmimIDs\tPubMedIDs\tDirectEvidence\n"
        "asthma\t1-hydroxypyrene\tC033146\t5315-79-7\tAsthma\tMESH:D001249"
        "\tImmune system disease\t\t33972693\tmarker/mechanism\n"
    )
    out, _ = call("CTD_get_disease_chemicals", body, input_terms="asthma")
    edge = out["data"][0]
    assert (edge["source_id"], edge["source_name"]) == ("MESH:D001249", "Asthma")
    assert (edge["target_id"], edge["target_name"]) == (
        "MESH:C033146",
        "1-hydroxypyrene",
    )


NO_DATA = (
    "# Input\tDiseaseName\tDiseaseID\tGeneSymbol\tGeneID\tDiseaseCategories"
    "\tDirectEvidence\tOmimIDs\tPubMedIDs\n"
    "a1cf [No associated data found]\t\t\t\t\t\t\t\t\n"
)

NO_DATA_CGIXNS = (
    "# Input\tChemicalName\tChemicalID\tCasRN\tGeneSymbol\tGeneID\tOrganism"
    "\tOrganismID\tInteraction\tInteractionActions\tPubMedIDs\n"
    "a1cf [No associated data found]\t\t\t\t\t\t\t\t\t\t\n"
)


@pytest.mark.parametrize(
    "name,body",
    [
        ("CTD_get_gene_diseases", NO_DATA),
        ("CTD_get_gene_chemicals", NO_DATA_CGIXNS),
    ],
)
def test_a_known_term_with_no_curation_is_empty_not_one_blank_edge(name, body):
    """CTD writes two different markers and they mean different things.

    "[No associated data found]" is a real gene with nothing curated. Parsed as
    data it became one edge with a null source_id and an empty name, reported as
    a success with total_results 1: a record that does not exist.
    """

    out, _ = call(name, body, input_terms="A1CF")
    assert out["status"] == "success", out
    assert out["data"] == []
    assert out["metadata"]["total_results"] == 0
    assert out["metadata"]["result_set_complete"] is True
    assert "curates no" in out["metadata"]["note"]


def test_a_chemical_with_no_curated_disease_does_not_fall_back_silently():
    body = (
        "# Input\tChemicalName\tChemicalID\tCasRN\tDiseaseName\tDiseaseID"
        "\tDiseaseCategories\tOmimIDs\tPubMedIDs\tDirectEvidence\n"
        "d002945 [No associated data found]\t\t\t\t\t\t\t\t\t\n"
    )
    out, _ = call("CTD_get_chemical_diseases", body, input_terms="D002945")
    assert out["status"] == "success"
    assert out["data"] == [] and out["metadata"]["total_results"] == 0
    assert out["metadata"]["backend"] == ctd_tool.CTD_SOURCE


def test_an_unknown_chemical_still_reaches_the_mydisease_fallback():
    """CTD's vocabulary is narrower than mydisease.info's, so it gets a turn."""

    tool = CTDTool(CONFIGS["CTD_get_chemical_diseases"])
    urls = []

    def get(url, params=None, timeout=None, headers=None):
        urls.append(url)
        if url == ctd_tool.CTD_BATCH_QUERY:
            return Reply(NOT_FOUND)
        return Reply(json.dumps({"hits": [], "total": 0}))

    with patch.object(ctd_tool.requests, "get", get):
        tool.run({"input_terms": "paracetamol"})
    assert urls[0] == ctd_tool.CTD_BATCH_QUERY
    assert any("mydisease" in url for url in urls[1:]), urls


@pytest.mark.parametrize("species", ["human", "Homo sapiens", "9606", "HUMAN"])
def test_a_species_can_be_named_the_way_a_caller_names_it(species):
    out, _ = call(
        "CTD_get_gene_chemicals", CGIXNS, input_terms="TP53", organism=species
    )
    assert {row["organism"] for row in out["data"]} == {"Homo sapiens"}


@pytest.mark.parametrize("term", ["NCBIGene:7157", "ncbigene:7157", "MESH:D002945"])
def test_an_identifier_in_the_form_these_tools_return_is_accepted(term):
    """The answers carry NCBIGene:7157; pasting it back must not be a dead end."""

    sent = {}

    def get(url, params=None, timeout=None, headers=None):
        sent.update(params or {})
        return Reply(CGIXNS)

    tool = CTDTool(CONFIGS["CTD_get_gene_chemicals"])
    with patch.object(ctd_tool.requests, "get", get):
        out = tool.run({"input_terms": term})
    assert sent["inputTerms"] == term.split(":", 1)[1]
    assert out["status"] == "success"


def test_the_gene_disease_tool_still_takes_its_old_argument_names():
    tool = CTDTool(CONFIGS["CTD_get_gene_diseases"])
    with patch.object(ctd_tool.requests, "get", lambda *a, **k: Reply(GENE_DISEASES)):
        for arguments in ({"gene_symbol": "TP53"}, {"query": "TP53"}):
            assert tool.run(arguments)["status"] == "success"
    properties = CONFIGS["CTD_get_gene_diseases"]["parameter"]["properties"]
    assert {"gene_symbol", "query"} <= set(properties)
