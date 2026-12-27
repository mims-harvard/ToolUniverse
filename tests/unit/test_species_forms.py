"""A species may be given as common name, scientific name or NCBI taxon id."""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest
import requests

from tooluniverse._lazy_registry_static import STATIC_LAZY_REGISTRY
from tooluniverse.tool_registry import get_tool_class_lazy

SRC = Path(__file__).parents[2] / "src" / "tooluniverse"
HUMAN = ("human", "Homo sapiens", "homo_sapiens", "H. sapiens", "9606", 9606)
CONFIGS = {
    t["name"]: t
    for f in (SRC / "data").glob("*.json")
    for t in json.loads(f.read_text(encoding="utf-8"))
    if isinstance(t, dict) and "name" in t and "parameter" in t
}


def _tool(name):
    config = CONFIGS[name]
    return get_tool_class_lazy(config["type"])(config)


def _response(body):
    r = MagicMock(status_code=200, ok=True, text=json.dumps(body), headers={})
    r.json.return_value = body
    return r


# tool, parameter, other arguments, what the service must be sent
SENT = [
    ("AIRR_search_repertoires", "species", {}, "Homo sapiens"),
    ("UniBind_search_datasets", "species", {}, "Homo sapiens"),
    ("ImmPort_search_studies", "species", {"query": "flu"}, "Homo sapiens"),
    ("AllenCellTypes_search_specimens", "species", {}, "Homo Sapiens"),
    ("RCSBAdvSearch_search_structures", "organism", {}, "Homo sapiens"),
    ("SCXA_search_gene", "species", {"gene": "TP53"}, "Homo sapiens"),
    ("jaspar_search_matrices", "species", {}, "9606"),
    ("MassIVE_search_datasets", "species", {}, "9606"),
    ("Pfam_get_family_proteins", "tax_id", {"pfam_accession": "PF00125"}, "9606"),
    ("PANTHER_gene_info", "organism", {"gene_id": "TP53", "gene_list": "TP53"}, "9606"),
    ("STRING_map_identifiers", "species", {"protein_ids": ["TP53"]}, "9606"),
    ("Dfam_search_families", "clade", {}, "9606"),
]  # fmt: skip


@pytest.mark.parametrize("name,param,others,sent", SENT)
def test_every_form_sends_the_same_request(name, param, others, sent):
    seen = set()
    for value in HUMAN:
        with patch("requests.sessions.Session.request") as request:
            request.return_value = _response({})
            _tool(name).run({**others, param: value})
        assert request.called, f"{name}: {value!r} sent nothing"
        seen.add(repr(request.call_args))
    assert len(seen) == 1, seen
    assert sent in seen.pop()


@pytest.mark.parametrize(
    "name,param,others",
    [
        ("AllenCellTypes_search_specimens", "species", {}),  # human and mouse only
        ("Pfam_get_family_proteins", "tax_id", {"pfam_accession": "PF00125"}),
        ("PANTHER_gene_info", "organism", {"gene_id": "TP53", "gene_list": "TP53"}),
        ("STRING_map_identifiers", "species", {"protein_ids": ["TP53"]}),
    ],
)
def test_a_word_is_refused_where_the_service_takes_a_number_or_a_list(
    name, param, others
):
    with patch("requests.sessions.Session.request") as request:
        result = _tool(name).run({**others, param: "blorptail"})
    assert not request.called
    assert result["status"] == "error"
    for form in ("'human'", "'Homo sapiens'", "9606", "blorptail"):
        assert form in result["error"]


def _declared():
    """(tool name, parameter) for every tool that uses the helper."""
    using = {
        f.stem for f in SRC.glob("*.py") if "species_params" in f.read_text("utf-8")
    }
    for name, config in CONFIGS.items():
        if STATIC_LAZY_REGISTRY.get(config.get("type")) not in using:
            continue
        run = get_tool_class_lazy(config["type"]).run
        names = {
            *getattr(run, "species_forms", ()),
            *((config.get("fields") or {}).get("species_params") or {}),
        }
        for param in names & set(config["parameter"].get("properties") or {}):
            yield name, param


def test_the_schemas_let_every_form_through():
    pairs = list(_declared())
    assert len(pairs) > 80
    refused = []
    for name, param in pairs:
        schema = CONFIGS[name]["parameter"]["properties"][param]
        if "not supported" in schema.get("description", "").lower():
            continue
        for value in ("human", "Homo sapiens", 9606):
            if list(jsonschema.Draft7Validator(schema).iter_errors(value)):
                refused.append((name, param, value))
    assert not refused


def test_the_table_has_no_ambiguous_name():
    from tooluniverse import species_forms as sf

    count = {}
    for s in sf.SPECIES:
        for name in {s.taxid, s.scientific, s.common, *s.aliases}:
            count[sf._key(name)] = count.get(sf._key(name), 0) + 1
    assert set(count.values()) == {1}
    for word in (
        "fish",
        "monkey",
        "frog",
        "hamster",
        "drosophila",
        "nematode",
        "Mus musculus C57BL/6",
    ):
        assert sf.find_species(word) is None


def test_forms_keep_what_only_the_service_knows():
    from tooluniverse import species_forms as sf

    assert sf.TAXID.convert("559292") == ("559292", None)  # a strain id stays
    assert sf.SCIENTIFIC.convert("559292")[0] == "Saccharomyces cerevisiae"
    assert sf.TAXID.convert("NCBITaxon:12345")[0] == "12345"
    assert sf.SCIENTIFIC.convert("Mus musculus C57BL/6")[0] == "Mus musculus C57BL/6"
    assert sf.SCIENTIFIC.convert("Equus asinus")[0] == "Equus asinus"
    assert sf.TAXID.convert("Equus asinus")[1]
    assert sf.SCIENTIFIC.convert(12345)[1]
    assert sf.KEGG.convert("eco")[0] == "eco" == sf.KEGG.convert("E. coli")[0]
    assert sf.TAXID_INT(yeast=559292).convert("4932")[0] == 559292
    assert sf.EachOf(sf.TAXID).convert("human, 10090")[0] == "9606,10090"
    assert sf.OneOf({"human": "Human"}, "auto").convert("AUTO")[0] == "auto"
    assert "'human'" in sf.OneOf({"human": "Human"}).convert("rat")[1]
    assert sf.TAXID.convert(None) == (None, None)


def _noted(answer, asked):
    """The species_note that ``answer`` gets when the caller asked for ``asked``."""
    from tooluniverse.species_forms import SCIENTIFIC, run_with_species

    result = run_with_species(
        lambda _: answer, {"species": asked}, {"species": SCIENTIFIC}
    )
    return {**result, **(result.get("metadata") or {})}.get("species_note")


def _ok(**rest):
    return {"status": "success", **rest}


# The shapes the tools answer in.
EMPTY = [
    _ok(data=[], metadata={"total_matches": 0}),
    _ok(data={"count": 0, "next": None, "results": []}, url="https://jaspar"),
    _ok(data={"@graph": [], "@type": ["Search"], "total": 0}),
    _ok(data={"filters_applied": {"organism": "x"}, "structures": [], "count": 0}),
    _ok(data={"header": {"version": "0.3"}, "esearchresult": {"count": "0"}}),
    _ok(data={"total_matching": 0, "datasets": []}, metadata={"searched": 2311}),
    _ok(matched_by=None, match_count=0, records=[]),
]
HOLDS = [
    _ok(data=[{"id": 1}]),
    _ok(data={"tax_id": "559292", "rank": "strain", "other_names": []}),
    _ok(data={"esearchresult": {"count": "3", "idlist": []}}),
    _ok(data={"experiments": [1], "total_count": 11, "gene_specific_count": 0}),
    _ok(matched_by="common_name", match_count=1, records=[{"Genus": "Mus"}]),
]


@pytest.mark.parametrize("answer", EMPTY)
def test_an_answer_without_records_names_the_accepted_forms(answer):
    note = _noted(answer, "blorptail")
    for form in ("No records", "'blorptail'", "'human'", "'Homo sapiens'", "9606"):
        assert form in note
    for known in ("human", "homo_sapiens", 9606, "559292"):
        assert _noted(answer, known) is None


@pytest.mark.parametrize("answer", HOLDS)
def test_an_answer_with_records_is_not_called_empty(answer):
    assert _noted(answer, "blorptail") is None


def test_the_answers_of_anage_and_ebi_taxonomy_are_not_called_empty():
    """'naked mole-rat' is the example of AnAge's own description."""
    row = {"Common name": "Naked mole-rat", "Genus": "Heterocephalus"}
    with patch("tooluniverse.hagr_tool._load_dataset", return_value=[row]):
        found = _tool("HAGR_AnAge_get_species").run({"species": "naked mole-rat"})
    assert found["match_count"] == 1 and "species_note" not in found
    body = {"taxId": "284590", "scientificName": "Kluyveromyces lactis NRRL Y-1140"}
    with patch("requests.sessions.Session.request", return_value=_response(body)):
        found = _tool("EBITaxonomy_get_by_id").run({"tax_id": "284590"})
    assert found["data"]["scientific_name"].startswith("Kluyveromyces")
    assert "species_note" not in found["metadata"]


def test_an_error_of_the_service_stays_and_the_note_does_not_blame_the_species():
    failed = {"status": "error", "error": "Request timed out"}
    assert _noted(failed, "human") is None
    assert "No records" not in _noted(failed, "blorptail")
    from tooluniverse.species_forms import SCIENTIFIC, run_with_species

    result = run_with_species(
        lambda _: failed, {"species": "blorptail"}, {"species": SCIENTIFIC}
    )
    assert result["error"] == "Request timed out"


@pytest.mark.parametrize(
    "name,param,word",
    [
        *[
            (tool, param, word)
            for tool, param in (
                ("RCSBAdvSearch_search_structures", "organism"),
                ("PDBeSearch_search_by_organism", "organism"),
                ("OSDR_search_studies", "organism"),
                ("IMGT_get_germline_gene_fasta", "species"),
                ("ExpressionAtlas_search_experiments", "species"),
            )
            for word in ("Mus", "Zea", "metagenome", "unidentified", "HIV")
        ],
        ("OSDR_search_studies", "organism", "microbiota"),
        ("OSDR_search_studies", "organism", "drosophila"),
        ("MetaboAnalyst_get_pathway_library", "organism", "ko"),
        ("PanglaoDB_cell_types_for_gene", "species", "all"),
        ("PathwayCommons_search", "organism", "Mycobacterium tuberculosis"),
        ("intact_get_interactions_by_organism", "taxid", "Plasmodium falciparum"),
        ("jaspar_search_matrices", "species", "Equus asinus"),
        ("gProfiler_convert_ids", "organism", "gp__abcd_1234_xyz"),
    ],
)
def test_a_word_outside_the_table_goes_on_to_the_service(name, param, word):
    """'Mus' finds 199 studies in OSDR, 'metagenome' 178 structures in RCSB."""
    form = get_tool_class_lazy(CONFIGS[name]["type"]).run.species_forms[param]
    assert form.convert(word) == (word, None)


def test_encode_biosamples_filters_on_the_fields_a_biosample_has():
    tool = _tool("ENCODE_search_biosamples")
    with patch(
        "tooluniverse.encode_tool._http_get", return_value={"@graph": []}
    ) as get:
        tool.run({"organism": "human", "treatment": "ethanol"})
    url = get.call_args[0][0]
    assert re.search(r"[?&]organism\.scientific_name=Homo\+sapiens", url)
    assert "treatments.treatment_term_name=ethanol" in url


STRAINS = [
    ("PANTHER_gene_info", "organism", ("559292", "284812", "83333")),
    ("GO_get_genes_for_term", "taxon", ("559292", "284812", "83333")),
    ("UniProtIDMap_gene_to_uniprot", "tax_id", ("559292", "284812", "562")),
    ("GlyGen_search_glycoproteins", "organism_id", ("559292", "4896", "562")),
    ("CodonUsage_get_table", "taxid", ("4932", "4896", "83333")),
]


@pytest.mark.parametrize("name,param,sent", STRAINS)
def test_a_species_goes_out_under_the_strain_the_service_files_it_under(
    name, param, sent
):
    """4932 found no gene in GO, UniProt ID mapping and GlyGen; 559292 finds them."""
    form = get_tool_class_lazy(CONFIGS[name]["type"]).run.species_forms[param]
    for species, taxid in zip(("yeast", 4896, "Escherichia coli"), sent):
        assert str(form.convert(species)[0]).split(":")[-1] == taxid


# What Dfam answers for taxa?name=Mus, =Gorilla%20gorilla, =Primates.
DFAM_TAXA = {
    "Mus": [(10088, "Mus <genus>"), (862507, "Mus <subgenus>"), (10108, "Mus abbotti")],
    "Gorilla%20gorilla": [(9593, "Gorilla gorilla")],
    "primates": [(9443, "Primates"), (976298, "Primates sp. BOLD:AAA0001")],
    "abbotti": [],
    "blorptail": [],
}


@pytest.mark.parametrize(
    "clade,sent",
    [
        ("Mus", "Mus"),  # 220 families; Dfam itself takes the genus
        ("Gorilla gorilla", "Gorilla%20gorilla"),  # Dfam refuses '+' for a space
        ("primates", "primates"),
        ("mouse", "10090"),
        ("40674", "40674"),
        ("blorptail", None),
        ("abbotti", None),
    ],
)
def test_dfam_takes_a_clade_of_any_rank_and_refuses_an_unknown_one(clade, sent):
    """Dfam ignores a clade it does not know and returns every family."""
    asked = []

    def send(_self, request, **_kwargs):
        path, query = request.url.split("?")
        asked.append((path.rsplit("/", 1)[1], query))
        if path.endswith("/taxa"):
            taxa = DFAM_TAXA[query.partition("=")[2]]
            return _response({"taxa": [{"id": i, "name": n} for i, n in taxa]})
        return _response({"total_count": 1, "results": [{"name": "B1_Mm"}]})

    with patch("requests.sessions.Session.send", send):
        result = _tool("Dfam_search_families").run({"clade": clade})
    if sent:
        assert asked[-1][0] == "families" and f"clade={sent}&" in asked[-1][1] + "&"
        assert result["status"] == "success"
    else:
        assert [path for path, _ in asked] == ["taxa"]
        assert result["status"] == "error" and clade in result["error"]


def test_a_value_that_is_no_name_is_left_to_the_checks_of_the_tool():
    result = _tool("WikiPathways_search").run({"query": "cancer", "organism": []})
    assert result["status"] == "error" and "organism" in result["error"]
    assert "species_note" not in result


def test_a_genus_and_a_list_of_ids_still_reach_the_service():
    from tooluniverse import species_forms as sf

    assert sf.SCIENTIFIC.convert("Drosophila") == ("Drosophila", None)
    form = get_tool_class_lazy(CONFIGS["jaspar_search_matrices"]["type"]).run
    assert form.species_forms["species"].convert("9606,10090")[0] == "9606,10090"


@pytest.mark.parametrize(
    "name,param,kept",
    [
        ("HAGR_AnAge_get_species", "species", "fly"),
        ("arrayexpress_search_experiments", "species", "yeast"),
        ("geo_search_datasets", "organism", "fruit fly"),
        ("SRA_search_experiments", "organism", "cattle"),
        ("NCBI_SRA_search_runs", "organism", "rat"),
        ("NCBI_search_nucleotide", "organism", "arabidopsis"),
    ],
)
def test_a_source_that_searches_common_names_gets_the_callers_word(name, param, kept):
    """'human' finds 18,510 ArrayExpress experiments, 'Homo sapiens' 4,253."""
    form = get_tool_class_lazy(CONFIGS[name]["type"]).run.species_forms[param]
    for word in ("human", "mouse", kept, "axolotl", "monkey"):
        assert form.convert(word) == (word, None)
    for same in ("homo_sapiens", 9606, "H. sapiens"):
        assert form.convert(same) == ("Homo sapiens", None)


def test_a_word_the_source_does_not_know_is_still_translated():
    """NCBI finds nothing for yeast[Organism] and BioStudies has no synonym of 'fly'."""
    from tooluniverse.arrayexpress_tool import _SPECIES_WORDS
    from tooluniverse.species_forms import ENTREZ

    assert ENTREZ.convert("yeast")[0] == "Saccharomyces cerevisiae"
    assert ENTREZ.convert(12345)[0] == "txid12345"
    assert _SPECIES_WORDS.convert("Fly")[0] == "Drosophila melanogaster"


ANAGE = [
    {"Common name": common, "Genus": genus, "Species": species}
    for common, genus, species in (
        ("Fat mouse", "Steatomys", "pratensis"),
        ("House mouse", "Mus", "musculus"),
        ("Blue-naped mousebird", "Urocolius", "macrourus"),
        ("Domestic dog", "Canis", "familiaris"),
        ("Domestic cattle", "Bos", "taurus"),
        ("Bronzed cowbird", "Molothrus", "aeneus"),
    )
]


@pytest.mark.parametrize(
    "asked,first,count,matched_by",
    [
        ("mouse", "House mouse", 3, "common_name"),
        ("cow", "Domestic cattle", 2, "common_name"),
        ("dog", "Domestic dog", 1, "common_name"),
        ("Mus musculus", "House mouse", 1, "binomial"),
        (10090, "House mouse", 1, "binomial"),
        (9615, "Domestic dog", 1, "binomial"),
        ("Canis lupus familiaris", "Domestic dog", 1, "binomial"),
    ],
)
def test_anage_lists_every_match_with_the_usual_species_first(
    asked, first, count, matched_by
):
    """'mouse' names 104 animals in AnAge; Mus musculus is the one usually meant."""
    with patch("tooluniverse.hagr_tool._load_dataset", return_value=ANAGE):
        result = _tool("HAGR_AnAge_get_species").run({"species": asked})
    assert result["records"][0]["Common name"] == first
    assert (result["match_count"], result["matched_by"]) == (count, matched_by)
    assert ("usually means" in result.get("note", "")) == (count > 1)


@pytest.mark.parametrize(
    "name,param,word",
    [
        ("SCXA_list_experiments", "species", "drosophila"),
        ("GxA_list_experiments", "species", "drosophila"),
        ("MassIVE_search_datasets", "species", "Macaca"),
    ],
)
def test_a_source_that_matches_part_of_a_name_gets_any_word(name, param, word):
    """These found the genus's records before the species table existed."""
    form = get_tool_class_lazy(CONFIGS[name]["type"]).run.species_forms[param]
    assert form.convert(word) == (word, None)


def test_the_dog_is_spelt_as_each_service_files_it():
    """SABIO-RK has 141 kinetic laws of Canis familiaris, none of C. lupus f."""
    for name, param, sent in (
        ("WikiPathways_search", "organism", "Canis familiaris"),
        ("WikiPathways_find_pathways_by_gene", "species", "Canis familiaris"),
        ("ReactomeContent_search", "species", "Canis familiaris"),
        ("SABIO_RK_search_reactions", "organism", "Canis familiaris"),
        ("RCSBAdvSearch_search_structures", "organism", "Canis lupus familiaris"),
    ):
        form = get_tool_class_lazy(CONFIGS[name]["type"]).run.species_forms[param]
        for asked in ("dog", "Canis familiaris", "Canis lupus familiaris", 9615):
            assert form.convert(asked) == (sent, None), name


def test_reactome_lists_the_pathways_of_a_species_given_by_name():
    """Reactome has 26 top pathways of Plasmodium falciparum."""
    top = [{"stId": "R-PFA-9612973", "displayName": "Autophagy"}]
    with patch("requests.sessions.Session.request", return_value=_response(top)) as get:
        result = _tool("Reactome_list_top_pathways").run(
            {"species": "Plasmodium falciparum"}
        )
    assert "Plasmodium falciparum" in str(get.call_args)
    assert result["status"] == "success" and result["data"][0]["stId"] == top[0]["stId"]


# Hits per species that Reactome counts for 'infection' among pathways.
SARS2 = "Severe acute respiratory syndrome coronavirus 2"
FACET = {
    "speciesFacet": {
        "available": [
            {"name": "Homo sapiens", "count": 232},
            {"name": "Human immunodeficiency virus 1", "count": 51},
            {"name": SARS2, "count": 26},
            {"name": "Escherichia coli", "count": 6},
        ]
    }
}


def _search_reactome(name, arguments, facet=FACET):
    """Reactome filters by a species that has hits and drops any other. It labels
    the pathways of a microbe only 'Homo sapiens'."""
    hits = {one["name"] for one in FACET["speciesFacet"]["available"]}
    asked = []

    def request(_self, url, params=None, **_kwargs):
        asked.append((url.rsplit("/", 1)[1], params.get("species")))
        if url.endswith("facet_query"):
            if facet is None:
                raise requests.exceptions.ReadTimeout("slow")
            return _response(facet)
        kept = params["species"] in hits
        names = ["Homo sapiens"] if kept else ["Homo sapiens", "Bos taurus"]
        entries = [{"stId": n, "name": "Infection", "species": [n]} for n in names]
        group = {"typeName": "Pathway", "entries": entries, "entriesCount": 26}
        return _response({"results": [group], "numberOfMatches": 26 if kept else 2553})

    with patch("requests.sessions.Session.request", request):
        result = _tool(name).run({"query": "infection", **arguments})
    return result, asked


@pytest.mark.parametrize(
    "name", ["ReactomeContent_search", "ReactomeInteractors_search_entity"]
)
@pytest.mark.parametrize(
    "species,sent",
    [
        (SARS2, [SARS2]),
        ("E. coli", ["Escherichia coli"]),
        (
            "human immunodeficiency virus 1",
            ["human immunodeficiency virus 1", "Human immunodeficiency virus 1"],
        ),
    ],
)
def test_reactome_finds_the_pathways_of_a_microbe(name, species, sent):
    result, asked = _search_reactome(name, {"species": species})
    assert result["status"] == "success" and "species_note" not in result["metadata"]
    assert [s for path, s in asked if path == "query"] == sent
    assert "Bos taurus" not in json.dumps(result)


@pytest.mark.parametrize(
    "name", ["ReactomeContent_search", "ReactomeInteractors_search_entity"]
)
def test_reactome_does_not_pass_off_other_entries_as_the_species(name):
    """Reactome drops a species without a hit and answers for all."""
    result, _ = _search_reactome(name, {"species": "maize"})
    assert result["status"] == "error"
    assert "'Zea mays'" in result["error"] and SARS2 in result["error"]


def test_reactome_is_asked_once_when_the_labels_show_the_species():
    for arguments in ({"species": "human"}, {}):
        result, asked = _search_reactome("ReactomeContent_search", arguments)
        assert result["status"] == "success"
        assert asked == [("query", "Homo sapiens")]


def test_reactome_failing_to_count_is_not_an_unknown_species():
    result, _ = _search_reactome(
        "ReactomeContent_search", {"species": SARS2}, facet=None
    )
    assert result["status"] == "success"
    assert "did not answer" in result["metadata"]["species_note"]


def test_snpense_says_that_it_answers_for_human():
    body = {"result": [{"rs_id": "rs11540652", "gene_names": ["TP53"]}]}
    for organism, noted in (("human", False), ("mouse", True)):
        with patch("requests.sessions.Session.request", return_value=_response(body)):
            result = _tool("gProfiler_annotate_snps").run(
                {"snp_list": "rs11540652", "organism": organism}
            )
        assert ("species_note" in result["metadata"]) is noted
