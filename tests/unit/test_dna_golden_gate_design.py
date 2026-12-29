"""Overhang spacing in DNA_golden_gate_design.

Two 4-bp overhangs one base apart are the dominant mis-ligation in Golden Gate,
so every pair must differ by at least 2 bp, each against the others and against
their reverse complements: junction A's top strand anneals both to B's bottom
strand, with hamming(A, B) mismatches, and to B's top strand, with
hamming(A, rc(B)). The third form, hamming(rc(A), B), is the same number,
because reverse complement preserves distance.

The threshold below is measured rather than chosen: 25 overhangs, so 24 parts,
is the most this criterion admits over all 4-bp sequences.
"""

import itertools

import pytest

from tooluniverse.dna_tools import DNATool

WELL_SPACED_CEILING = 24


def _rev_comp(seq: str) -> str:
    return seq.translate(str.maketrans("ATGC", "TACG"))[::-1]


def _hamming(a: str, b: str) -> int:
    return sum(x != y for x, y in zip(a, b))


def _violations(overhangs):
    return [
        (a, b)
        for a, b in itertools.combinations(overhangs, 2)
        if _hamming(a, b) < 2 or _hamming(a, _rev_comp(b)) < 2
    ]


def _design(n_parts):
    tool = DNATool.__new__(DNATool)
    result = tool._golden_gate_design(
        {"parts": ["ATGCAATCGTTAGCTAGGCA"] * n_parts, "enzyme": "BsaI"}
    )
    assert result["status"] == "success", result.get("error")
    return result["data"]


@pytest.mark.unit
def test_a_small_assembly_gets_overhangs_at_least_two_bases_apart():
    """The three-part BsaI case from the report."""
    tool = DNATool.__new__(DNATool)
    parts = [
        "ATGGCTAGCAAAGGAGAAGAACTTTTCACT",
        "GGTGGCGGATCCGGTGGCGGATCC",
        "ACCGAGCTCAATCGTAAGCTTGCA",
    ]
    res = tool._golden_gate_design({"parts": parts, "enzyme": "BsaI"})
    assert res["status"] == "success"
    overhangs = res["data"]["overhangs"]
    assert len(overhangs) == 4
    assert not any(a == _rev_comp(a) for a in overhangs)
    assert _violations(overhangs) == []
    assert "at least 2 bp" not in res["data"]["protocol_note"]


@pytest.mark.unit
@pytest.mark.parametrize("n_parts", [2, 5, 10, 11, 15, 20, WELL_SPACED_CEILING])
def test_every_assembly_up_to_the_ceiling_is_fully_screened(n_parts):
    """11 parts used to drop to 1-bp-apart overhangs; only the written list ran out."""
    data = _design(n_parts)
    overhangs = data["overhangs"]
    assert len(overhangs) == n_parts + 1
    assert len(set(overhangs)) == len(overhangs), "an overhang was reused"
    assert not any(a == _rev_comp(a) for a in overhangs)
    assert _violations(overhangs) == [], (
        f"{n_parts} parts: {len(_violations(overhangs))} pairs under 2 bp"
    )
    assert len(data["parts_with_overhangs"]) == n_parts
    assert "at least 2 bp" not in data["protocol_note"]


@pytest.mark.unit
def test_the_first_overhangs_come_from_the_written_list_in_order():
    """An assembly the list already covered must pick what it picked before."""
    assert _design(3)["overhangs"] == ["AAAC", "AACG", "AAGT", "ACAG"]


@pytest.mark.unit
def test_past_the_ceiling_it_says_so_instead_of_pretending():
    """Above 24 parts no 4-bp set satisfies the rule, so the answer must warn."""
    data = _design(WELL_SPACED_CEILING + 1)
    assert len(data["overhangs"]) == WELL_SPACED_CEILING + 2
    note = data["protocol_note"]
    assert "at least 2 bp" in note
    assert "two steps" in note
    # The warning is not idle: pairs below 2 bp really are present up there.
    assert _violations(data["overhangs"])
