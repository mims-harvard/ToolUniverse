"""SMILES_verify invented hydrogens and weighed most elements as nothing.

SMILES_verify parses SMILES in pure Python, so every number it reports can be
checked exactly. Two classes of wrong answer, both returned as
``status: success``:

1. Every aromatic atom was given one extra bond order for the ring's
   delocalised double bond. An aromatic sulfur, and an aromatic nitrogen with
   three written bonds, carry a lone pair into the ring instead, so the extra
   bond order pushed them onto their next standard valence and invented a
   hydrogen. Measured on this tree before the fix::

       c1ccsc1                     -> C4H5S,      85.144  (thiophene is C4H4S, 84.14)
       c1cscn1                     -> C3H4NS      (thiazole is C3H3NS)
       c1ccc2sccc2c1               -> C8H7S       (benzothiophene is C8H6S)
       Cn1c(=O)c2c(ncn2C)n(C)c1=O  -> C8H13N4O2, 197.218  (caffeine is C8H10N4O2, 194.19)

2. ``ATOMIC_WEIGHTS`` held ten elements and ``ATOMIC_WEIGHTS.get(sym, 0.0)``
   weighed every other one as nothing, while the formula string named it. So
   the molecular weight was short by the whole mass of those atoms, with
   nothing saying so::

       C[Se]C        -> C2H6Se,    30.07   (109.03)
       [Na+].[Cl-]   -> ClNa,      35.45   (58.44)
       N.N.Cl[Pt]Cl  -> H6Cl2N2Pt, 104.962 (300.05)
       C[Si](C)(C)C  -> C4H12Si,   60.14   (88.22)
       OB(O)c1ccccc1 -> C6H7BO2,   111.12  (121.93)
       [Fe]          -> Fe,        0.0

   The weights now come from PubChem's own periodic table, and boron -- which
   the SMILES organic subset writes bare -- also gets its valence electrons
   and its standard valence.
"""

import pytest

from tooluniverse.smiles_verify_tool import SMILESVerifyTool

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def tool():
    return SMILESVerifyTool(
        {
            "name": "SMILES_verify",
            "type": "SMILESVerifyTool",
            "parameter": {"type": "object", "properties": {}, "required": ["smiles"]},
        }
    )


# (name, SMILES, formula, molecular weight)
KNOWN = [
    ("benzene", "c1ccccc1", "C6H6", 78.11),
    ("thiophene", "c1ccsc1", "C4H4S", 84.14),
    ("thiazole", "c1cscn1", "C3H3NS", 85.12),
    ("benzothiophene", "c1ccc2sccc2c1", "C8H6S", 134.20),
    ("caffeine", "Cn1c(=O)c2c(ncn2C)n(C)c1=O", "C8H10N4O2", 194.19),
    ("pyridine", "c1ccncc1", "C5H5N", 79.10),
    ("furan", "c1ccoc1", "C4H4O", 68.07),
    ("pyrrole", "c1cc[nH]c1", "C4H5N", 67.09),
    ("aspirin", "CC(=O)Oc1ccccc1C(=O)O", "C9H8O4", 180.16),
    ("naphthalene", "c1ccc2ccccc2c1", "C10H8", 128.17),
    ("dimethyl selenide", "C[Se]C", "C2H6Se", 109.03),
    ("sodium chloride", "[Na+].[Cl-]", "ClNa", 58.44),
    ("cisplatin", "N.N.Cl[Pt]Cl", "H6Cl2N2Pt", 300.05),
    ("tetramethylsilane", "C[Si](C)(C)C", "C4H12Si", 88.22),
    ("phenylboronic acid", "OB(O)c1ccccc1", "C6H7BO2", 121.93),
    (
        "bortezomib",
        "CC(C)CC(NC(=O)C(Cc1ccccc1)NC(=O)c1cncnc1)B(O)O",
        "C19H25BN4O4",
        384.24,
    ),
]


@pytest.mark.parametrize(
    "name, smiles, formula, weight", KNOWN, ids=[c[0] for c in KNOWN]
)
def test_formula_and_weight_match_the_molecule(tool, name, smiles, formula, weight):
    result = tool.run({"smiles": smiles})
    assert result["status"] == "success", result.get("error")
    assert result["data"]["molecular_formula"] == formula
    assert result["data"]["molecular_weight"] == pytest.approx(weight, abs=0.05)


def test_an_aromatic_sulfur_carries_no_hydrogen(tool):
    assert tool.run({"smiles": "c1ccsc1"})["data"]["h_count"] == 4


def test_a_trisubstituted_aromatic_nitrogen_carries_no_hydrogen(tool):
    assert tool.run({"smiles": "Cn1c(=O)c2c(ncn2C)n(C)c1=O"})["data"]["h_count"] == 10


def test_an_aromatic_carbon_still_gets_its_hydrogen(tool):
    """The guard must not take the ring double bond away from benzene."""
    assert tool.run({"smiles": "c1ccccc1"})["data"]["h_count"] == 6


def test_every_element_has_a_weight(tool):
    from tooluniverse.smiles_verify_tool import ATOMIC_WEIGHTS

    assert len(ATOMIC_WEIGHTS) >= 118
    for symbol in ("B", "Si", "Se", "Na", "K", "Fe", "Pt", "Au", "U"):
        assert ATOMIC_WEIGHTS[symbol] > 0


def test_a_valence_electron_count_it_cannot_give_is_null_and_said_so(tool):
    data = tool.run({"smiles": "C[Se]C"})["data"]
    assert data["valence_electrons"] is None
    assert "Se" in data["valence_electrons_note"]


def test_boron_gets_its_valence_electrons(tool):
    data = tool.run({"smiles": "OB(O)c1ccccc1"})["data"]
    assert data["valence_electrons"] == 46
    assert "valence_electrons_note" not in data
