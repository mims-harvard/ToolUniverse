"""CIViC's exact_match was a substring test, so another variant counted.

CIViC names a variant by the change alone, so a containment test admits records
that are a DIFFERENT variant which merely carries the queried change. Confirmed
live for BRAF V600E: civic_get_variants_by_gene returns "V600E" (id 12) and,
containing it, "V600E+V600K" (704, a two-allele molecular profile) and
"p61BRAF(V600E)" (3512, a different splice isoform). All three counted towards
``"civic_variants_matched": 3, "exact_match": true``.
"""

import tooluniverse.compound_variant_tool as module
from tooluniverse.compound_variant_tool import (
    CompoundVariantAnnotationTool,
    _title_matches,
)

BRAF_VARIANTS = {
    "data": {
        "gene": {
            "variants": {
                "totalCount": 3,
                "nodes": [
                    {"id": 704, "name": "V600E+V600K", "feature": {"name": "BRAF"}},
                    {"id": 3512, "name": "p61BRAF(V600E)", "feature": {"name": "BRAF"}},
                    {"id": 12, "name": "V600E", "feature": {"name": "BRAF"}},
                ],
            }
        }
    }
}


def _tool():
    return CompoundVariantAnnotationTool(
        {
            "name": "annotate_variant_multi_source",
            "type": "CompoundVariantAnnotationTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def test_a_name_that_only_contains_the_change_is_not_the_variant():
    # Containment is still right for ClinVar, whose titles are whole HGVS.
    assert _title_matches("NM_004333.6(BRAF):c.1799T>A (p.Val600Glu)", "V600E")
    assert _title_matches("V600E+V600K", "V600E")

    # But these two are different CIViC records, not the queried variant.
    exactly = module._name_is_exactly
    assert not exactly("V600E+V600K", "V600E")
    assert not exactly("p61BRAF(V600E)", "V600E")
    assert exactly("V600E", "V600E")
    assert exactly("Val600Glu", "V600E")  # the HGVS spelling of the same


def test_only_a_record_that_is_the_variant_counts_as_an_exact_match():
    out = _tool()._parse_civic(BRAF_VARIANTS, "V600E")

    assert out["exact_name_matches"] == 1
    assert out["exact_match"] is True
    # The containing rows are kept -- they are real evidence a curator wants --
    # but they are declared as not being the queried variant.
    assert out["matched"] == 3
    assert "only" in out["inexact_match_note"]
    assert "CONTAINS" in out["inexact_match_note"]
    # The exact row is listed first, whatever order CIViC returned.
    assert out["variants"][0]["name"] == "V600E"
    assert out["variants"][0]["civic_id"] == 12


def test_containing_rows_alone_are_not_reported_as_an_exact_match():
    """The dangerous case: CIViC holds no record for the queried variant, only
    records that carry the change as part of something else."""
    only_inexact = {
        "data": {
            "gene": {
                "variants": {
                    "totalCount": 2,
                    "nodes": [
                        {"id": 704, "name": "V600E+V600K"},
                        {"id": 3512, "name": "p61BRAF(V600E)"},
                    ],
                }
            }
        }
    }
    out = _tool()._parse_civic(only_inexact, "V600E")

    assert out["exact_name_matches"] == 0
    assert out["exact_match"] is False
    assert out["matched"] == 2
    assert out["inexact_match_note"]
