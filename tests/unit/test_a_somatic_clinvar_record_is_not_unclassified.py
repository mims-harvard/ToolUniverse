"""ClinVar classifies a record on three independent axes -- germline, somatic
oncogenicity and somatic clinical impact (the AMP/ASCO/CAP tier) -- and
esummary carries each in its own block. ClinVar_search_variants,
ClinVar_get_variant_details and ClinVar_search_by_region read only the germline
block, so a record ClinVar classifies somatically and not germline-wise came
back with clinical_significance "" and review_status "", which reads as
"ClinVar has no verdict on this variant".

Confirmed live across 600 KRAS/NRAS/PIK3CA records: 55 carry a somatic
classification and no germline one. Variation 3764812,
NM_004985.5(KRAS):c.34_35delinsTT (p.Gly12Phe), is Oncogenic with criteria
provided, and 4530513 is Tier I - Strong. The fixture below is that record's
real esummary shape.
"""

from unittest.mock import patch

import pytest

from tooluniverse.clinvar_tool import (
    ClinVarSearchVariants,
    clinvar_variants_overlapping,
)

pytestmark = pytest.mark.unit


# Variation 3764812 as NCBI esummary returns it: the germline block exists but
# is empty, with the year-1 placeholder date, and the verdict lives in
# oncogenicity_classification.
SOMATIC_ONLY_RECORD = {
    "uid": "3764812",
    "obj_type": "Indel",
    "accession": "VCV003764812",
    "title": "NM_004985.5(KRAS):c.34_35delinsTT (p.Gly12Phe)",
    "genes": [{"symbol": "KRAS", "geneid": "3845"}],
    "germline_classification": {
        "description": "",
        "last_evaluated": "1/01/01 00:00",
        "review_status": "",
        "trait_set": [],
    },
    "clinical_impact_classification": {
        "description": "",
        "last_evaluated": "1/01/01 00:00",
        "review_status": "",
        "trait_set": [],
    },
    "oncogenicity_classification": {
        "description": "Oncogenic",
        "last_evaluated": "2026/10/16 00:00",
        "review_status": "criteria provided, single submitter",
        "trait_set": [{"trait_name": "Neoplasm"}],
    },
    "supporting_submissions": {"scv": ["SCV005871692"], "rcv": ["RCV005230917"]},
    "variation_set": [
        {
            "variation_name": "NM_004985.5(KRAS):c.34_35delinsTT (p.Gly12Phe)",
            "canonical_spdi": "NC_000012.12:25245349:CC:AA",
            "variation_loc": [
                {
                    "status": "previous",
                    "assembly_name": "GRCh37",
                    "chr": "12",
                    "band": "12p12.1",
                    "start": "25398284",
                    "stop": "25398285",
                    "ref": "",
                    "alt": "",
                },
                {
                    "status": "current",
                    "assembly_name": "GRCh38",
                    "chr": "12",
                    "band": "12p12.1",
                    "start": "25245350",
                    "stop": "25245351",
                    "ref": "",
                    "alt": "",
                },
            ],
        }
    ],
}


def _search_tool():
    return ClinVarSearchVariants({"name": "ClinVar_search_variants"})


def _answers(search_count, summary_records):
    """Stand in for _make_request: one esearch answer, then esummary."""

    def fake(endpoint, params=None, **_kwargs):
        if "esearch" in endpoint:
            return {
                "status": "success",
                "data": {
                    "esearchresult": {
                        "count": str(search_count),
                        "idlist": list(summary_records),
                        "querytranslation": "KRAS[gene]",
                    }
                },
            }
        return {"status": "success", "data": {"result": summary_records}}

    return fake


def test_search_reports_the_somatic_classification_not_an_empty_verdict():
    tool = _search_tool()
    with patch.object(
        ClinVarSearchVariants,
        "_make_request",
        side_effect=_answers(1, {"3764812": SOMATIC_ONLY_RECORD}),
    ):
        result = tool.run({"gene": "KRAS", "variant_name": "p.Gly12Phe"})

    row = result["data"]["variants"][0]
    # The germline fields stay as ClinVar reports them...
    assert row["clinical_significance"] == ""
    assert row["review_status"] == ""
    # ...but the verdict ClinVar does hold must be in the answer. On main the
    # row carried neither key and the caller saw only the two empty strings
    # above, i.e. "unclassified".
    somatic = row["somatic_classifications"]
    assert somatic["oncogenicity"]["description"] == "Oncogenic"
    # A classification travels with its review status, its date and what it is for.
    assert (
        somatic["oncogenicity"]["review_status"] == "criteria provided, single submitter"
    )
    assert somatic["oncogenicity"]["last_evaluated"] == "2026/10/16 00:00"
    assert somatic["oncogenicity"]["conditions"] == ["Neoplasm"]
    # And the empty germline fields must be explained, not left to be read as
    # an absence of any classification.
    assert "no GERMLINE classification" in row["classification_note"]
    assert "Oncogenic" in row["classification_note"]
    # An axis ClinVar has never evaluated must not carry a date at all: the
    # placeholder "1/01/01 00:00" is not a date.
    assert row["last_evaluated"] == ""
    # The submitters that back the classification are reachable.
    assert row["submission_count"] == 1
    assert row["submission_accessions"] == ["SCV005871692"]


def test_an_axis_clinvar_has_not_classified_is_absent_rather_than_empty():
    """clinical_impact_classification is present-but-empty upstream; reporting
    it as a block would state a tier the record does not have."""
    tool = _search_tool()
    with patch.object(
        ClinVarSearchVariants,
        "_make_request",
        side_effect=_answers(1, {"3764812": SOMATIC_ONLY_RECORD}),
    ):
        result = tool.run({"gene": "KRAS"})

    somatic = result["data"]["variants"][0]["somatic_classifications"]
    assert "somatic_clinical_impact" not in somatic


def test_region_rows_name_their_build_and_carry_the_somatic_verdict():
    """A region search over a cancer locus reported classification "" for a
    somatic-only record, and gave bare start/stop with no build -- while the
    tool defaults to GRCh37 and the two builds of one region return disjoint
    variant sets whose coordinates differ by megabases."""

    class FakeSession:
        pass

    def fake_json(_session, endpoint, params, _timeout):
        if "esearch" in endpoint:
            return {"esearchresult": {"count": "1", "idlist": ["3764812"]}}
        return {"result": {"3764812": SOMATIC_ONLY_RECORD}}

    with patch("tooluniverse.clinvar_tool._eutils_json", side_effect=fake_json):
        answer = clinvar_variants_overlapping(
            FakeSession(), "12", 25245340, 25245360, assembly="GRCh38", margin=1000
        )

    assert answer["assembly"] == "GRCh38"
    row = answer["variants"][0]
    assert row["assembly"] == "GRCh38"
    assert row["classification"] == ""
    assert row["somatic_classifications"]["oncogenicity"]["description"] == "Oncogenic"
    assert "no GERMLINE classification" in row["classification_note"]
