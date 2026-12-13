"""SKEMPI must surface the experimental method and the PDB-numbered mutation.

SKEMPI 2.0 records the experimental ``Method`` (SPR, ITC, fluorescence, ...)
on every row and gives each substitution in two numberings: the ``cleaned``
form the tool already returned, and ``Mutation(s)_PDB`` in the PDB author
numbering that maps onto the deposited structure the record is keyed on.
Both were parsed out of the CSV header's reach and dropped: a measured
ground-truth value arrived with no provenance of how it was measured, and a
caller holding the ``pdb_id`` could not line the mutation up with that
structure. This guards the real 1CSE row against that regression.
"""

import pytest

from tooluniverse.skempi_tool import _parse_row

pytestmark = pytest.mark.unit


# A verbatim SKEMPI 2.0 record (1CSE, Leu->Gly), keyed by the real CSV headers.
_ROW_1CSE = {
    "#Pdb": "1CSE_E_I",
    "Mutation(s)_PDB": "LI45G",
    "Mutation(s)_cleaned": "LI38G",
    "iMutation_Location(s)": "COR",
    "Affinity_mut_parsed": "5.26E-11",
    "Affinity_wt_parsed": "1.12E-12",
    "Reference": "9048543",
    "Protein 1": "Subtilisin Carlsberg",
    "Protein 2": "Eglin c",
    "Temperature": "294",
    "Method": "IASP",
}


def test_method_is_surfaced():
    parsed = _parse_row(_ROW_1CSE)
    assert "method" in parsed, "experimental Method column dropped"
    assert parsed["method"] == "IASP"


def test_pdb_numbered_mutation_is_surfaced():
    parsed = _parse_row(_ROW_1CSE)
    assert "mutations_pdb" in parsed, "Mutation(s)_PDB column dropped"
    assert parsed["mutations_pdb"] == ["LI45G"]
    # The cleaned numbering is still returned alongside, unchanged.
    assert parsed["mutations"] == ["LI38G"]
