"""What the Ensembl tools send, and what they make of the answer.

Every canned response below has the shape and wording rest.ensembl.org gave for
that request on 2026-12-24.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from tooluniverse.ensembl_map_tool import EnsemblMapTool
from tooluniverse.ensembl_tool import EnsemblRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"


def _config(name, file="ensembl_tools.json"):
    return next(t for t in json.loads((DATA / file).read_text()) if t["name"] == name)


class Server:
    """Answers {path suffix: payload or (status, payload)}, recording requests."""

    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def __call__(self, _session, _method, url, params=None, **_kwargs):
        self.calls.append((url, dict(params or {})))
        path = url.split(".org", 1)[1]
        answer = self.answers.get(path, (400, {"error": "not found"}))
        if callable(answer):
            answer = answer(params or {})
        status, payload = answer if isinstance(answer, tuple) else (200, answer)
        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(payload).encode()
        response.headers["content-type"] = "application/json"
        response.url = url
        return response


def _run(name, arguments, answers):
    server = Server(answers)
    with patch("tooluniverse.ensembl_tool.request_with_retry", server):
        return EnsemblRESTTool(_config(name)).run(arguments), server.calls


# --- flags and defaults -----------------------------------------------------


def test_a_flag_set_to_zero_is_not_sent():
    # /vep reads CADD=0 as "add CADD scores".
    _, calls = _run(
        "ensembl_vep_region",
        {"species": "human", "region": "7:1-1", "allele": "T", "CADD": 0, "GO": 1},
        {"/vep/human/region/7:1-1/T": []},
    )
    assert "CADD" not in calls[0][1]
    assert calls[0][1]["GO"] == 1


def test_homology_leaves_sequences_out_unless_asked():
    # BRCA2 against all species: 1.4 MB with Ensembl's defaults, 0.16 MB with
    # the defaults the schema declares.
    path = "/homology/symbol/human/BRCA2"
    arguments = {"species": "human", "symbol": "BRCA2"}
    _, calls = _run("ensembl_get_homology", arguments, {path: {"data": []}})
    assert calls[0][1]["sequence"] == "none"
    assert calls[0][1]["aligned"] == 0
    _, calls = _run(
        "ensembl_get_homology",
        {**arguments, "sequence": "protein", "aligned": True},
        {path: {"data": []}},
    )
    assert calls[0][1]["sequence"] == "protein"
    assert calls[0][1]["aligned"] == 1


def test_variation_phenotypes_are_requested_by_default():
    _, calls = _run(
        "ensembl_get_variation_phenotypes",
        {"id": "rs699"},
        {"/variation/human/rs699": {}},
    )
    assert calls[0][1]["phenotypes"] == 1


def test_several_species_are_sent_as_a_repeated_parameter():
    _, calls = _run(
        "ensembl_get_genetree",
        {"id": "ENSGT00390000003602", "prune_species": "homo_sapiens, mus_musculus"},
        {"/genetree/id/ENSGT00390000003602": {}},
    )
    assert calls[0][1]["prune_species"] == ["homo_sapiens", "mus_musculus"]


def test_protein_sequences_of_a_gene_come_as_a_list():
    def sequence(params):
        if params.get("multiple_sequences"):
            return [{"id": "ENSP1", "seq": "MPI"}, {"id": "ENSP2", "seq": "MP"}]
        return 400, {
            "error": 'Requesting a gene and type not equal to "genomic" can result '
            "in multiple sequences. 15 sequences detected. Please rerun your request "
            "and specify the multiple_sequences parameter"
        }

    result, _ = _run(
        "ensembl_get_sequence",
        {"id": "ENSG00000139618", "type": "protein"},
        {"/sequence/id/ENSG00000139618": sequence},
    )
    assert [r["id"] for r in result["data"]] == ["ENSP1", "ENSP2"]


@pytest.mark.parametrize(
    "ours, theirs",
    [("constrained_element", "constrained"), ("simple_feature", "simple")],
)
def test_feature_names_are_the_ones_ensembl_understands(ours, theirs):
    _, calls = _run(
        "ensembl_get_overlap_features",
        {"species": "human", "region": "7:1-9", "feature": ours},
        {"/overlap/region/human/7:1-9": []},
    )
    assert calls[0][1]["feature"] == theirs


def test_grch37_goes_to_the_grch37_server():
    result, calls = _run(
        "ensembl_lookup_gene",
        {"gene_id": "BRCA1", "assembly": "hg19"},
        {"/lookup/symbol/homo_sapiens/BRCA1": {"start": 41196312}},
    )
    assert calls[0][0].startswith("https://grch37.rest.ensembl.org/")
    assert "assembly" not in calls[0][1]
    assert result["data"]["start"] == 41196312


# --- identifiers ------------------------------------------------------------


def test_a_version_suffix_is_removed_and_said():
    result, calls = _run(
        "ensembl_lookup_gene",
        {"gene_id": "ENSG00000139618.15"},
        {"/lookup/id/ENSG00000139618": {"id": "ENSG00000139618", "version": 19}},
    )
    assert result["data"]["version"] == 19
    assert "Version 15" in result["metadata"]["note"]
    assert len(calls) == 1


def test_a_stable_id_of_another_database_is_looked_up_as_an_id():
    result, _ = _run(
        "ensembl_lookup_gene",
        {"gene_id": "WBGene00006763"},
        {"/lookup/id/WBGene00006763": {"display_name": "unc-26"}},
    )
    assert result["data"]["display_name"] == "unc-26"


def test_a_synonym_finds_its_gene_and_says_so():
    result, _ = _run(
        "ensembl_lookup_gene",
        {"gene_id": "HER2"},
        {
            "/xrefs/symbol/homo_sapiens/HER2": [
                {"type": "gene", "id": "ENSG00000141736"},
                {"type": "gene", "id": "LRG_724"},
            ],
            "/lookup/id/ENSG00000141736": {"display_name": "ERBB2"},
        },
    )
    assert result["data"]["display_name"] == "ERBB2"
    assert "synonym of ERBB2" in result["metadata"]["note"]


def test_an_unknown_symbol_is_still_an_error():
    result, _ = _run(
        "ensembl_lookup_gene",
        {"gene_id": "NOTAGENE"},
        {
            "/lookup/symbol/homo_sapiens/NOTAGENE": (
                400,
                {"error": "No valid lookup found for symbol NOTAGENE"},
            ),
            "/xrefs/symbol/homo_sapiens/NOTAGENE": [],
        },
    )
    assert result["status"] == "error"
    assert "No valid lookup found for symbol NOTAGENE" in result["error"]


# --- cross-references -------------------------------------------------------


def _xrefs(params):
    if params.get("external_db"):
        return []
    rows = [{"dbname": "HGNC", "primary_id": "HGNC:1101"}]
    if params.get("all_levels"):
        rows += [
            {"dbname": "Uniprot/SWISSPROT", "primary_id": "P51587"},
            {"dbname": "Uniprot/SWISSPROT", "primary_id": "P51587"},
            {"dbname": "RefSeq_mRNA", "primary_id": "NM_000059"},
        ]
    return rows


@pytest.mark.parametrize(
    "asked, accession", [("UniProt", "P51587"), ("RefSeq", "NM_000059")]
)
def test_uniprot_and_refseq_of_a_gene_are_found(asked, accession):
    result, _ = _run(
        "ensembl_get_xrefs",
        {"id": "ENSG00000139618", "external_db": asked},
        {"/xrefs/id/ENSG00000139618": _xrefs},
    )
    assert [r["primary_id"] for r in result["data"]] == [accession]


def test_an_unknown_database_name_lists_the_known_ones():
    result, _ = _run(
        "ensembl_get_xrefs",
        {"id": "ENSG00000139618", "external_db": "Foo"},
        {"/xrefs/id/ENSG00000139618": _xrefs},
    )
    assert result["data"] == []
    assert "HGNC" in result["metadata"]["available_databases"]


# --- ontology ---------------------------------------------------------------

_RECORD = {
    "parents": [{"accession": "GO:0012501"}],
    "children": [{"accession": "GO:0006925"}],
}
_UP = [{"accession": "GO:0012501"}, {"accession": "GO:0008219"}]
_DOWN = [{"accession": "GO:0006925"}, {"accession": "GO:0043276"}]


@pytest.mark.parametrize("swapped", [True, False])
def test_ancestors_are_ancestors_whichever_way_ensembl_answers(swapped):
    answers = {
        "/ontology/id/GO:0006915": _RECORD,
        "/ontology/ancestors/GO:0006915": _DOWN if swapped else _UP,
        "/ontology/descendants/GO:0006915": _UP if swapped else _DOWN,
    }
    up, _ = _run("ensembl_get_ontology_ancestors", {"id": "GO:0006915"}, answers)
    down, _ = _run("ensembl_get_ontology_descendants", {"id": "GO:0006915"}, answers)
    assert up["data"] == _UP
    assert down["data"] == _DOWN
    # Ensembl's copy of an ontology lacks relations: never passed off as whole.
    assert "can be partial" in up["metadata"]["note"]
    assert "can be partial" in down["metadata"]["note"]


# --- coordinate mapping -----------------------------------------------------


def _map(name, arguments, payload):
    calls = []

    def get(url, **_kwargs):
        calls.append(url)
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(payload).encode()
        return response

    with patch("tooluniverse.ensembl_map_tool.requests.get", get):
        tool = EnsemblMapTool(_config(name, "ensembl_map_tools.json"))
        return tool.run(arguments), calls


def test_a_position_past_the_end_is_not_a_genomic_coordinate():
    # Ensembl repeats the given numbers with gap=1: chr17:99999-100000 is not
    # where TP53 is.
    result, _ = _map(
        "EnsemblMap_translate_coordinates",
        {"ensembl_id": "ENST00000269305", "start": 99999, "end": 100000},
        {
            "mappings": [
                {
                    "assembly_name": "GRCh38",
                    "strand": 0,
                    "coord_system": "chromosome",
                    "start": 99999,
                    "end": 100000,
                    "seq_region_name": "17",
                    "rank": 0,
                    "gap": 1,
                }
            ]
        },
    )
    assert result["status"] == "error"
    assert "outside ENST00000269305" in result["error"]


def test_the_coordinate_type_is_declared():
    config = _config("EnsemblMap_translate_coordinates", "ensembl_map_tools.json")
    declared = config["parameter"]["properties"]["coordinate_type"]
    assert declared["enum"] == ["cdna", "cds"]


@pytest.mark.parametrize(
    "arguments, path",
    [
        ({"ensembl_id": "ENST00000269305"}, "/map/cdna/ENST00000269305/"),
        (
            {"ensembl_id": "ENST00000269305.9", "coordinate_type": "cds"},
            "/map/cds/ENST00000269305/",
        ),
        ({"ensembl_id": "ENSMUSP00000104298"}, "/map/translation/ENSMUSP00000104298/"),
    ],
)
def test_positions_are_counted_from_where_the_caller_says(arguments, path):
    _, calls = _map(
        "EnsemblMap_translate_coordinates",
        {**arguments, "start": 1, "end": 2},
        {"mappings": []},
    )
    assert path in calls[0]


def test_ucsc_assembly_and_chromosome_names_are_translated():
    result, calls = _map(
        "EnsemblMap_convert_coordinates",
        {
            "source_assembly": "hg19",
            "target_assembly": "hg38",
            "chromosome": "chr7",
            "start": 140453136,
            "end": 140453136,
        },
        {"mappings": []},
    )
    assert calls[0].endswith("/map/human/GRCh37/7:140453136..140453136/GRCh38")
    assert "no counterpart" in result["metadata"]["note"]
