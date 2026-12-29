"""DNA_codon_optimize must pick the codon its own note claims it picks.

The note says "highest-frequency codon", and CodonUsage_get_optimal_codons reads
that same choice live. The codons asserted here were counted over the RefSeq
reference coding sequences: GCF_000005845.2 for E. coli K-12 (4317 CDS,
1,337,701 codons) and GCF_000146045.2 for S. cerevisiae (6027 CDS, 2,935,661
codons). A note on its own cannot be the test, because a wrong table satisfies
any wording.
"""

import pytest

from tooluniverse.dna_tools import CAI_REFERENCE, CODON_FREQ_TABLES, DNATool

# amino acid -> (top codon, its measured share, runner-up, the runner-up's share)
ECOLI_TOP = {
    "H": ("CAT", 0.569, "CAC", 0.431),
    "I": ("ATT", 0.509, "ATC", 0.422),
    "R": ("CGC", 0.401, "CGT", 0.384),
    "K": ("AAA", 0.767, "AAG", 0.233),
    "A": ("GCG", 0.357, "GCC", 0.270),
    "F": ("TTT", 0.573, "TTC", 0.427),
    "G": ("GGC", 0.406, "GGT", 0.338),
    "Y": ("TAT", 0.568, "TAC", 0.432),
    "D": ("GAT", 0.626, "GAC", 0.374),
}
YEAST_TOP = {
    "K": ("AAA", 0.585, "AAG", 0.415),
    "H": ("CAT", 0.643, "CAC", 0.357),
    "I": ("ATT", 0.461, "ATA", 0.280),
    "R": ("AGA", 0.475, "AGG", 0.213),
}
SPECIES = [("ecoli", ECOLI_TOP), ("yeast", YEAST_TOP)]


@pytest.mark.unit
@pytest.mark.parametrize("species,expected", SPECIES)
def test_the_table_holds_the_codon_counted_most_often(species, expected):
    """The preferred codon must be the one counted most often in that genome."""
    for amino_acid, (codon, share, runner_up, runner_share) in expected.items():
        assert CODON_FREQ_TABLES[species][amino_acid] == codon, (
            f"{species} {amino_acid}: the table says "
            f"{CODON_FREQ_TABLES[species][amino_acid]}, but {codon} is used in "
            f"{share:.3f} of this amino acid's codons against {runner_share:.3f} "
            f"for {runner_up}"
        )


@pytest.mark.unit
@pytest.mark.parametrize("species,expected", SPECIES)
def test_the_chosen_codon_is_the_one_cai_scores_as_one(species, expected):
    """Otherwise cai_note's promise that CAI is 1.0 by construction is false."""
    for amino_acid, (codon, _share, runner_up, _runner_share) in expected.items():
        assert CAI_REFERENCE[species][codon] == 1.0, (
            f"{species} {amino_acid}: CAI_REFERENCE scores {codon} at "
            f"{CAI_REFERENCE[species][codon]}, not 1.0"
        )
        assert CAI_REFERENCE[species][runner_up] < 1.0, (
            f"{species} {amino_acid}: {runner_up} also scores 1.0, so the "
            "synonymous group has two maxima"
        )


@pytest.mark.unit
def test_optimizing_a_peptide_returns_those_codons():
    """Through the tool, not only through the table it reads."""
    tool = DNATool.__new__(DNATool)
    res = tool._codon_optimize({"sequence": "HIRK", "species": "ecoli"})
    assert res["status"] == "success"
    assert res["data"]["optimized_dna"] == "CATATTCGCAAA"
    assert res["data"]["cai"] == 1.0

    res = tool._codon_optimize({"sequence": "K", "species": "yeast"})
    assert res["status"] == "success"
    assert res["data"]["optimized_dna"] == "AAA"


@pytest.mark.unit
def test_the_note_says_which_count_the_codon_came_from():
    """A reader must be able to tell which of the two counts was used."""
    tool = DNATool.__new__(DNATool)
    note = tool._codon_optimize({"sequence": "HIR", "species": "ecoli"})["data"][
        "cai_note"
    ]
    # dna_tools.json's return_schema quotes this opening as the measured value.
    assert note.startswith(
        "CAI = 1.0 is expected: this tool selects the highest-frequency codon "
        "for each amino acid"
    )
    # Genome-wide, not highly expressed: that distinction decides every entry.
    assert "whole coding genome rather than among highly expressed genes" in note
    assert "CodonUsage_get_optimal_codons" in note
