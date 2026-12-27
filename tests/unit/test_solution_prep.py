"""Unit tests for the solution-preparation operations of ScientificCalculatorTool
(SolutionPrep_calculate): dilution (C1V1=C2V2), molarity relations, buffer pH
(Henderson-Hasselbalch), and concentration unit conversion.

Pure arithmetic, no network. Each value is hand-checkable from the defining
relation.
"""

import json
import os

import pytest

from tooluniverse.scientific_calculator_tools import ScientificCalculatorTool

pytestmark = pytest.mark.unit

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "src",
    "tooluniverse",
    "data",
)


@pytest.fixture(scope="module")
def tool():
    with open(os.path.join(DATA_DIR, "scientific_calculator_tools.json")) as fh:
        configs = json.load(fh)
    (config,) = [c for c in configs if c["name"] == "SolutionPrep_calculate"]
    return ScientificCalculatorTool(config)


def run(tool, op, **kw):
    return tool.run({"operation": op, **kw})


def test_dilution_solves_the_missing_value(tool):
    # C1=1000, C2=50, V2=100 -> V1 = 50*100/1000 = 5; diluent = 95.
    d = run(tool, "dilution", c1=1000, c2=50, v2=100)["data"]
    assert d["v1"] == pytest.approx(5.0)
    assert d["stock_volume"] == pytest.approx(5.0)
    assert d["diluent_to_add"] == pytest.approx(95.0)
    assert d["solved_for"] == "v1"
    # Solving for a different unknown.
    d2 = run(tool, "dilution", c1=1000, v1=5, v2=100)["data"]
    assert d2["c2"] == pytest.approx(50.0)


def test_dilution_requires_exactly_three(tool):
    assert run(tool, "dilution", c1=1000, c2=50)["status"] == "error"
    assert run(tool, "dilution", c1=1000, v1=1, c2=50, v2=100)["status"] == "error"


def test_molarity_both_directions(tool):
    # NaCl MW 58.44, 1 M, 0.5 L -> 0.5 mol -> 29.22 g.
    d = run(tool, "molarity", molar_mass=58.44, molarity=1, volume_l=0.5)["data"]
    assert d["moles"] == pytest.approx(0.5)
    assert d["mass_g"] == pytest.approx(29.22)
    # Reverse: 29.22 g in 0.5 L -> 1 M.
    d2 = run(tool, "molarity", molar_mass=58.44, mass_g=29.22, volume_l=0.5)["data"]
    assert d2["molarity"] == pytest.approx(1.0, abs=1e-4)


def test_molarity_insufficient_info(tool):
    assert run(tool, "molarity", volume_l=0.5)["status"] == "error"


def test_buffer_ph_henderson_hasselbalch(tool):
    # pKa 7.21 (phosphate), pH 7.4 -> ratio 10^0.19 = 1.5488; fraction base 0.6077.
    d = run(tool, "buffer_ph", pka=7.21, ph=7.4)["data"]
    assert d["ratio_base_over_acid"] == pytest.approx(1.548817, abs=1e-5)
    assert d["fraction_base"] == pytest.approx(0.607661, abs=1e-5)
    # Equal concentrations -> pH = pKa.
    eq = run(tool, "buffer_ph", pka=4.76, ratio=1.0)["data"]
    assert eq["ph"] == pytest.approx(4.76)


def test_buffer_prep_component_amounts(tool):
    # Acetate pKa 4.76, pH 5.0, 0.1 M total, 1 L.
    d = run(
        tool,
        "buffer_ph",
        pka=4.76,
        ph=5.0,
        total_concentration=0.1,
        volume_l=1.0,
        molar_mass_base=82.03,
        molar_mass_acid=60.05,
    )["data"]
    assert d["base_concentration"] + d["acid_concentration"] == pytest.approx(
        0.1, abs=1e-6
    )
    assert d["base_moles"] == pytest.approx(0.063474, abs=1e-5)
    assert d["base_mass_g"] == pytest.approx(0.063474 * 82.03, abs=1e-3)


def test_buffer_requires_exactly_one_of_ph_or_ratio(tool):
    assert run(tool, "buffer_ph", pka=7.0)["status"] == "error"
    assert run(tool, "buffer_ph", pka=7.0, ph=7.0, ratio=1.0)["status"] == "error"


def test_concentration_convert(tool):
    # 1 M NaCl (MW 58.44): g/L 58.44, % w/v 5.844, ppm 58440.
    assert run(
        tool,
        "concentration_convert",
        value=1,
        from_unit="M",
        to_unit="g/L",
        molar_mass=58.44,
    )["data"]["result"] == pytest.approx(58.44)
    assert run(
        tool,
        "concentration_convert",
        value=1,
        from_unit="M",
        to_unit="%",
        molar_mass=58.44,
    )["data"]["result"] == pytest.approx(5.844)
    assert run(
        tool,
        "concentration_convert",
        value=1,
        from_unit="M",
        to_unit="ppm",
        molar_mass=58.44,
    )["data"]["result"] == pytest.approx(58440.0)
    # 10 mg/mL glucose (MW 180.16) -> 55.5 mM.
    assert run(
        tool,
        "concentration_convert",
        value=10,
        from_unit="mg/mL",
        to_unit="mM",
        molar_mass=180.16,
    )["data"]["result"] == pytest.approx(55.506, abs=1e-2)
    # Mass/volume -> mass/volume needs no molar mass.
    assert run(
        tool, "concentration_convert", value=1, from_unit="g/L", to_unit="mg/mL"
    )["data"]["result"] == pytest.approx(1.0)


def test_concentration_convert_errors(tool):
    # Crossing molar<->mass without molar_mass is an error, not a silent guess.
    assert (
        run(tool, "concentration_convert", value=1, from_unit="M", to_unit="g/L")[
            "status"
        ]
        == "error"
    )
    assert (
        run(
            tool,
            "concentration_convert",
            value=1,
            from_unit="M",
            to_unit="furlongs",
            molar_mass=10,
        )["status"]
        == "error"
    )
