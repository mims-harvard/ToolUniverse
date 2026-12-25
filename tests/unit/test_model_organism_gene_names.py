"""Model organism tools take the gene name a person writes.

IMPC answered "0 phenotypes" for PCSK9 (mouse writes Pcsk9: 28 calls), and the
ZFIN, FlyBase, MGI and Alliance tools answered a symbol with "HTTP error: 400".
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.alliance_genome_tool import AllianceGenomeTool
from tooluniverse.impc_tool import IMPCTool

pytestmark = pytest.mark.unit


def _json(payload):
    reply = MagicMock(status_code=200)
    reply.json.return_value = payload
    return reply


def _impc(genes, calls):
    """Solr with these gene records and phenotype calls per MGI id."""

    def get(url, params=None, **_):
        query = params["q"]
        if "/gene/" in url:
            docs = [g for key, g in genes.items() if f'"{key}"' in query]
        else:
            docs = [c for key, rows in calls.items() if key in query for c in rows]
        return _json({"response": {"docs": docs, "numFound": len(docs)}})

    return patch("tooluniverse.impc_tool.requests.get", side_effect=get)


PCSK9 = {
    "marker_symbol": "Pcsk9",
    "mgi_accession_id": "MGI:2140260",
    "phenotype_status": "Phenotyping data available",
}
CALL = {"marker_symbol": "Pcsk9", "mp_term_id": "MP:1", "mp_term_name": "x"}


@pytest.mark.parametrize(
    "operation,total",
    [
        ("get_phenotypes_by_gene", "total_phenotype_calls"),
        ("get_gene_phenotype_hits", "total_results"),
    ],
)
def test_impc_answers_for_the_mouse_gene_of_a_human_symbol(operation, total):
    tool = IMPCTool({"name": "t", "fields": {"operation": operation}})
    with _impc({"PCSK9": PCSK9}, {"MGI:2140260": [CALL]}):
        result = tool.run({"gene_symbol": "PCSK9"})
    assert result["data"][total] == 1
    assert result["data"]["gene_symbol"] == "Pcsk9"
    assert result["matched_gene"] == "PCSK9 -> mouse Pcsk9 (MGI:2140260)"


def test_impc_tells_an_unknown_symbol_from_a_gene_without_findings():
    tool = IMPCTool({"name": "t", "fields": {"operation": "get_phenotypes_by_gene"}})
    with _impc({"Pcsk9": PCSK9}, {}):
        known = tool.run({"gene_symbol": "Pcsk9"})
        unknown = tool.run({"gene_symbol": "Nosuch1"})
    assert "Phenotyping data available" in known["message"]
    assert "no single mouse gene called 'Nosuch1'" in unknown["message"]


@pytest.mark.parametrize(
    "operation",
    ["get_phenotypes_by_gene", "get_gene_phenotype_hits", "get_gene_summary"],
)
def test_a_failed_gene_lookup_is_not_an_unknown_gene(operation):
    """The search answers "nothing", then the lookup of the mouse gene fails."""
    tool = IMPCTool({"name": "t", "fields": {"operation": operation}})
    empty = {"status": "success", "response": {"docs": [], "numFound": 0}}
    down = {"status": "error", "error": "IMPC API returned HTTP 503"}
    with patch.object(tool, "_solr_query", side_effect=[empty, down]):
        result = tool.run({"gene_symbol": "PCSK9"})
    assert result["status"] == "error"
    assert "503" in result["error"]


def test_impc_summary_of_a_human_symbol():
    tool = IMPCTool({"name": "t", "fields": {"operation": "get_gene_summary"}})

    def get(url, params=None, **_):
        docs = [] if params["q"] == 'marker_symbol:"PCSK9"' else [PCSK9]
        return _json({"response": {"docs": docs, "numFound": len(docs)}})

    with patch("tooluniverse.impc_tool.requests.get", side_effect=get):
        result = tool.run({"gene_symbol": "PCSK9"})
    assert result["data"]["symbol"] == "Pcsk9"


def _hit(symbol, name, curie, species, synonyms=()):
    return {
        "category": "gene_search_result",
        "symbol": symbol,
        "name": name,
        "curie": curie,
        "species": species,
        "synonyms": list(synonyms),
    }


def _alliance(tool_name, hits, gene_id):
    tool = AllianceGenomeTool(
        {"name": tool_name, "fields": {"endpoint_type": "gene_detail"}}
    )

    def get(url, params=None, **_):
        if url.endswith("/search"):
            return _json({"results": hits, "total": len(hits)})
        return _json({"gene": {"primaryExternalId": url.rsplit("/", 1)[1]}})

    with patch(
        "tooluniverse.alliance_genome_tool.requests.get", side_effect=get
    ) as sent:
        return tool.run({"gene_id": gene_id}), sent


FLY = "Drosophila melanogaster"


def test_a_fly_gene_is_found_by_name_within_its_species():
    hits = [
        _hit("whh", "white head", "FB:FBgn0004013", FLY, ["white"]),
        _hit("w", "white", "FB:FBgn0003996", FLY),
    ]
    result, sent = _alliance("FlyBase_get_gene", hits, "white")
    assert result["data"]["id"] == "FB:FBgn0003996"
    assert result["metadata"]["matched_gene"] == "white -> FB:FBgn0003996"
    assert sent.call_args_list[0].kwargs["params"]["species"] == FLY


def test_a_symbol_of_several_genes_is_not_guessed():
    hits = [
        _hit("tp53", "p53", "ZFIN:1", "Danio rerio"),
        _hit("tp53", "p53", "Xenbase:2", "Xenopus tropicalis"),
    ]
    result, _ = _alliance("Alliance_get_gene", hits, "tp53")
    assert result["status"] == "error"
    assert "ZFIN:1" in result["error"] and "Xenbase:2" in result["error"]


def test_an_id_is_used_as_it_is():
    _, sent = _alliance("ZFIN_get_gene", [], "ZDB-GENE-990415-270")
    assert sent.call_count == 1
