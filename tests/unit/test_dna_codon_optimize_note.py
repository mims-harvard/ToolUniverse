"""Unit test for DNA_codon_optimize table provenance note."""

import pytest

from tooluniverse.dna_tools import DNATool


@pytest.mark.unit
def test_codon_optimize_note_identifies_builtin_table():
    tool = DNATool.__new__(DNATool)
    res = tool._codon_optimize({"sequence": "HIR", "species": "ecoli"})
    assert res["status"] == "success"
    note = res["data"]["cai_note"]
    assert "CAI = 1.0 is expected" in note
    assert "built-in static preferred-codon table for ecoli" in note
    assert "CodonUsage_get_optimal_codons" in note
