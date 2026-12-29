"""MHC Motif Atlas must find the allele the caller named, whatever its species.

Two defects, both measured live on 2026-12-29:

1. The wrapper upper-cased the allele before comparing it to the atlas's own
   Allele column, which writes every non-human allele in mixed case. "H2-Kb"
   became "H2-KB" and the tool answered "No ligands found for allele 'H2-KB'"
   for an allele with 8,098 ligands in the table -- and echoed back a spelling
   the caller never sent. The same silence covered cattle (BoLA_DRB3_*, 2,278
   ligands) and chicken (Gaga_BLB*, 2,261): 28 of the atlas's 237 alleles and
   99,441 of its 1,087,972 peptide rows.

2. The atlas's two class II tables disagree with each other: the peptide table
   keys on "DRB1_01_01" and MHC_II_sequences.txt on "DRB1*01:01". Looking the
   peptide-table code up in the sequence table therefore never matched, so
   every class II include_sequence request reported "No MHC protein sequence
   found" for an allele whose sequence is on file.

Standard nomenclature, which is what every sibling HLA tool answers in
(VDJdb's ``mhc.a``, IEDB's ``mhc_restriction``), is accepted too.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mhcmotifatlas_tool import MHCMotifAtlasTool

pytestmark = pytest.mark.unit

_CLASS_I_PEPTIDES = (
    "Allele\tPeptide\n"
    "A0201\tALFTKVLENV\n"
    "A0201\tGILGFVFTL\n"
    "H2-Kb\tVIFSYVLGV\n"
    "H2-Kb\tSIINFEKL\n"
)
_CLASS_II_PEPTIDES = (
    "Allele\tPeptide\tCore\n"
    "DRB1_01_01\tAAAAAKAAKYGLVPGVGVAPG\tYGLVPGVGV\n"
    "BoLA_DRB3_001_01\tNHINVELSLLGKKKKR\tVELSLLGKK\n"
    "DPA1_01_03__DPB1_04_01\tEKVLTQSPATLSVSPG\tLTQSPATLS\n"
)
_CLASS_II_SEQUENCES = (
    "Allele\tSequence\n"
    "DRB1*01:01\tMVCLKLPGGSCMTALTVTLMVLSSPLALAG\n"
    "DPA1*01:03\tMRPEDRMFHIRAVILRALSLAFLLSLRGAG\n"
    "DPB1*04:01\tMMVLQVSAAPRTVALTALLMVLLTSVVQGR\n"
)


def _tool() -> MHCMotifAtlasTool:
    return MHCMotifAtlasTool({"name": "mhcmotif_test"})


def _resp(text: str) -> MagicMock:
    r = MagicMock()
    r.status_code = 200
    r.text = text
    return r


def _patch(*texts):
    return patch(
        "tooluniverse.mhcmotifatlas_tool.request_with_retry",
        side_effect=[_resp(text) for text in texts],
    )


def test_a_mouse_class_i_allele_is_not_reported_as_absent() -> None:
    with _patch(_CLASS_I_PEPTIDES):
        result = _tool().run({"allele": "H2-Kb", "mhc_class": "I", "limit": 10})

    assert result["status"] == "success", result.get("error")
    assert result["data"]["allele"] == "H2-Kb"
    assert result["metadata"]["total_matches"] == 2


def test_a_cattle_class_ii_allele_is_not_reported_as_absent() -> None:
    with _patch(_CLASS_II_PEPTIDES):
        result = _tool().run(
            {"allele": "BoLA_DRB3_001_01", "mhc_class": "II", "limit": 10}
        )

    assert result["status"] == "success", result.get("error")
    assert result["data"]["allele"] == "BoLA_DRB3_001_01"


def test_standard_nomenclature_resolves_to_the_atlas_code() -> None:
    with _patch(_CLASS_I_PEPTIDES):
        result = _tool().run({"allele": "HLA-A*02:01", "mhc_class": "I", "limit": 10})

    assert result["status"] == "success", result.get("error")
    assert result["data"]["allele"] == "A0201"
    assert result["metadata"]["requested_allele"] == "HLA-A*02:01"
    assert result["metadata"]["resolved_allele"] == "A0201"
    assert len(result["data"]["peptides"]) == 2


def test_a_four_field_allele_resolves_to_its_two_field_atlas_code() -> None:
    with _patch(_CLASS_I_PEPTIDES):
        result = _tool().run(
            {"allele": "HLA-A*02:01:01:01", "mhc_class": "I", "limit": 10}
        )

    assert result["status"] == "success", result.get("error")
    assert result["data"]["allele"] == "A0201"


def test_a_class_ii_sequence_on_file_is_found() -> None:
    with _patch(_CLASS_II_PEPTIDES, _CLASS_II_SEQUENCES):
        result = _tool().run(
            {
                "allele": "DRB1_01_01",
                "mhc_class": "II",
                "limit": 1,
                "include_sequence": True,
            }
        )

    assert result["status"] == "success", result.get("error")
    assert result["metadata"]["sequence_found"] is True, result["metadata"][
        "sequence_error"
    ]
    assert result["data"]["sequence"].startswith("MVCLKLPGG")
    assert result["data"]["sequence_chains"] == [
        {"allele": "DRB1*01:01", "sequence": "MVCLKLPGGSCMTALTVTLMVLSSPLALAG"}
    ]


def test_a_class_ii_heterodimer_reports_both_chains() -> None:
    with _patch(_CLASS_II_PEPTIDES, _CLASS_II_SEQUENCES):
        result = _tool().run(
            {
                "allele": "DPA1_01_03__DPB1_04_01",
                "mhc_class": "II",
                "limit": 1,
                "include_sequence": True,
            }
        )

    assert result["status"] == "success", result.get("error")
    assert [c["allele"] for c in result["data"]["sequence_chains"]] == [
        "DPA1*01:03",
        "DPB1*04:01",
    ]
    assert all(c["sequence"] for c in result["data"]["sequence_chains"])
    assert result["data"]["sequence"] is None


def test_an_allele_the_atlas_does_not_hold_still_errors() -> None:
    with _patch(_CLASS_I_PEPTIDES):
        result = _tool().run({"allele": "HLA-A*99:99", "mhc_class": "I", "limit": 10})

    assert result["status"] == "error"
    assert result["requested_allele"] == "HLA-A*99:99"
    assert "A9999" in result["tried"]
