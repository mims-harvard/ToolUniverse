"""A species may be given as common name, scientific name or NCBI taxon id."""

import json
import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest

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
    "name,param,others,sent",
    # The other three also look a word up themselves.
    [
        s
        for s in SENT
        if s[0]
        not in ("Dfam_search_families", "MassIVE_search_datasets", "SCXA_search_gene")
    ],
)
def test_an_unknown_species_is_an_error_that_names_the_forms(name, param, others, sent):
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


def test_nothing_found_for_a_name_outside_the_table_says_it_was_not_checked():
    from tooluniverse.species_forms import SCIENTIFIC, species_params

    class T:
        @species_params(species=SCIENTIFIC)
        def run(self, arguments):
            return {"status": "success", "data": [], "metadata": {"total": 0}}

    assert (
        "Equus asinsu"
        in T().run({"species": "Equus asinsu"})["metadata"]["species_note"]
    )
    assert "species_note" not in T().run({"species": "human"})["metadata"]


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


def test_dfam_takes_a_clade_of_any_rank_and_refuses_an_unknown_one():
    """Dfam ignores a clade it does not know and returns every family."""
    asked = []

    def get(url, params=None, **_kwargs):
        asked.append((url.rsplit("/", 1)[1], params))
        taxa = [{"id": 9443, "name": "Primates"}, {"id": 1, "name": "Primates sp."}]
        body = {"taxa": taxa} if url.endswith("/taxa") else {"results": []}
        return _response(body)

    with patch("tooluniverse.dfam_tool.requests.get", side_effect=get):
        _tool("Dfam_search_families").run({"clade": "primates"})
        assert asked[-1][0] == "families" and asked[-1][1]["clade"] == "9443"
        refused = _tool("Dfam_search_families").run({"clade": "blorptail"})
    assert refused["status"] == "error" and "blorptail" in refused["error"]
    assert asked[-1][0] == "taxa"


def test_a_genus_and_a_list_of_ids_still_reach_the_service():
    from tooluniverse import species_forms as sf

    assert sf.SCIENTIFIC.convert("Drosophila") == ("Drosophila", None)
    assert sf.SCIENTIFIC.convert("drosofila")[1]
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


@pytest.mark.parametrize("species,status", [("human", "success"), ("maize", "error")])
def test_reactome_does_not_pass_off_human_entries_as_another_species(species, status):
    """Reactome ignores a species it does not hold and answers for all."""
    entry = {"stId": "R-HSA-109581", "name": "Apoptosis", "species": ["Homo sapiens"]}
    body = {"results": [{"typeName": "Pathway", "entries": [entry]}]}
    with patch("requests.sessions.Session.request", return_value=_response(body)):
        result = _tool("ReactomeContent_search").run(
            {"query": "apoptosis", "species": species}
        )
    assert result["status"] == status
