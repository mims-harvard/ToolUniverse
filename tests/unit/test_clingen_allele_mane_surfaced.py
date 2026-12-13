"""Regression guard: ClinGenAlleleTool must surface the MANE Select transcript
and the allele's `type`, not drop them.

A canonical allele carries one transcript allele per transcript of every
overlapping gene (TP53 c.743G>A has 65 live). Upstream flags the clinically
canonical transcript with a `MANE` object (`maneStatus` "MANE Select" /
"MANE Plus Clinical", plus the RefSeq/Ensembl nucleotide and protein HGVS),
and classifies the allele itself with a top-level `type` ("nucleotide" /
"amino-acid-change"). Both were read by the sibling ClinGenARTool but dropped
here, so a caller had no way to tell which of 65 transcript rows was MANE
Select, nor the allele type. This formats a record whose only MANE-flagged
transcript is row 40 of 65 and asserts the projection carries it through.
"""

import pytest

from tooluniverse.clingen_allele_tool import ClinGenAlleleTool

pytestmark = pytest.mark.unit


def _tool():
    return ClinGenAlleleTool({"fields": {"operation": "get_allele"}})


def _record():
    transcripts = []
    for index in range(65):
        ta = {
            "gene": "http://reg.example/gene/TP53",
            "geneNCBI_id": 7157,
            "geneSymbol": "TP53",
            "referenceSequence": f"http://reg.example/refseq/{index}",
            "hgvs": [f"ENST{index:011d}.1:c.743G>A"],
            "proteinEffect": {"hgvs": f"ENSP{index:011d}.1:p.Arg248Gln"},
        }
        # The MANE Select flag sits on an arbitrary row, not the first.
        if index == 40:
            ta["MANE"] = {
                "maneVersion": "1.3",
                "maneStatus": "MANE Select",
                "nucleotide": {
                    "RefSeq": {"hgvs": "NM_000546.6:c.743G>A"},
                    "Ensembl": {"hgvs": "ENST00000269305.9:c.743G>A"},
                },
                "protein": {
                    "RefSeq": {"hgvs": "NP_000537.3:p.Arg248Gln"},
                    "Ensembl": {"hgvs": "ENSP00000269305.4:p.Arg248Gln"},
                },
            }
        transcripts.append(ta)
    return {
        "@id": "http://reg.genome.network/allele/CA000387",
        "type": "nucleotide",
        "communityStandardTitle": ["NM_000546.6(TP53):c.743G>A (p.Arg248Gln)"],
        "externalRecords": {},
        "genomicAlleles": [],
        "transcriptAlleles": transcripts,
    }


def test_allele_type_is_surfaced():
    data = _tool()._format_allele(_record())["data"]
    assert data["allele_type"] == "nucleotide"


def test_mane_select_transcript_surfaced_from_any_row():
    data = _tool()._format_allele(_record())["data"]

    mane = data["mane_select_transcript"]
    assert mane is not None
    assert mane["mane_status"] == "MANE Select"
    assert mane["mane_version"] == "1.3"
    assert mane["mane_refseq_hgvs"] == "NM_000546.6:c.743G>A"
    assert mane["mane_ensembl_hgvs"] == "ENST00000269305.9:c.743G>A"
    assert mane["mane_refseq_protein_hgvs"] == "NP_000537.3:p.Arg248Gln"
    assert mane["mane_ensembl_protein_hgvs"] == "ENSP00000269305.4:p.Arg248Gln"


def test_mane_fields_present_on_every_transcript_row():
    data = _tool()._format_allele(_record())["data"]

    # The field exists on all rows; only the MANE-flagged one carries values.
    flagged = [t for t in data["transcript_alleles"] if t.get("mane_status")]
    assert len(flagged) == 1
    assert flagged[0]["mane_status"] == "MANE Select"
    assert all("mane_status" in t for t in data["transcript_alleles"])
    assert data["transcript_alleles"][0]["mane_status"] is None
