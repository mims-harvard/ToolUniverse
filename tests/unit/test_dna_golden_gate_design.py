"""Unit tests for overhang spacing in DNA_golden_gate_design."""

import pytest

from tooluniverse.dna_tools import DNATools


def _rev_comp(seq: str) -> str:
    return seq.translate(str.maketrans("ATGC", "TACG"))[::-1]


def _hamming(a: str, b: str) -> int:
    return sum(x != y for x, y in zip(a, b))


@pytest.mark.unit
def test_golden_gate_design_avoids_single_base_overhang_pairs():
    tool = DNATools.__new__(DNATools)
    parts = [
        "ATGGCTAGCAAAGGAGAAGAACTTTTCACT",
        "GGTGGCGGATCCGGTGGCGGATCC",
        "ACCGAGCTCAATCGTAAGCTTGCA",
    ]
    res = tool._golden_gate_design({"parts": parts, "enzyme": "BsaI"})
    assert res["status"] == "success"
    overhangs = res["data"]["overhangs"]
    assert len(overhangs) == 4
    for i, a in enumerate(overhangs):
        assert a != _rev_comp(a)
        for b in overhangs[i + 1 :]:
            assert _hamming(a, b) >= 2, f"{a} and {b} differ by <2 bp"
            assert _hamming(a, _rev_comp(b)) >= 2, f"{a} and rc({b}) differ by <2 bp"
    assert "not screened" not in res["data"]["protocol_note"]


@pytest.mark.unit
def test_golden_gate_design_warns_when_exceeding_well_spaced_subset():
    tool = DNATools.__new__(DNATools)
    # 12 parts requires 13 overhangs, above the 11-overhang >=2-bp subset.
    parts = ["ATGCAATCGTTAGCTAGGCA"] * 12
    res = tool._golden_gate_design({"parts": parts, "enzyme": "BsaI"})
    assert res["status"] == "success"
    assert len(res["data"]["overhangs"]) == 13
    assert "differing by 1 bp" in res["data"]["protocol_note"]
