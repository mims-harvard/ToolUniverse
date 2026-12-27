"""Regression guard: VEPPathogenicityTool dropped the KNOWN pathogenicity.

The vep_pathogenicity tool surfaced the PREDICTED pathogenicity
(AlphaMissense / SIFT / PolyPhen) per transcript, but silently discarded the
whole ``colocated_variants`` block VEP returns in the same call -- the CURATED
ClinVar classification (``clin_sig``), its allele-specific form
(``clin_sig_allele``), the ClinVar/OMIM/COSMIC/UniProt cross-references
(``var_synonyms``), literature (``pubmed``) and gnomAD population allele
frequencies (``frequencies``). A pathogenicity tool that returns a model's
prediction but hides ClinVar's expert call, when both arrive together, answers
half the question. (The sibling EnsemblVEPTool was fixed for this; this is the
un-swept sibling.)

It also dropped each prediction's ``protein_start`` / ``protein_end`` -- the
residue the substitution sits at, without which ``amino_acids`` "R/L" names the
change but not its position.

Confirmed live against
https://rest.ensembl.org/vep/human/id/rs6025 (Factor V Leiden): its colocated
variant rs6025 carries ``clin_sig`` including 'pathogenic', and its coding
transcript consequence carries ``protein_start``.

MEASURED guard: the fixture is a trimmed-but-faithful rs6025 response and each
asserted value is one VEP returned.
"""

from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse.vep_pathogenicity_tool as vep_module
from tooluniverse.vep_pathogenicity_tool import VEPPathogenicityTool

pytestmark = pytest.mark.unit

_SRC = Path(vep_module.__file__)

_RS6025 = [
    {
        "input": "rs6025",
        "id": "rs6025",
        "assembly_name": "GRCh38",
        "seq_region_name": "1",
        "start": 169549811,
        "end": 169549811,
        "allele_string": "T/A/C",
        "most_severe_consequence": "missense_variant",
        "transcript_consequences": [
            {
                "transcript_id": "ENST00000367797",
                "gene_symbol": "F5",
                "gene_id": "ENSG00000198734",
                "biotype": "protein_coding",
                "variant_allele": "A",
                "consequence_terms": ["missense_variant"],
                "amino_acids": "R/Q",
                "codons": "cGa/cAa",
                "protein_start": 534,
                "protein_end": 534,
                "impact": "MODERATE",
                "sift_prediction": "deleterious",
                "sift_score": 0.0,
                "polyphen_prediction": "benign",
                "polyphen_score": 0.03,
                "alphamissense": {"am_class": "likely_benign", "am_pathogenicity": 0.08},
            }
        ],
        "colocated_variants": [
            {
                "id": "rs6025",
                "allele_string": "T/A/C",
                "clin_sig": ["benign", "pathogenic", "drug_response", "risk_factor"],
                "clin_sig_allele": "T:pathogenic",
                "pubmed": [7910348, 8164741],
                "var_synonyms": {"ClinVar": ["VCV000000642"], "OMIM": [612309.0001]},
                "frequencies": {"T": {"gnomade": 0.02186}},
                "phenotype_or_disease": 1,
            }
        ],
    }
]


def _run(args):
    import json

    cfg = json.loads(
        (Path(vep_module.__file__).parent / "data" / "vep_pathogenicity_tools.json")
        .read_text()
    )[0]
    tool = VEPPathogenicityTool(cfg)

    class _Resp:
        status_code = 200
        text = ""

        def json(self):
            return _RS6025

    with patch("tooluniverse.vep_pathogenicity_tool.requests.get", return_value=_Resp()):
        return tool.run(args)


def test_clinvar_clinical_significance_is_surfaced():
    rec = _run({"rsid": "rs6025"})["data"][0]
    assert "colocated_variants" in rec
    cv = rec["colocated_variants"][0]
    assert "pathogenic" in cv["clin_sig"]
    assert cv["clin_sig_allele"] == "T:pathogenic"


def test_clinvar_omim_cross_references_and_frequencies_surfaced():
    cv = _run({"rsid": "rs6025"})["data"][0]["colocated_variants"][0]
    assert cv["var_synonyms"]["ClinVar"] == ["VCV000000642"]
    assert cv["var_synonyms"]["OMIM"] == [612309.0001]
    assert cv["frequencies"] == {"T": {"gnomade": 0.02186}}
    assert cv["pubmed"] == [7910348, 8164741]


def test_colocated_cap_is_disclosed_not_silent():
    rec = _run({"rsid": "rs6025"})["data"][0]
    assert rec["colocated_variants_total"] == 1
    assert rec["colocated_variants_truncated"] is False


def test_prediction_carries_the_residue_position():
    pred = _run({"rsid": "rs6025"})["data"][0]["predictions"][0]
    assert pred["protein_start"] == 534
    assert pred["protein_end"] == 534
    assert pred["amino_acids"] == "R/Q"


def test_source_no_longer_omits_colocated_or_protein_position():
    src = _SRC.read_text()
    assert "colocated_variants" in src
    assert 'tc.get("protein_start")' in src
    assert "colocated_variants_truncated" in src
