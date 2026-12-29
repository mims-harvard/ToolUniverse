"""annotate_variant_multi_source published a filtered count as the gene total.

ClinVar is queried twice by different code paths: a server-side search narrowed
to the variant name, and -- only when that finds no exact match -- a gene-wide
browse. Both filled the same keys, so `total_gene_variants` and
`gene_result_set_complete` meant different things depending on a path the answer
never named.

Live before the repair: ``annotate_variant_multi_source {"variant": "BRAF
V600E"}`` returned ``{"total_gene_variants": 1, "gene_result_set_complete":
true, ...}`` while ``ClinVar_search_variants {"gene": "BRAF"}`` reports
total_count 1725. A curator was told BRAF has one ClinVar variant and that the
record set was complete.
"""

from tooluniverse.compound_variant_tool import CompoundVariantAnnotationTool

BRAF_GENE_TOTAL = 1725
V600E_TITLE = "NM_004333.6(BRAF):c.1799T>A (p.Val600Glu)"


def _tool():
    return CompoundVariantAnnotationTool(
        {
            "name": "annotate_variant_multi_source",
            "type": "CompoundVariantAnnotationTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


class _FakeCatalog:
    """Answers each sub-tool the way the live services do, with no network."""

    def __init__(self):
        self.clinvar_calls = []

    def run_one_function(self, call):
        name, args = call["name"], call["arguments"]
        if name == "ClinVar_search_variants":
            self.clinvar_calls.append(args)
            if args.get("variant_name"):
                # The targeted search: ClinVar returns the one variant asked
                # for, and its total_count counts only that variant.
                return {
                    "status": "success",
                    "data": {
                        "total_count": 1,
                        "has_more": False,
                        "next_offset": None,
                        "variants": [
                            {
                                "title": V600E_TITLE,
                                "clinical_significance": "Pathogenic",
                                "review_status": "criteria provided",
                            }
                        ],
                    },
                }
            # A gene-level query: the gene's own total.
            return {
                "status": "success",
                "data": {
                    "total_count": BRAF_GENE_TOTAL,
                    "has_more": True,
                    "next_offset": 1,
                    "variants": [],
                },
            }
        # Every other source is out of scope for this test.
        return {"status": "error", "error": "not part of this test"}


def _clinvar_block(catalog):
    tool = _tool()
    tool._tooluniverse = None
    import tooluniverse.compound_variant_tool as module

    original = module.loaded_catalog
    module.loaded_catalog = lambda _tu: catalog
    try:
        result = tool.run({"variant": "BRAF V600E"})
    finally:
        module.loaded_catalog = original
    return result["data"]["annotations"]["clinvar"]


def test_the_gene_total_is_the_genes_own_total_not_the_filtered_one():
    catalog = _FakeCatalog()
    clinvar = _clinvar_block(catalog)

    # The defect: the targeted search's total_count (1) was published as the
    # gene's total. It must be the gene's own 1725.
    assert clinvar["total_gene_variants"] == BRAF_GENE_TOTAL

    # And the gene total must actually have been asked for, rather than
    # inferred from the narrowed search.
    assert {"gene": "BRAF", "limit": 1} in catalog.clinvar_calls


def test_a_targeted_search_does_not_claim_the_genes_record_set_is_complete():
    clinvar = _clinvar_block(_FakeCatalog())

    # `gene_result_set_complete: true` for a one-variant search said the whole
    # gene had been covered. The targeted path must not make that claim at all.
    assert clinvar.get("gene_result_set_complete") is not True
    assert clinvar.get("gene_results_truncated") is not False

    # The counts it does publish say which search they describe.
    assert clinvar["search_scope"] == "variant_name"
    assert clinvar["total_matching_search"] == 1
    assert "variant name" in clinvar["search_scope_note"]


def test_a_gene_wide_browse_still_reports_the_gene_scoped_keys():
    tool = _tool()
    gene_wide = {
        "status": "success",
        "data": {
            "total_count": 4073,
            "has_more": True,
            "next_offset": 100,
            "variants": [{"title": "something else", "clinical_significance": "VUS"}],
        },
    }
    out = tool._parse_clinvar(gene_wide, "Q999Z", search_scope="gene")

    assert out["search_scope"] == "gene"
    assert out["total_gene_variants"] == 4073
    assert out["gene_results_truncated"] is True
    assert out["gene_result_set_complete"] is False
    assert out["exact_match"] is False
