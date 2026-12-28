"""A caller's value reaches the service whole, whatever characters it holds.

The values are real names. Each case records the address a tool asks for and
reads the value back the way a server does, so nothing goes to the network.
"""

import json
from pathlib import Path
from urllib.parse import unquote, unquote_plus, urlsplit

import pytest
import requests

import tooluniverse
from tooluniverse.http_utils import quote_value
from tooluniverse.tool_registry import get_tool_class_lazy

DATA = Path(tooluniverse.__file__).parent / "data"
SICI_DOI = "10.1002/(SICI)1521-3773(19990903)38:17<2494::AID-ANIE2494>3.0.CO;2-#"

# (config file, tool, arguments, the address decoded up to and after the value)
IN_PATH = [
    ("chembl_tools", "ChEMBL_search_similarity", {"smiles": "N#Cc1ccccc1", "threshold": 90}, "/similarity/N#Cc1ccccc1/90"),
    ("chembl_tools", "ChEMBL_search_similarity", {"smiles": "C%10CC%10", "threshold": 90}, "/similarity/C%10CC%10/90"),
    ("bridgedb_tools", "BridgeDb_xrefs", {"operation": "xrefs", "identifier": "AFFX-HUMISGF3A/M97935_MA_at", "source": "X"}, "/xrefs/X/AFFX-HUMISGF3A/M97935_MA_at"),
    ("bridgedb_tools", "BridgeDb_attributes", {"operation": "attributes", "identifier": "a#1", "source": "X"}, "/attributes/X/a#1"),
    ("bridgedb_tools", "BridgeDb_search", {"operation": "search", "query": "who?"}, "/search/who?"),
    ("doaj_tools", "DOAJ_search_articles", {"query": "What is asthma? A review"}, "/articles/What is asthma\\? A review"),
    ("ebi_taxonomy_tools", "EBITaxonomy_get_by_scientific_name", {"scientific_name": "Bacillus sp. #5"}, "/scientific-name/Bacillus sp. #5"),
    ("ebi_taxonomy_tools", "EBITaxonomy_search_by_name", {"name": "Bacillus sp. #5"}, "/any-name/Bacillus sp. #5"),
    ("ebi_taxonomy_tools", "EBITaxonomy_suggest", {"query": "Bacillus sp. #5"}, "/suggest-for-search/Bacillus sp. #5"),
    ("openalex_tools", "openalex_get_work_by_doi", {"doi": SICI_DOI}, f"/works/https://doi.org/{SICI_DOI}"),
    ("bioregistry_tools", "Bioregistry_resolve_reference", {"prefix": "doi", "identifier": SICI_DOI}, f"/reference/doi:{SICI_DOI}"),
    ("mutalyzer_tools", "Mutalyzer_parse_hgvs", {"variant": "NM_000059.4:c.(?_-1)_(67+1_68-1)del"}, "/description_to_model/NM_000059.4:c.(?_-1)_(67+1_68-1)del"),
    ("mutalyzer_tools", "Mutalyzer_normalize_variant", {"variant": "NM_000059.4:c.(?_-1)_67del"}, "/normalize/NM_000059.4:c.(?_-1)_67del"),
]  # fmt: skip
IN_QUERY = [
    ("brenda_tools", "BRENDA_get_enzyme_kinetics", {"operation": "get_enzyme_kinetics", "enzyme_name": "Na+/K+-ATPase"}, "protein_name:Na+/K+-ATPase AND ec:*"),
    ("bvbrc_tools", "BVBRC_search_taxonomy", {"keyword": "Salmonella & Shigella"}, "keyword(Salmonella & Shigella)"),
    ("faers_analytics_tools", "FAERS_filter_serious_events", {"drug_name": "HEAD & SHOULDERS"}, 'medicinalproduct:"HEAD & SHOULDERS"'),
    ("faers_analytics_tools", "FAERS_stratify_by_demographics", {"drug_name": "ASPIRIN", "adverse_event": "A & B"}, ':"A & B"'),
    ("interpro_tools", "InterPro_search_domains", {"query": "SPRY & SOCS"}, "SPRY & SOCS"),
    ("medlineplus_tools", "MedlinePlus_search_topics_by_keyword", {"term": "Hepatitis A & B", "db": "healthTopics"}, "Hepatitis A & B"),
    ("pride_tools", "PRIDE_search_proteomics", {"query": "T cells & B cells"}, "T cells & B cells"),
    ("proteomicsdb_tools", "ProteomicsDB_search_proteins", {"operation": "search_proteins", "query": "Na+/K+"}, "'Na+/K+'"),
    ("remap_tools", "ReMap_get_transcription_factor_binding", {"gene_name": "trx", "cell_type": "CME-W1-Cl.8+"}, "CME-W1-Cl.8+"),
    ("ucsc_genome_tools", "UCSC_search", {"search_term": "NM_000059.4:c.475+1G>A"}, "NM_000059.4:c.475+1G>A"),
]  # fmt: skip


@pytest.fixture
def asked(monkeypatch):
    """The addresses asked for; every request is refused."""
    seen = []

    def refuse(self, request, **kwargs):
        seen.append(request.url)
        raise requests.exceptions.InvalidURL("offline")

    monkeypatch.setattr(requests.adapters.HTTPAdapter, "send", refuse)
    return seen


def _run(config, name, arguments):
    tools = json.loads((DATA / f"{config}.json").read_text())
    tool = next(t for t in tools if t["name"] == name)
    get_tool_class_lazy(tool["type"])(tool).run(dict(arguments))


def _ids(cases):
    return [f"{name}-{i}" for i, (_, name, _, _) in enumerate(cases)]


@pytest.mark.parametrize("config,name,arguments,wanted", IN_PATH, ids=_ids(IN_PATH))
def test_the_path_carries_the_whole_value(asked, config, name, arguments, wanted):
    _run(config, name, arguments)
    parts = urlsplit(asked[0])
    assert wanted in unquote(parts.path)
    assert not parts.fragment


@pytest.mark.parametrize("config,name,arguments,wanted", IN_QUERY, ids=_ids(IN_QUERY))
def test_the_query_carries_the_whole_value(asked, config, name, arguments, wanted):
    _run(config, name, arguments)
    parts = urlsplit(asked[0])
    assert any(wanted in unquote_plus(p) for p in parts.query.split("&"))
    assert not parts.fragment


def test_bridgedb_gets_a_slash_as_part_of_the_identifier(asked):
    _run(*IN_PATH[2][:3])
    assert asked[0].endswith("/AFFX-HUMISGF3A%2FM97935_MA_at")


@pytest.mark.parametrize(
    "value",
    ["BRCA1", "P04637", "type 2 diabetes", "HLA-A*02:01", "NM_000059.4:c.68-7T>A",
     "10.1038/nbt1156", "C/C=C/C(=O)O", "naïve", "3'(2'),5'-x", "a,b;c=d@e~f[g]", 9606],
)  # fmt: skip
def test_an_ordinary_value_is_left_as_it_is(value):
    assert quote_value(value) == str(value)


@pytest.mark.parametrize(
    "value,quoted",
    [
        ("0.9%", "0.9%25"),
        ("50% w/w", "50%25 w/w"),
        ("C%10CC%10", "C%2510CC%2510"),  # SMILES ring closure, not an escape
        ("C%10CC%23C%10", "C%2510CC%2523C%2510"),
        ("N%23Cc1ccccc1", "N%23Cc1ccccc1"),  # escaped by the caller
        ("HIV%2FAIDS", "HIV%2FAIDS"),
        ("na%C3%AFve", "na%C3%AFve"),
    ],
)
def test_a_percent_sign_is_quoted_once(value, quoted):
    assert quote_value(value) == quoted


def test_the_slash_is_quoted_on_request():
    assert quote_value("a/b?c", slash=True) == "a%2Fb%3Fc"
