"""Melting temperatures under real PCR salt, and degenerate recognition sites.

Two defects found by calculating against an independent implementation
(Biopython's MeltingTemp, saltcorr 6/7) and by reading the site scanner:

1. ``_calc_tm_nn`` returned the SantaLucia 1998 value as published, i.e. at
   1 M Na+. A PCR buffer holds ~50 mM monovalent cation, where the same oligo
   melts 11-20 degrees lower, so DNA_primer_design reported 66.2 C for the M13
   forward primer (real Tm ~51 C) and chose primers for tm_target=60 that melt
   near 48 C.
2. DNA_find_restriction_sites searched the forward strand with a literal string
   match unless the recognition site contained an N, so every other degenerate
   site (ApoI RAATTY, AflIII ACRYGT, AvaI CYCGRG, ...) reported zero sites on
   sequences it really cuts.
"""

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse import dna_tools
from tooluniverse.dna_tools import DNATool

pytestmark = pytest.mark.unit


def _tool(operation):
    return DNATool(
        {"name": f"DNA_{operation}", "fields": {"operation": operation}, "parameter": {}}
    )


# Reference values from Biopython MeltingTemp (DNA_NN3, Na=50 mM, saltcorr=6,
# dnac1=250/dnac2=0) minus the 2.4 C offset of that call's CT convention
# (dnac1 alone, versus the CT/4 of a non-self-complementary duplex used here).
_REFERENCE_TM_50MM = {
    "GTAAAACGACGGCCAGT": 51.2,
    "CAGGAAACAGCTATGAC": 45.1,
    "ATGCGTACGTAGCTAGCTAGG": 54.8,
    "GCGCGCGCGCGCGCGC": 76.6,
    "ATTTATATATTTATAAATTTA": 27.0,
}


@pytest.mark.parametrize("primer,expected", sorted(_REFERENCE_TM_50MM.items()))
def test_tm_is_reported_for_pcr_salt_not_1_molar(primer, expected):
    tool = _tool("primer_design")
    tm = tool._calc_tm_nn(primer)
    assert abs(tm - expected) < 1.0, f"{primer}: {tm} C, expected ~{expected} C"
    # The published 1 M Na+ value is still available, and is far higher.
    uncorrected = tool._calc_tm_nn(primer, salt_mm=0)
    assert uncorrected - tm > 8.0


def test_primer_design_reports_the_conditions_and_honours_salt():
    sequence = ("ATGCGTAAAGGAGAAGAACTTTTCACTGGAGTTGTCCCAATTCTTGTTGAATTAGATGGT"
               "GATGTTAATGGGCACAAATTTTCTGTCAGTGGAGAGGGTGAAGGTGATGCAACATACGGA"
               "AAACTTACCCTTAAATTTATTTGCACTACTGGAAAACTACCTGTTCCATGGCCAACACTT"
               "GTCACTACTTTCTCTTATGGTGTTCAATGCTTTTCAAGATACCCAGATCATATGAAACAG") * 2
    tool = _tool("primer_design")
    low = tool.run({"sequence": sequence, "product_size_min": 150})
    assert low["status"] == "success", low
    conditions = low["data"]["tm_conditions"]
    assert conditions["monovalent_salt_mM"] == 50.0
    assert conditions["primer_conc_nM"] == 250.0

    high = tool.run(
        {"sequence": sequence, "product_size_min": 150, "salt_mm": 1000}
    )
    assert high["status"] == "success", high
    assert high["data"]["tm_conditions"]["monovalent_salt_mM"] == 1000.0
    # Same template, more salt: the reported Tm of the chosen forward primer
    # cannot be the same number.
    assert (
        high["data"]["forward_primer"]["tm"] != low["data"]["forward_primer"]["tm"]
    )


def test_degenerate_recognition_site_is_found_on_the_forward_strand(monkeypatch):
    """A site with R/Y/W (no N) must be matched as IUPAC, not literally."""
    # ApoI, a real NEB enzyme absent from the curated table; registered here so
    # the test does not depend on the optional Biopython install.
    monkeypatch.setitem(dna_tools.NEB_ENZYMES, "ApoI", "RAATTY")
    monkeypatch.setitem(dna_tools.NEB_CUT_OFFSETS, "ApoI", 1)
    # GAATTC at offset 4 and AAATTT at offset 15 both read as R-AATT-Y.
    sequence = "GGGGAAATTCGGGGCAAATTTGGGG"
    assert [m.start() for m in re.finditer("(?=[AG]AATT[CT])", sequence)] == [4, 15]
    result = _tool("find_restriction_sites").run(
        {"sequence": sequence, "enzymes": ["ApoI"]}
    )
    assert result["status"] == "success", result
    apoi = result["data"]["enzymes_with_sites"]["ApoI"]
    assert apoi["num_cuts"] == 2, apoi
    assert apoi["cut_sites"] == [5, 16], apoi


def test_circular_sequence_reports_a_site_spanning_the_origin():
    # GGATCC split across the origin: the sequence ends in GGA and starts TCC.
    sequence = "TCCAAGCTTACGTACGTACGTACGTACGTACGTACGTACGTACGTGGA"
    linear = _tool("find_restriction_sites").run(
        {"sequence": sequence, "enzymes": ["BamHI"]}
    )
    assert linear["data"]["enzymes_with_sites"]["BamHI"]["num_cuts"] == 0
    circular = _tool("find_restriction_sites").run(
        {"sequence": sequence, "enzymes": ["BamHI"], "circular": True}
    )
    bam = circular["data"]["enzymes_with_sites"]["BamHI"]
    assert bam["num_cuts"] == 1, bam
    assert bam["cut_sites"] == [len(sequence) - 2], bam


def test_circular_is_declared_in_the_schema():
    """An argument the code reads must be visible to the agent calling it."""
    import json

    config = json.loads(
        (
            Path(__file__).parent.parent.parent
            / "src/tooluniverse/data/dna_tools.json"
        ).read_text()
    )
    by_name = {t["name"]: t for t in config}
    sites = by_name["DNA_find_restriction_sites"]["parameter"]["properties"]
    assert "circular" in sites
    primer = by_name["DNA_primer_design"]["parameter"]["properties"]
    for declared in ("gc_min", "gc_max", "salt_mm", "primer_conc_nm"):
        assert declared in primer, declared
