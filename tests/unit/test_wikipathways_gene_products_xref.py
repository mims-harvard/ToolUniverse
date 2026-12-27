"""Guard: WikiPathways_get_pathway_genes surfaces each gene's database xref.

Each WikiPathways gene-product node carries dc:identifier (its actual database
cross-reference, e.g. https://identifiers.org/ncbigene/317 for APAF1) and
dc:source (the database that id is in, e.g. "Entrez Gene"). Confirmed live:
WP254's 87 gene products each carry both. The wrapper queried dc:source only to
filter on it and never returned either, so gene_products held only the internal
RDF node URI and the symbol labels -- a caller could not map a pathway's genes
to Entrez / Ensembl / UniProt ids for enrichment or network work.

The fix selects ?id (OPTIONAL, so the gene set is unchanged) and ?src and puts
xref_id + source on every gene_product. The network is mocked so a regression
that re-drops them is caught offline.
"""

from unittest.mock import patch

import pytest

from tooluniverse.wikipathways_ext_tool import WikiPathwaysExtTool

pytestmark = pytest.mark.unit


def _make():
    return WikiPathwaysExtTool(
        {
            "name": "WikiPathways_get_pathway_genes",
            "type": "WikiPathwaysExtTool",
            "fields": {"endpoint": "get_pathway_genes"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


# (gene node, label, dc:identifier, dc:source) -- shape copied from the live
# WP254 response. The AKT1 node carries three alias labels.
_ROWS = [
    ("http://rdf.wikipathways.org/.../207", "AKT", "https://identifiers.org/ncbigene/207", "Entrez Gene"),
    ("http://rdf.wikipathways.org/.../207", "AKT1", "https://identifiers.org/ncbigene/207", "Entrez Gene"),
    ("http://rdf.wikipathways.org/.../207", "Akt1", "https://identifiers.org/ncbigene/207", "Entrez Gene"),
    ("http://rdf.wikipathways.org/.../317", "APAF1", "https://identifiers.org/ncbigene/317", "Entrez Gene"),
    ("http://rdf.wikipathways.org/.../ensg", "FOO", "https://identifiers.org/ensembl/ENSG00000001", "Ensembl"),
]


def _bindings(rows):
    out = []
    for g, lbl, gid, src in rows:
        b = {"gene": {"value": g}, "gene_label": {"value": lbl}, "src": {"value": src}}
        if gid:
            b["id"] = {"value": gid}
        out.append(b)
    return {"results": {"bindings": out}}


def _run(arguments, rows=_ROWS):
    captured = {}

    def fake_sparql(query, timeout=30):
        captured["query"] = query
        return _bindings(rows)

    with patch(
        "tooluniverse.wikipathways_ext_tool._sparql", side_effect=fake_sparql
    ):
        result = _make().run(arguments)
    return result, captured.get("query", "")


def test_query_requests_the_identifier():
    """The SPARQL selects dc:identifier (OPTIONAL) so xref ids can be returned."""
    _, query = _run({"pathway_id": "WP254"})
    assert "?id" in query
    assert "dc:identifier ?id" in query
    assert "OPTIONAL" in query


def test_gene_products_carry_xref_id_and_source():
    """Every gene_product surfaces its database cross-reference and source."""
    result, _ = _run({"pathway_id": "WP254"})
    products = result["data"]["gene_products"]
    akt = next(p for p in products if p["identifier"].endswith("/207"))
    assert akt["xref_id"] == "https://identifiers.org/ncbigene/207"
    assert akt["source"] == "Entrez Gene"
    ens = next(p for p in products if p["identifier"].endswith("/ensg"))
    assert ens["xref_id"] == "https://identifiers.org/ensembl/ENSG00000001"
    assert ens["source"] == "Ensembl"


def test_gene_count_unchanged_by_the_optional_identifier():
    """Adding the OPTIONAL identifier must not change the gene set."""
    result, _ = _run({"pathway_id": "WP254"})
    assert result["data"]["gene_count"] == 3


def test_missing_identifier_yields_null_not_a_dropped_node():
    """A node WikiPathways left without dc:identifier still appears, xref None."""
    rows = [("http://rdf.wikipathways.org/.../x", "ONLYLABEL", "", "Entrez Gene")]
    result, _ = _run({"pathway_id": "WP254"}, rows=rows)
    products = result["data"]["gene_products"]
    assert len(products) == 1
    assert products[0]["xref_id"] is None
    assert products[0]["source"] == "Entrez Gene"
