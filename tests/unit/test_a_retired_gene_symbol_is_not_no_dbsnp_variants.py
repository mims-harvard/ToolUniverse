"""dbSNP reported a retired gene symbol as "this gene has no variants".

dbSNP's ``[gene]`` index carries only the current HGNC symbol, so a retired one
matches nothing and the search came back a plain ``success`` with
``total_count: 0``. Measured live:

    gene_symbol="MLL"          -> success, total_count 0      (retired symbol)
    gene_symbol="KMT2A"        -> success, total_count 39863  (the same gene)
    gene_symbol="ZZZFAKEGENE"  -> success, total_count 0      (no such gene)

A real gene always has dbSNP records, so "no variants" was never the true
reading of the first row -- yet it was indistinguishable from the third. NCBI's
gene database does track the retired spelling (MLL -> gene id 4297, official
symbol KMT2A, otheraliases "... HRX, HTRX, HTRX1, MLL, MLL1 ..."), so the
rename is recoverable rather than guessable, the way ClinVar's own search
already recovers it.
"""

import copy

import pytest

from tooluniverse.dbsnp_tool import dbSNPSearchByGene

pytestmark = pytest.mark.unit

CONFIG = {
    "name": "dbsnp_search_by_gene",
    "type": "dbSNPSearchByGene",
    "parameter": {"type": "object", "properties": {}},
}

# db=snp esearch for a symbol the index does not carry: NCBI answers HTTP 200
# with count 0 and names the unmatched phrase.
NOT_IN_INDEX = {
    "status": "success",
    "data": {
        "esearchresult": {
            "count": "0",
            "idlist": [],
            "errorlist": {"phrasesnotfound": ["MLL[gene]"], "fieldsnotfound": []},
            "warninglist": {"outputmessages": ["No items found."]},
        }
    },
}
FOUND = {
    "status": "success",
    "data": {"esearchresult": {"count": "39863", "idlist": ["1050158", "1050159"]}},
}
GENE_SEARCH = {
    "status": "success",
    "data": {"esearchresult": {"count": "1", "idlist": ["4297"]}},
}
GENE_SUMMARY = {
    "status": "success",
    "data": {
        "result": {
            "4297": {
                "name": "KMT2A",
                "description": "lysine methyltransferase 2A",
                "otheraliases": "ALL-1, ALL1, CXXC7, HRX, HTRX, MLL, MLL1",
            }
        }
    },
}
NO_SUCH_GENE = {
    "status": "success",
    "data": {"esearchresult": {"count": "0", "idlist": []}},
}


def _tool(replies):
    """A tool whose every E-utilities call is answered from `replies`, keyed by
    (endpoint, db, term)."""
    tool = dbSNPSearchByGene(CONFIG)
    sent = []

    def fake_request(endpoint, params=None, **kwargs):
        params = params or {}
        sent.append((endpoint, params.get("db"), params.get("term")))
        # Deep-copied: the tool assigns its parsed payload over the reply's
        # own "data" key, so handing back the shared fixture would let one
        # test's output become the next test's input.
        return copy.deepcopy(replies[(endpoint, params.get("db"), params.get("term"))])

    tool._make_request = fake_request
    return tool, sent


def test_a_retired_symbol_is_resolved_and_the_substitution_is_disclosed():
    tool, sent = _tool(
        {
            ("/esearch.fcgi", "snp", "MLL[gene]"): NOT_IN_INDEX,
            ("/esearch.fcgi", "gene", "MLL[sym] AND human[orgn]"): GENE_SEARCH,
            ("/esummary.fcgi", "gene", None): GENE_SUMMARY,
            ("/esearch.fcgi", "snp", "KMT2A[gene]"): FOUND,
        }
    )
    result = tool.run({"gene_symbol": "MLL", "limit": 2})
    data = result["data"]

    # On origin/main this was total_count 0 with no resolved_gene_symbol key:
    # the retired symbol read as "this gene has no dbSNP variants".
    assert data["total_count"] == 39863
    assert data["resolved_gene_symbol"] == "KMT2A"
    assert "KMT2A" in data["gene_symbol_note"]
    # The rows belong to KMT2A, and the caller must be able to see that they do
    # not belong to the symbol that was asked for.
    assert "MLL" in data["gene_symbol_note"]
    assert ("/esearch.fcgi", "snp", "KMT2A[gene]") in sent


def test_a_symbol_no_gene_carries_is_told_apart_from_a_retired_one():
    tool, _ = _tool(
        {
            ("/esearch.fcgi", "snp", "ZZZFAKEGENE[gene]"): NOT_IN_INDEX,
            (
                "/esearch.fcgi",
                "gene",
                "ZZZFAKEGENE[sym] AND human[orgn]",
            ): NO_SUCH_GENE,
        }
    )
    data = tool.run({"gene_symbol": "ZZZFAKEGENE", "limit": 2})["data"]

    assert data["total_count"] == 0
    assert "resolved_gene_symbol" not in data
    # On origin/main there was no hint at all: a bare 0 that said nothing about
    # which input produced it.
    assert "ZZZFAKEGENE" in data["zero_result_hint"]


def test_a_current_symbol_is_not_second_guessed():
    """A symbol the index does carry must not trigger a resolution round-trip,
    and must gain no note -- there is nothing to disclose."""
    tool, sent = _tool({("/esearch.fcgi", "snp", "KMT2A[gene]"): FOUND})
    data = tool.run({"gene_symbol": "KMT2A", "limit": 2})["data"]

    assert data["total_count"] == 39863
    assert "resolved_gene_symbol" not in data
    assert "gene_symbol_note" not in data
    assert "zero_result_hint" not in data
    assert sent == [("/esearch.fcgi", "snp", "KMT2A[gene]")]
