"""A species given to a tool must narrow the answer, or the answer must say so.

The services below ignore a species they do not hold, or join it with OR, and
answer with the records of others. The answers here are cut from live ones.
"""

import io
import json
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
import requests

import tooluniverse
from tooluniverse.tool_registry import get_tool_class_lazy

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"


def _run(config_file, name, arguments, answer):
    """Run a tool whose requests are answered by ``answer(url, params)``.

    Returns the result and the requests that were sent.
    """
    configs = json.loads((DATA / config_file).read_text())
    config = next(one for one in configs if one["name"] == name)
    sent = []

    def request(_self, *args, **kwargs):
        url = kwargs["url"] if "url" in kwargs else args[1]
        params = kwargs.get("json") or kwargs.get("params") or {}
        sent.append((url, params))
        body = answer(url, params)
        text = body if isinstance(body, str) else json.dumps(body)
        response = MagicMock(status_code=200, text=text, url=url)
        response.headers = {"content-type": "application/json"}
        response.json.side_effect = lambda: json.loads(text)
        return response

    with patch("requests.sessions.Session.request", request):
        result = get_tool_class_lazy(config["type"])(config).run(arguments)
    return result, sent


# --- ArrayExpress -----------------------------------------------------------


def _arrayexpress(arguments, hits):
    def answer(_url, params):
        found = [{"accession": a} for a in hits.get(params.get("query"), [])]
        return {"hits": found, "totalHits": len(found), "isTotalHitsExact": True}

    return _run(
        "arrayexpress_tools.json", "arrayexpress_search_experiments", arguments, answer
    )


@pytest.mark.parametrize("species", ["mouse", "Mus musculus", 10090])
def test_arrayexpress_filters_by_the_organism(species):
    """'glioma mouse' found every glioma study and every mouse study."""
    query = '(glioma) AND ((organism:"Mus musculus"))'
    result, sent = _arrayexpress(
        {"keywords": "glioma", "species": species}, {query: ["E-GEOD-11420"]}
    )
    assert [params["query"] for _, params in sent] == [query]
    assert result["data"]["totalHits"] == 1 and "species_note" not in result


def test_arrayexpress_asks_for_everything_that_is_given():
    _, sent = _arrayexpress(
        {"keywords": "brain", "species": "dog", "array": "Illumina HiSeq"}, {}
    )
    assert [params["query"] for _, params in sent] == [
        '(brain) AND ((organism:"Canis lupus familiaris" OR '
        'organism:"Canis familiaris" OR organism:"[Canis] familiaris")) '
        'AND (("Illumina" AND "HiSeq"))'
    ]


def test_arrayexpress_without_a_filter_lists_everything():
    """The query '*' finds nothing there."""
    _, sent = _arrayexpress({}, {})
    assert "query" not in sent[0][1]


def test_arrayexpress_says_when_a_species_was_only_a_word():
    word = '(limb) AND (("axolotl"))'
    result, sent = _arrayexpress(
        {"keywords": "limb", "species": "axolotl"}, {word: ["E-GEOD-37198"]}
    )
    assert [params["query"] for _, params in sent if "query" in params] == [
        '(limb) AND ((organism:"axolotl"))',
        word,
    ]
    assert result["count"] == 1 and "'axolotl'" in result["species_note"]


# BioStudies keeps the organism name each study was submitted under, and expands
# no synonym of its own, so a species renamed since is filed under both names.
# Measured in the arrayexpress collection on 2026-12-27: Candida auris 15 beside
# Candidozyma auris 1 and [Candida] auris 2, Clostridium difficile 18 and
# [Clostridium] difficile 21 beside Clostridioides difficile 8, Spermophilus
# tridecemlineatus 2 beside Ictidomys tridecemlineatus 0, Mycobacterium
# abscessus 4 beside Mycobacteroides abscessus 0.
ENA_TAXA = {
    "Candidozyma auris": [
        {
            "taxId": "498019",
            "scientificName": "Candidozyma auris",
            "otherNames": [
                "Candida auris Satoh & Makimura, 2009:synonym",
                "Candida auris:synonym",
                "Candida sp. KM-143:includes",
            ],
        }
    ],
    "Mycobacteroides abscessus": [
        {
            "taxId": "36809",
            "scientificName": "Mycobacteroides abscessus",
            "otherNames": [
                "Mycobacterium abscessus:synonym",
                # Another species' name, kept by NCBI for the nomenclature.
                "Mycobacterium chelonei subsp. abscessus:synonym",
                '"Mycobacterium chelonei" (sic) Bergey et al. 1923:synonym',
            ],
        }
    ],
    "Homo sapiens": [{"taxId": "9606", "scientificName": "Homo sapiens"}],
}


# Every spelling the organism filter asks for: the name given, its bracketed
# form (it may itself be the former name), then each former name and its own.
CANDIDOZYMA = (
    '(organism:"Candidozyma auris" OR organism:"[Candidozyma] auris" '
    'OR organism:"Candida auris" OR organism:"[Candida] auris")'
)


def _renamed(species, hits, taxonomy=ENA_TAXA):
    def answer(url, params):
        if "/ena/taxonomy/" in url:
            name = urllib.parse.unquote(url.rsplit("/", 1)[1])
            return taxonomy.get(name, [])
        found = [{"accession": a} for a in hits.get(params.get("query"), [])]
        return {"hits": found, "totalHits": len(found), "isTotalHitsExact": True}

    return _run(
        "arrayexpress_tools.json",
        "arrayexpress_search_experiments",
        {"species": species},
        answer,
    )


def test_arrayexpress_asks_under_the_former_name_of_a_renamed_species():
    """Only one of the 18 studies of Candidozyma auris carries the new name."""
    result, sent = _renamed("Candidozyma auris", {CANDIDOZYMA: ["E-MTAB-16901"] * 18})
    assert [params["query"] for _, params in sent if "query" in params] == [CANDIDOZYMA]
    assert result["data"]["totalHits"] == 18


def test_arrayexpress_says_the_filter_may_be_short_even_with_studies_in_hand():
    """A species outside our table is never answered silently."""
    result, _ = _renamed("Candidozyma auris", {CANDIDOZYMA: ["E-MTAB-16901"]})
    assert result["count"] == 1
    note = result["species_note"]
    assert "'Candida auris'" in note and "renamed" in note


def test_arrayexpress_leaves_out_a_former_name_of_another_species():
    """'Mycobacterium chelonei' shares the history, not the species."""
    _, sent = _renamed("Mycobacteroides abscessus", {})
    query = next(params["query"] for _, params in sent if "query" in params)
    assert query == (
        '(organism:"Mycobacteroides abscessus" '
        'OR organism:"[Mycobacteroides] abscessus" '
        'OR organism:"Mycobacterium abscessus" '
        'OR organism:"[Mycobacterium] abscessus")'
    )


def test_arrayexpress_does_not_ask_taxonomy_about_a_species_of_its_own_table():
    """Human, mouse and rat cost one request, as before."""
    _, sent = _renamed("human", {'(organism:"Homo sapiens")': ["E-MTAB-1"]})
    assert [url for url, _ in sent if "/ena/taxonomy/" in url] == []


def test_arrayexpress_says_when_the_taxonomy_service_did_not_answer():
    def answer(url, params):
        if "/ena/taxonomy/" in url:
            raise requests.exceptions.ConnectionError("name or service not known")
        return {
            "hits": [{"accession": "E-MTAB-16901"}],
            "totalHits": 1,
            "isTotalHitsExact": True,
        }

    result, _ = _run(
        "arrayexpress_tools.json",
        "arrayexpress_search_experiments",
        {"species": "Candidozyma auris"},
        answer,
    )
    assert result["count"] == 1
    assert "did not answer" in result["species_note"]


# --- Pathway Commons --------------------------------------------------------

# What the graph service returns for any organism, also for one that is none.
UNFILED = ["ACD\tin-complex-with\tDKC1", "ABL1\tin-complex-with\tRB1"]
FILED = {
    "9606": ["CDK2\tinteracts-with\tCCNA2"],
    "10090": ["SMARCA4\tinteracts-with\tSMARCC1"],
}


@pytest.mark.parametrize(
    "name,arguments,count",
    [
        ("PathwayCommons_get_neighborhood", {"gene": "CDK2"}, "total_interactions"),
        ("PathwayCommons_paths_between", {"genes": ["CDK2", "TP53"]}, "total_edges"),
    ],
)
@pytest.mark.parametrize(
    "organism,kept,left_out", [("mouse", 1, 2), ("fly", 0, 2), ("human", 3, None)]
)
def test_pathway_commons_returns_what_is_filed_under_the_organism(
    name, arguments, count, organism, kept, left_out
):
    header = "PARTICIPANT_A\tINTERACTION_TYPE\tPARTICIPANT_B"

    def answer(_url, params):
        rows = UNFILED + FILED.get(params["organism"], [])
        return "\n".join([header, *rows] if params["format"] == "TXT" else rows)

    result, sent = _run(
        "pathwaycommons_tools.json", name, {**arguments, "organism": organism}, answer
    )
    metadata = result["metadata"]
    assert metadata[count] == kept
    assert metadata.get("interactions_without_organism") == left_out
    assert ("organism_note" in metadata) is bool(left_out)
    assert len(sent) == (1 if organism == "human" else 2)


# --- g:Profiler -------------------------------------------------------------


def _orthologs(target):
    def answer(url, params):
        if url.endswith("organisms_list/"):
            return [{"id": "hsapiens"}, {"id": "mmusculus"}, {"id": "scerevisiae"}]
        ids = {"mmusculus": "ENSMUSG00000059552"}
        return {
            "result": [
                {"incoming": "TP53", "ortholog_ensg": ids.get(params["target"], "N/A")},
                {"incoming": "NOTAGENE1", "ortholog_ensg": "N/A"},
            ]
        }

    return _run(
        "gprofiler_tools.json",
        "gProfiler_find_orthologs",
        {"gene_list": "TP53,NOTAGENE1", "target_organism": target},
        answer,
    )


def test_gprofiler_refuses_a_target_it_does_not_have():
    result, _ = _orthologs("blorptail")
    assert result["status"] == "error" and "'blorptail'" in result["error"]


@pytest.mark.parametrize(
    "target,missing,requests",
    [("mouse", ["NOTAGENE1"], 1), ("yeast", ["TP53", "NOTAGENE1"], 2)],
)
def test_gprofiler_names_the_genes_without_an_ortholog(target, missing, requests):
    result, sent = _orthologs(target)
    assert result["status"] == "success" and len(sent) == requests
    assert result["metadata"]["genes_without_ortholog"] == missing


# --- the same in other sources ----------------------------------------------


@pytest.mark.parametrize("clade,refused", [("99999999", True), ("40674", False)])
def test_dfam_refuses_a_taxon_id_it_does_not_know(clade, refused):
    """Dfam drops it and returns all 30,646 families."""

    def answer(url, _params):
        if url.endswith("/taxa/99999999"):
            return {"error": "... on string 'Taxon Not Found'", "code": 405}
        if "/taxa/" in url:
            return {"id": 40674, "name": "Mammalia", "code": 200}
        return {"total_count": 30646, "results": [{"accession": "DF000000001"}]}

    result, _ = _run(
        "dfam_tools.json", "Dfam_search_families", {"clade": clade}, answer
    )
    assert (result["status"] == "error") is refused


@pytest.mark.parametrize(
    "species,status", [("human", "success"), ("mouse", "success"), ("maize", "error")]
)
def test_reactome_refuses_a_species_it_does_not_hold(species, status):
    """It dropped 4577 and gave the human pathways of the entity."""

    def answer(url, _params):
        if url.endswith("/species/all"):
            return [{"displayName": "Mus musculus", "taxId": "10090"}]
        return [{"stId": "R-HSA-1660499", "speciesName": "Homo sapiens"}]

    result, _ = _run(
        "reactome_interactors_tools.json",
        "ReactomeInteractors_get_entity_pathways",
        {"entity_id": "R-HSA-199420", "species": species},
        answer,
    )
    assert result["status"] == status


def test_signor_failing_on_an_organism_is_not_six_interactions():
    page = (
        "<br />\n<b>Fatal error</b>:  Uncaught TypeError: pg_fetch_all()\n"
        "Stack trace:\n#0 getData.php(419): pg_fetch_all()\n#1 {main}\n  thrown in"
    )
    result, _ = _run(
        "signor_tools.json",
        "SIGNOR_get_interactions",
        {"entity_id": "P04637", "organism": "dog"},
        lambda _url, _params: page,
    )
    assert result["status"] == "error" and "9615" in result["error"]


@pytest.mark.parametrize("target,status", [("yeast", "success"), (99999999, "error")])
def test_panther_gives_no_mapping_without_a_target_gene(target, status):
    """A gene without an ortholog, and any gene of an unknown target, is its id."""

    def answer(url, _params):
        if url.endswith("supportedgenomes"):
            genomes = [{"taxon_id": 9606}, {"taxon_id": 559292}]
            return {"search": {"output": {"genomes": {"genome": genomes}}}}
        return {"search": {"mapping": {"mapped": {"id": "P04637"}}}}

    result, _ = _run(
        "panther_tools.json",
        "PANTHER_ortholog",
        {"gene_id": "P04637", "target_organism": target},
        answer,
    )
    assert result["status"] == status
    if status == "success":
        assert result["data"]["total_mappings"] == 0 and not result["data"]["mapping"]


@pytest.mark.parametrize(
    "name,arguments",
    [
        ("PANTHER_gene_info", {"gene_id": "P04637"}),
        ("PANTHER_ortholog", {"gene_id": "P04637"}),
        ("PANTHER_enrichment", {"gene_list": "TP53,BRCA1"}),
    ],
)
def test_panther_refusing_an_organism_is_an_error(name, arguments):
    refusal = "Parameter organism is invalid.  Only supported taxon ids are valid"
    result, _ = _run(
        "panther_tools.json",
        name,
        {**arguments, "organism": 99999999},
        lambda _url, _params: {"search": {"error": refusal}},
    )
    assert result["status"] == "error" and refusal in result["error"]


# MSigDB keeps human and mouse sets apart and answers HTTP 400 for any other name.
MSIGDB = {
    "human/HALLMARK_APOPTOSIS": ["ADD1", "AIFM3"],
    "mouse/HALLMARK_APOPTOSIS": ["Add1", "Aifm3"],
    "mouse/TABULA_MURIS_SENIS_AGEING": ["Apoe"],
}


@pytest.mark.parametrize(
    "name,arguments,genes",
    [
        ("MSigDB_get_geneset", {"geneSetName": "HALLMARK_APOPTOSIS"}, "ADD1"),
        (
            "MSigDB_get_geneset",
            {"geneSetName": "HALLMARK_APOPTOSIS", "species": "mouse"},
            "Add1",
        ),
        (
            "MSigDB_get_hallmark_geneset",
            {"pathway_name": "APOPTOSIS", "species": "Mus musculus"},
            "Add1",
        ),
        ("MSigDB_get_geneset", {"geneSetName": "TABULA_MURIS_SENIS_AGEING"}, "Apoe"),
        (
            "MSigDB_get_gene_set_members",
            {"gene_set_name": "TABULA_MURIS_SENIS_AGEING"},
            "Apoe",
        ),
        ("MSigDB_get_geneset", {"geneSetName": "NOPE"}, None),
    ],
)
def test_msigdb_gives_the_set_of_the_species(name, arguments, genes):
    """species="mouse" gave the human set, and "auto" never reached the mouse."""

    def urlopen(request, timeout=None):
        address = urllib.parse.urlparse(request.full_url)
        species = address.path.split("/msigdb/")[1].split("/")[0]
        wanted = urllib.parse.parse_qs(address.query)["geneSetName"][0]
        symbols = MSIGDB.get(f"{species}/{wanted}")
        if symbols is None:
            raise urllib.error.HTTPError(request.full_url, 400, "", {}, None)
        return io.BytesIO(json.dumps({wanted: {"geneSymbols": symbols}}).encode())

    def answer(url, _params):
        return json.loads(urlopen(urllib.request.Request(url)).read())

    with patch("urllib.request.urlopen", urlopen):
        result, _ = _run("msigdb_tools.json", name, arguments, answer)
    if genes is None:
        assert result["status"] == "error" and "NOPE" in result["error"]
    else:
        assert result["status"] == "success" and f'"{genes}"' in json.dumps(result)


@pytest.mark.parametrize(
    "species,found",
    [
        ("tropicalis", ["Xenopus tropicalis"]),
        (8355, ["Xenopus laevis"]),
        ("", ["Xenopus tropicalis", "Xenopus laevis"]),
        # Xenbase holds the two frogs and nothing else, so naming the genus or
        # asking for both is asking for no filter. These worked before #1486.
        ("both", ["Xenopus tropicalis", "Xenopus laevis"]),
        ("all", ["Xenopus tropicalis", "Xenopus laevis"]),
        ("Xenopus", ["Xenopus tropicalis", "Xenopus laevis"]),
        ("Xenopus sp.", ["Xenopus tropicalis", "Xenopus laevis"]),
        ("frog", ["Xenopus tropicalis", "Xenopus laevis"]),
        ("frogs", ["Xenopus tropicalis", "Xenopus laevis"]),
        ("mouse", None),
    ],
)
def test_xenbase_refuses_a_species_it_does_not_hold(species, found):
    """It returned both frogs for "mouse"."""
    rows = [
        {"category": "gene_search_result", "curie": f"Xenbase:{n}", "species": name}
        for n, name in enumerate(["Xenopus tropicalis", "Xenopus laevis"])
    ]
    result, _ = _run(
        "xenbase_tools.json",
        "Xenbase_search_genes",
        {"query": "pax6", "species": species},
        lambda _url, _params: {"results": rows, "total": 2},
    )
    assert [row["species"] for row in result.get("data") or []] == (found or [])
    assert (result["status"] == "error") is (found is None)


def test_omicsdi_leaves_out_what_names_no_organism():
    """A data set without an organism passes any clause on it: 11,170 of the
    11,578 that 'Alzheimer AND TAXONOMY:"10090"' finds."""
    result, sent = _run(
        "omicsdi_tools.json",
        "OmicsDI_search_datasets",
        {"query": "Alzheimer", "organism": "mouse"},
        lambda _url, _params: {"count": 408, "datasets": [], "facets": []},
    )
    assert result["status"] == "success"
    assert sent[0][1]["query"] == (
        '(Alzheimer AND TAXONOMY:"10090") NOT (Alzheimer AND TAXONOMY:"99999999")'
    )
