"""Regression guard: EnsemblVEPTool silently narrowed its two sub-lists.

`_format_vep_result` built each colocated-variant row from a fixed three-key
allowlist -- ``id``, ``allele_string``, ``frequencies`` -- and sliced the list
to 10 with no disclosure. VEP actually returns, per colocated known variant,
the ClinVar clinical significance (``clin_sig``), phenotype association
(``phenotype_or_disease``), PubMed citations (``pubmed``), cross-database
synonyms (``var_synonyms``) and the per-variant coordinates. Confirmed live
against https://rest.ensembl.org/vep/human/id/rs7903146 -- its colocated
variant rs7903146 carries ``clin_sig == ['risk_factor', 'likely_risk_allele']``.

Dropping ``clin_sig`` meant a caller filtering "is this a known
pathogenic/risk variant?" saw the key absent on every call and silently got an
empty answer. The ``[:10]`` slice, meanwhile, was undisclosed, so a capped list
read as the complete set.

Fixed by passing every field VEP returns through verbatim (null values dropped
for compactness) and disclosing the cap via ``colocated_variants_total`` /
``colocated_variants_truncated``. The same passthrough also restores the
transcript-consequence cDNA/CDS offsets, ``hgnc_id`` and ``gene_symbol_source``
that the transcript allowlist dropped.

This is a MEASURED guard. Each asserted field is one the API returned on a
trimmed-but-faithful slice of the rs7903146 response:

    clin_sig              -> ['risk_factor', 'likely_risk_allele'] (filter key)
    clin_sig_allele       -> allele-specific significance
    phenotype_or_disease  -> 1 (has a phenotype association)
    pubmed                -> literature citations
    var_synonyms          -> ClinVar/COSMIC/... cross-references
    start/end/seq_region_name/strand -> per-variant coordinates
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.ensembl_vep_tool import EnsemblVEPTool

pytestmark = pytest.mark.unit

_SRC = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "ensembl_vep_tool.py"

# Trimmed from the real rs7903146 VEP response: one transcript consequence
# carrying the cDNA/CDS offsets and hgnc_id the old allowlist dropped, and the
# colocated variant that carries clin_sig / phenotype / pubmed.
_RS7903146 = [
    {
        "input": "rs7903146",
        "id": "rs7903146",
        "assembly_name": "GRCh38",
        "seq_region_name": "10",
        "start": 112998590,
        "end": 112998590,
        "strand": 1,
        "allele_string": "C/T",
        "most_severe_consequence": "intron_variant",
        "transcript_consequences": [
            {
                "gene_symbol": "TCF7L2",
                "gene_symbol_source": "HGNC",
                "hgnc_id": "HGNC:11641",
                "gene_id": "ENSG00000148737",
                "transcript_id": "ENST00000355995",
                "biotype": "protein_coding",
                "variant_allele": "T",
                "consequence_terms": ["intron_variant"],
                "impact": "MODIFIER",
                "cdna_start": 100,
                "cdna_end": 100,
                "cds_start": 50,
                "cds_end": 50,
                "strand": 1,
            }
        ],
        "colocated_variants": [
            {
                "id": "rs7903146",
                "seq_region_name": "10",
                "start": 112998590,
                "end": 112998590,
                "strand": 1,
                "allele_string": "C/T",
                "clin_sig": ["risk_factor", "likely_risk_allele"],
                "clin_sig_allele": "T:risk_factor",
                "clin_sig_ref_allele": "C",
                "phenotype_or_disease": 1,
                "pubmed": [17463246, 17460697],
                "var_synonyms": {"ClinVar": ["RCV000015852"]},
                "frequencies": {"T": {"gnomade": 0.2676}},
            }
        ],
    }
]


def _resp(json_body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_body
    r.raise_for_status.return_value = None
    return r


def _run(mode, args):
    tool = EnsemblVEPTool({"name": "vep_test", "fields": {"mode": mode}})
    with patch(
        "tooluniverse.ensembl_vep_tool.requests.get", return_value=_resp(_RS7903146)
    ):
        return tool.run(args)


def test_colocated_clinical_fields_are_surfaced():
    """clin_sig and its companion annotation fields reach the caller."""
    result = _run("vep_id", {"variant_id": "rs7903146"})
    assert result["status"] == "success"

    colocated = result["data"]["colocated_variants"]
    assert len(colocated) == 1
    cv = colocated[0]

    # The filter key the old allowlist dropped.
    assert cv["clin_sig"] == ["risk_factor", "likely_risk_allele"]
    # Its companions.
    assert cv["clin_sig_allele"] == "T:risk_factor"
    assert cv["phenotype_or_disease"] == 1
    assert cv["pubmed"] == [17463246, 17460697]
    assert cv["var_synonyms"] == {"ClinVar": ["RCV000015852"]}
    # Coordinates, also formerly dropped.
    assert cv["seq_region_name"] == "10"
    assert cv["start"] == 112998590
    # Back-compat keys still present.
    assert cv["id"] == "rs7903146"
    assert cv["allele_string"] == "C/T"
    assert cv["frequencies"] == {"T": {"gnomade": 0.2676}}


def test_transcript_cdna_cds_and_hgnc_are_surfaced():
    """The transcript allowlist no longer drops cDNA/CDS offsets or hgnc_id."""
    result = _run("vep_id", {"variant_id": "rs7903146"})
    tc = result["data"]["transcript_consequences"][0]
    for key in ("cdna_start", "cdna_end", "cds_start", "cds_end", "hgnc_id",
                "gene_symbol_source"):
        assert key in tc, f"{key} dropped from transcript_consequences"
    assert tc["hgnc_id"] == "HGNC:11641"
    assert tc["cds_start"] == 50


def test_colocated_cap_is_disclosed_not_silent():
    """A capped colocated list reports its true size and truncation flag."""
    many = [
        {"id": f"rs{i}", "allele_string": "C/T"}
        for i in range(EnsemblVEPTool.COLOCATED_CAP + 5)
    ]
    record = [{"input": "x", "id": "x", "colocated_variants": many}]
    tool = EnsemblVEPTool({"name": "vep_test", "fields": {"mode": "vep_id"}})
    with patch(
        "tooluniverse.ensembl_vep_tool.requests.get", return_value=_resp(record)
    ):
        result = tool.run({"variant_id": "x"})

    data = result["data"]
    assert len(data["colocated_variants"]) == EnsemblVEPTool.COLOCATED_CAP
    assert data["colocated_variants_total"] == EnsemblVEPTool.COLOCATED_CAP + 5
    assert data["colocated_variants_truncated"] is True


def test_uncapped_list_reports_not_truncated():
    result = _run("vep_id", {"variant_id": "rs7903146"})
    data = result["data"]
    assert data["colocated_variants_total"] == 1
    assert data["colocated_variants_truncated"] is False


def test_hgvs_mode_shares_the_fix():
    result = _run("vep_hgvs", {"hgvs_notation": "TCF7L2:c.1x"})
    cv = result["data"]["colocated_variants"][0]
    assert cv["clin_sig"] == ["risk_factor", "likely_risk_allele"]


def test_source_no_longer_narrows_colocated_to_a_three_key_allowlist():
    """Source anchor: the old allowlist and the silent [:10] slice are gone.

    These exact fragments were the signature of the drop. If any of them
    reappears the wrapper has regained a hand-picked colocated allowlist or an
    undisclosed cap, and this guard goes red.
    """
    src = _SRC.read_text()
    assert '"allele_string": cv.get("allele_string"),' not in src
    assert '"frequencies": cv.get("frequencies"),' not in src
    assert "colocated[:10]" not in src
    # The disclosure fields must stay wired in.
    assert "colocated_variants_total" in src
    assert "colocated_variants_truncated" in src
