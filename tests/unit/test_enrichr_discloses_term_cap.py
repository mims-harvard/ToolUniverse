"""enrichr_gene_enrichment_analysis built its graph from only the top 5
enriched terms per library and never said so.

Enrichr routinely returns a hundred or more significant terms for a single
library (KEGG gave 111 at adj. p < 0.05 for an 8-gene list), but the wrapper
did ``results.get(library, [])[:5]`` and reported the resulting connectivity as
if it were the whole enrichment. The cap is deliberate -- the graph's path
enumeration blows up factorially otherwise -- so the fix is to disclose it, not
remove it. The metadata now carries terms_per_library_cap, the per-library
count of terms that were actually available (enriched_terms_available), and
terms_truncated when any library had more terms than the cap.
"""

from unittest.mock import patch

import pytest

from tooluniverse.enrichr_tool import EnrichrTool

pytestmark = pytest.mark.unit


def _run(genes, terms_by_lib):
    tool = EnrichrTool(
        {"name": "enrichr_gene_enrichment_analysis", "type": "EnrichrTool"}
    )
    with (
        patch.object(
            tool, "_official_symbols", side_effect=lambda gs: {g: g for g in gs}
        ),
        patch.object(tool, "submit_gene_list", return_value="id"),
        patch.object(
            tool,
            "get_enrichment_results",
            side_effect=lambda _id, lib: {lib: terms_by_lib[lib]},
        ),
    ):
        return tool.run({"gene_list": list(genes), "libs": list(terms_by_lib)})


def _terms(n, genes):
    # Enrichr term row: [rank, name, pvalue, zscore, combined_score, genes, ...]
    return [[i, f"term{i}", 0.001, 0.0, 0.5 + i / 100, list(genes)] for i in range(n)]


def test_cap_and_available_count_are_disclosed_when_terms_are_dropped():
    genes = ["G1", "G2", "G3"]
    result = _run(genes, {"KEGG_2021_Human": _terms(40, genes)})
    meta = result["metadata"]
    # The size of the cut and the denominator the caller needs to see it.
    assert meta["terms_per_library_cap"] == EnrichrTool.MAX_TERMS_PER_LIBRARY
    assert meta["enriched_terms_available"] == {"KEGG_2021_Human": 40}
    assert meta["terms_truncated"] is True


def test_no_truncation_flag_when_every_library_fits_under_the_cap():
    genes = ["G1", "G2", "G3"]
    result = _run(
        genes,
        {
            "KEGG_2021_Human": _terms(3, genes),
            "Reactome_Pathways_2024": _terms(5, genes),
        },
    )
    meta = result["metadata"]
    assert meta["enriched_terms_available"] == {
        "KEGG_2021_Human": 3,
        "Reactome_Pathways_2024": 5,
    }
    assert meta["terms_truncated"] is False


def test_only_the_capped_number_of_terms_enters_the_graph():
    genes = ["G1", "G2", "G3"]
    result = _run(genes, {"KEGG_2021_Human": _terms(40, genes)})
    # Term nodes that appear across the connectivity paths must be <= the cap.
    terms_seen = set()
    for key in result["data"]["connections"]:
        # key: "Connectivity: <gene> - <term>"
        terms_seen.add(key.split(" - ", 1)[-1])
    assert 0 < len(terms_seen) <= EnrichrTool.MAX_TERMS_PER_LIBRARY
