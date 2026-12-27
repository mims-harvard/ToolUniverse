"""ClinVar variant details surface genomic coordinates with backfilled alleles.

Regression (Feature-DecC-1): NCBI esummary leaves the per-assembly ref/alt of
each variation_loc empty for many variants, even though the alleles are known
and present in the sibling canonical_spdi field (e.g.
"NC_000023.11:154031430:G:A"). A caller reading the obvious location fields got
blank alleles and had to parse SPDI by hand to run a downstream coordinate
lookup. ClinVar_get_variant_details now exposes a genomic_locations array and
backfills the GRCh38 block's empty ref/alt from canonical_spdi (SPDI is
expressed on GRCh38), marking the backfill with alleles_source.
"""

from unittest.mock import patch

import pytest

from tooluniverse.clinvar_tool import ClinVarGetVariantDetails

pytestmark = pytest.mark.unit

_VARIANT_DATA = {
    "accession": "VCV000011809",
    "obj_type": "single nucleotide variant",
    "chr_sort": "X",
    "variation_set": [
        {
            "canonical_spdi": "NC_000023.11:154031430:G:A",
            "variation_name": "NM_004992.4(MECP2):c.397C>T (p.Arg133Cys)",
            "variation_loc": [
                {
                    "status": "current",
                    "assembly_name": "GRCh38",
                    "chr": "X",
                    "band": "Xq28",
                    "start": "154031431",
                    "stop": "154031431",
                    "ref": "",
                    "alt": "",
                },
                {
                    "status": "previous",
                    "assembly_name": "GRCh37",
                    "chr": "X",
                    "band": "Xq28",
                    "start": "153296882",
                    "stop": "153296882",
                    "ref": "",
                    "alt": "",
                },
            ],
        }
    ],
    "title": "NM_004992.4(MECP2):c.397C>T (p.Arg133Cys)",
    "genes": [{"symbol": "MECP2"}],
    "germline_classification": {
        "description": "Pathogenic",
        "review_status": "reviewed by expert panel",
    },
    "clinical_impact_classification": {},
    "oncogenicity_classification": {},
}


def _run():
    tool = ClinVarGetVariantDetails({"name": "ClinVar_get_variant_details"})
    with patch.object(
        ClinVarGetVariantDetails.__bases__[0],
        "_fetch_variant",
        return_value={
            "variant_data": _VARIANT_DATA,
            "result": {"status": "success", "data": {}, "url": "https://example.com"},
        },
    ):
        return tool.run({"variant_id": "11809"})


def test_grch38_alleles_backfilled_from_spdi():
    locs = _run()["data"]["genomic_locations"]
    grch38 = next(loc for loc in locs if loc["assembly"] == "GRCh38")
    assert grch38["chr"] == "X"
    assert grch38["start"] == "154031431"
    assert grch38["ref"] == "G"
    assert grch38["alt"] == "A"
    assert grch38["alleles_source"] == "canonical_spdi"


def test_grch37_alleles_not_fabricated():
    # SPDI is GRCh38-only, so the GRCh37 block must keep its (empty) alleles
    # rather than borrowing GRCh38's -- the coordinates differ between builds.
    locs = _run()["data"]["genomic_locations"]
    grch37 = next(loc for loc in locs if loc["assembly"] == "GRCh37")
    assert grch37["ref"] == ""
    assert grch37["alt"] == ""
    assert "alleles_source" not in grch37


def test_existing_alleles_are_not_overwritten():
    data = {
        "accession": "VCV000000001",
        "obj_type": "single nucleotide variant",
        "chr_sort": "7",
        "variation_set": [
            {
                "canonical_spdi": "NC_000007.14:100:C:T",
                "variation_loc": [
                    {
                        "status": "current",
                        "assembly_name": "GRCh38",
                        "chr": "7",
                        "start": "101",
                        "stop": "101",
                        "ref": "A",
                        "alt": "G",
                    }
                ],
            }
        ],
        "title": "x",
        "genes": [],
        "germline_classification": {},
        "clinical_impact_classification": {},
        "oncogenicity_classification": {},
    }
    tool = ClinVarGetVariantDetails({"name": "ClinVar_get_variant_details"})
    with patch.object(
        ClinVarGetVariantDetails.__bases__[0],
        "_fetch_variant",
        return_value={
            "variant_data": data,
            "result": {"status": "success", "data": {}, "url": "https://example.com"},
        },
    ):
        result = tool.run({"variant_id": "1"})
    grch38 = result["data"]["genomic_locations"][0]
    assert grch38["ref"] == "A"
    assert grch38["alt"] == "G"
    assert "alleles_source" not in grch38
