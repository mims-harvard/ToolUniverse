"""Sequence tools must not change their answer when a sequence is line-wrapped,
and Sequence_gc_content must not report a GC% for a protein.

FASTA from Ensembl, NCBI and UniProt is wrapped at 60-80 characters. A 30 nt
DNA sequence split over three lines was reported by Sequence_stats as a
*Protein* with a molecular weight (the two newlines failed the DNA alphabet
check), Sequence_gc_content gave 56.25% instead of 60.0% (newlines in the
denominator), and Sequence_count_residues shifted every 1-based position after
the first line break. A protein (TP53) passed to Sequence_gc_content returned
status success with "GC 8.71%" from its cysteines and glycines.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.sequence_analyze_tool import SequenceAnalyzeTool

pytestmark = pytest.mark.unit

FLAT = "ATGCGCGCATGCGCATATGCGCGCGCATAT"
WRAPPED = "ATGCGCGCAT\nGCGCATATGC\r\nGCGCGC ATAT"


def _tool():
    return SequenceAnalyzeTool({"name": "sequence_line_break_test", "fields": {}})


def test_stats_wrapped_dna_is_still_dna():
    """Line breaks and spaces inside a sequence do not change its detected type."""
    result = _tool().run({"operation": "stats", "sequence": WRAPPED})
    assert result["status"] == "success"
    assert result["data"]["sequence_type"] == "DNA"
    assert result["data"]["length"] == 30
    assert result["data"]["gc_percent"] == 60.0


def test_gc_content_ignores_line_breaks():
    """GC% of a wrapped sequence equals GC% of the same sequence on one line."""
    flat = _tool().run({"operation": "gc_content", "sequence": FLAT})["data"]
    wrapped = _tool().run({"operation": "gc_content", "sequence": WRAPPED})["data"]
    assert flat["gc_percent"] == 60.0
    assert wrapped == flat


def test_count_residues_positions_ignore_line_breaks():
    """1-based positions refer to the sequence, not to the text with newlines."""
    flat = _tool().run(
        {"operation": "count_residues", "sequence": FLAT, "residue": "T"}
    )
    wrapped = _tool().run(
        {"operation": "count_residues", "sequence": WRAPPED, "residue": "T"}
    )
    assert wrapped["data"]["positions_1based"] == flat["data"]["positions_1based"]
    assert wrapped["data"]["sequence_length"] == 30


def test_reverse_complement_accepts_wrapped_dna():
    """A wrapped DNA sequence is reverse-complemented, not rejected."""
    result = _tool().run({"operation": "reverse_complement", "sequence": WRAPPED})
    assert result["status"] == "success"
    assert result["data"]["reverse_complement"] == "ATATGCGCGCGCATATGCGCATGCGCGCAT"


def test_gc_content_rejects_protein():
    """A protein has no GC content; the tool says so instead of returning a number."""
    result = _tool().run(
        {"operation": "gc_content", "sequence": "MEEPQSDPSVEPPLSQETFSDLWKLLPENNV"}
    )
    assert result["status"] == "error"
    assert "nucleotide" in result["error"].lower()
