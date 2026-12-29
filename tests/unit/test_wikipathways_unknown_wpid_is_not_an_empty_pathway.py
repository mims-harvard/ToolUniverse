"""A WPID WikiPathways does not hold came back as a pathway with no members.

WikiPathways_get_pathway_genes and WikiPathways_get_pathway_metabolites match on
``?pathway dc:identifier <https://identifiers.org/wikipathways/WP...>``. A WPID
the SPARQL store does not hold matches nothing, and both tools reported that as
``status: success`` with ``gene_count: 0`` / ``metabolite_count: 0`` -- the same
answer a real gene-only pathway gives for its metabolites. Live on origin/main,
``{"pathway_id": "WP999999"}`` returned success with zero members from both.

Their sibling WikiPathways_get_pathway already errors on an identifier the store
does not hold. One ASK query now settles which of the two an empty answer is,
and it runs only when the answer is empty.
"""

from unittest.mock import patch

from tooluniverse.wikipathways_ext_tool import WikiPathwaysExtTool

_GENE_ROW = {
    "gene": {"value": "http://identifiers.org/ncbigene/7157"},
    "gene_label": {"value": "TP53"},
    "id": {"value": "https://identifiers.org/ncbigene/7157"},
    "src": {"value": "Entrez Gene"},
}
_METABOLITE_ROW = {
    "metabolite": {"value": "http://identifiers.org/hmdb/HMDB0000122"},
    "label": {"value": "D-Glucose"},
    "identifier": {"value": "https://identifiers.org/hmdb/HMDB0000122"},
    "source": {"value": "HMDB"},
}


def _tool(endpoint):
    return WikiPathwaysExtTool(
        {
            "name": f"WikiPathways_{endpoint}",
            "type": "WikiPathwaysExtTool",
            "fields": {"endpoint": endpoint},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _run(endpoint, arguments, rows, exists):
    asked = []

    def fake_sparql(query, timeout=30):
        asked.append(query)
        if "ASK" in query:
            return {"head": {"link": []}, "boolean": exists}
        return {"results": {"bindings": rows}}

    with patch("tooluniverse.wikipathways_ext_tool._sparql", side_effect=fake_sparql):
        return _tool(endpoint).run(arguments), asked


def test_genes_of_an_unknown_wpid_is_an_error():
    result, asked = _run(
        "get_pathway_genes", {"pathway_id": "WP999999"}, rows=[], exists=False
    )

    assert result["status"] == "error"
    assert "no pathway 'WP999999'" in result["error"]
    assert "wrong or retired WPID" in result["error"]
    assert sum("ASK" in q for q in asked) == 1


def test_metabolites_of_an_unknown_wpid_is_an_error():
    result, _ = _run(
        "get_pathway_metabolites", {"pathway_id": "WP999999"}, rows=[], exists=False
    )

    assert result["status"] == "error"
    assert "no pathway 'WP999999'" in result["error"]


def test_a_real_pathway_with_no_metabolites_is_still_a_success():
    result, _ = _run(
        "get_pathway_metabolites", {"pathway_id": "WP254"}, rows=[], exists=True
    )

    assert result["status"] == "success"
    assert result["data"]["metabolite_count"] == 0


def test_a_real_pathway_whose_source_filter_matched_nothing_is_still_a_success():
    result, _ = _run(
        "get_pathway_genes", {"pathway_id": "WP254", "code": "H"}, rows=[], exists=True
    )

    assert result["status"] == "success"
    assert result["data"]["gene_count"] == 0


def test_the_existence_probe_is_skipped_when_members_came_back():
    genes, asked = _run(
        "get_pathway_genes", {"pathway_id": "WP254"}, rows=[_GENE_ROW], exists=True
    )
    assert genes["data"]["gene_count"] == 1
    assert not any("ASK" in q for q in asked)

    mets, asked = _run(
        "get_pathway_metabolites",
        {"pathway_id": "WP534"},
        rows=[_METABOLITE_ROW],
        exists=True,
    )
    assert mets["data"]["metabolite_count"] == 1
    assert not any("ASK" in q for q in asked)
