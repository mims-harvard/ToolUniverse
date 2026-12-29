"""Both ClinGen Allele Registry wrappers advertise protein HGVS -- "Supports
coding (c.), genomic (g.), and protein (p.) notations" and "Accepts genomic
(NC_*), coding (NM_*), or protein (NP_*) HGVS expressions" -- and the registry
answers a protein query HTTP 200 with an `aminoAcidAlleles` array and no
`genomicAlleles` or `transcriptAlleles` at all. Neither wrapper read that key.

Confirmed live, GET /allele?hgvs=NP_000537.3:p.Arg248Gln (HTTP 200):
    aminoAcidAlleles[0] = geneSymbol TP53, geneNCBI_id 7157,
      coordinates R247->248 Q, hgvs [NP_000537.3:p.Arg248Gln],
      matchingRegisteredTranscripts [
        CA000387      NM_000546.6:c.743G>A,
        CA645588545   NM_000546.6:c.743_744delinsAA ]
Before the repair ClinGenAR_lookup_allele answered `status: success` with
gene_symbol null, gene_symbols [], protein_effect null, genomic_alleles [] and
transcript_allele_count 0, and ClinGenAllele_lookup_hgvs with
genomic_allele_count 0 and community_standard_title [].

`matchingRegisteredTranscripts` is the protein-to-nucleotide ambiguity itself:
one amino-acid change reachable by two different nucleotide changes, which are
two different variants. Neither tool silently picked one -- but the caller got
neither, under a success.

Also covered: the registry reports every position in 0-based interbase form
(NC_000017.11:g.7674220C>T comes back as start 7674219), and the AR wrapper
emitted bare numbers while its sibling over the same API labelled every row; and
a refusal carried only its status code, throwing away the registry's own reason
-- "IncorrectReferenceAllele: Reference allele does not match for
NC_000017.11[7674219-0,7674220+0), given=A, found=C." names the correct base,
and "Unknown reference: NM_999999.9" arrives under an HTTP 500 that otherwise
reads as an outage.
"""

from unittest.mock import patch

import pytest

from tooluniverse.clingen_ar_tool import ClinGenARTool

pytestmark = pytest.mark.unit


class FakeResponse:
    status_code = 200
    text = ""

    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _answer_for(payload):
    """Run ClinGenAR_lookup_allele against one fixed registry payload."""
    tool = ClinGenARTool(
        {"name": "ClinGenAR_lookup_allele", "fields": {"endpoint": "lookup_allele"}}
    )
    with patch(
        "tooluniverse.clingen_ar_tool.requests.get",
        return_value=FakeResponse(payload),
    ):
        return tool.run({"hgvs": "NP_000537.3:p.Arg248Gln"})


# The live payload for NP_000537.3:p.Arg248Gln, trimmed to the keys read here.
PROTEIN_ALLELE = {
    "@id": "http://reg.genome.network/allele/PA106701",
    "type": "amino-acid",
    "aminoAcidAlleles": [
        {
            "coordinates": [
                {"allele": "Q", "end": 248, "referenceAllele": "R", "start": 247}
            ],
            "gene": "http://reg.genome.network/gene/GN011998",
            "geneNCBI_id": 7157,
            "geneSymbol": "TP53",
            "hgvs": ["NP_000537.3:p.Arg248Gln"],
            "matchingRegisteredTranscripts": [
                {
                    "@id": "http://reg.genome.network/allele/CA000387",
                    "hgvs": "NM_000546.6:c.743G>A",
                },
                {
                    "@id": "http://reg.genome.network/allele/CA645588545",
                    "hgvs": "NM_000546.6:c.743_744delinsAA",
                },
            ],
            "referenceSequence": "http://reg.genome.network/refseq/RS147081",
        }
    ],
}


def test_a_protein_allele_reports_its_gene_and_its_protein_change():
    summary = _answer_for(PROTEIN_ALLELE)["data"]
    assert summary["gene_symbol"] == "TP53"
    assert summary["gene_symbols"] == ["TP53"]
    assert summary["gene_ncbi_id"] == 7157
    assert summary["protein_effect"] == "NP_000537.3:p.Arg248Gln"


def test_both_nucleotide_alleles_the_protein_change_maps_to_are_reported():
    summary = _answer_for(PROTEIN_ALLELE)["data"]
    matches = summary["matching_registered_transcripts"]
    assert [m["allele_id"] for m in matches] == ["CA000387", "CA645588545"]
    assert [m["hgvs"] for m in matches] == [
        "NM_000546.6:c.743G>A",
        "NM_000546.6:c.743_744delinsAA",
    ]


def test_the_empty_genomic_and_transcript_lists_are_explained():
    data = _answer_for(PROTEIN_ALLELE)["data"]
    # The two lists a protein query cannot fill, still empty...
    assert data["genomic_alleles"] == []
    assert data["transcript_allele_count"] == 0
    # ...but no longer silently so.
    note = data["amino_acid_note"]
    assert "AMINO-ACID allele" in note
    # The ambiguity has to be stated, not left to be inferred from a list length.
    assert "different variants" in note
    assert "CA000387" in note and "CA645588545" in note


def test_a_nucleotide_allele_gains_no_amino_acid_block():
    nucleotide = {
        "transcriptAlleles": [
            {
                "hgvs": ["NM_000546.6:c.743G>A"],
                "geneSymbol": "TP53",
                "geneNCBI_id": 7157,
                "proteinEffect": {"hgvs": "NP_000537.3:p.Arg248Gln"},
                "coordinates": [{"start": 742, "end": 743}],
            }
        ]
    }
    summary = _answer_for(nucleotide)["data"]
    assert "amino_acid_alleles" not in summary
    assert "amino_acid_note" not in summary
    assert summary["transcript_allele_count"] == 1
    # Every row that carries start/end carries the convention they are counted in.
    convention = summary["transcript_alleles"][0]["coordinates"][0]["coordinate_system"]
    assert "0-based interbase" in convention


def test_a_refusal_quotes_the_registrys_own_reason():
    import requests

    class Refusal:
        status_code = 400
        text = "{}"

        def raise_for_status(self):
            raise requests.exceptions.HTTPError(response=self)

        def json(self):
            return {
                "errorType": "IncorrectReferenceAllele",
                "message": (
                    "Reference allele does not match for "
                    "NC_000017.11[7674219-0,7674220+0), given=A, found=C."
                ),
                "actualAllele": "C",
            }

    tool = ClinGenARTool(
        {"name": "ClinGenAR_lookup_allele", "fields": {"endpoint": "lookup_allele"}}
    )
    with patch("tooluniverse.clingen_ar_tool.requests.get", return_value=Refusal()):
        answer = tool.run({"hgvs": "NC_000017.11:g.7674220A>T"})

    assert answer["status"] == "error"
    # On main this was the whole message: "ClinGen AR API HTTP error: 400".
    assert "IncorrectReferenceAllele" in answer["error"]
    # The correct base is the actionable part of the answer.
    assert "found=C" in answer["error"]


def test_a_non_json_refusal_still_says_something():
    import requests

    class Refusal:
        status_code = 502
        text = "<html>Bad Gateway</html>"

        def raise_for_status(self):
            raise requests.exceptions.HTTPError(response=self)

        def json(self):
            raise ValueError("not json")

    tool = ClinGenARTool(
        {"name": "ClinGenAR_lookup_allele", "fields": {"endpoint": "lookup_allele"}}
    )
    with patch("tooluniverse.clingen_ar_tool.requests.get", return_value=Refusal()):
        answer = tool.run({"hgvs": "NC_000017.11:g.7674220C>T"})

    assert "Bad Gateway" in answer["error"]
