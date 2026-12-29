"""Converting nM to uM was refused for needing a molar mass it does not need.

``SolutionPrep_calculate(operation="concentration_convert")`` routed every
conversion through grams per litre, so a conversion that stays inside the
amount-per-volume family (M, mM, uM, nM -- the commonest conversion at a
bench) failed with "molar_mass is required to convert between molar and mass
units", which is not true of it. Conversions inside the mass family (mg/mL to
ug/mL) worked without one, so the refusal was not even consistent.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.scientific_calculator_tools import ScientificCalculatorTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"


def _tool():
    tools = json.loads((DATA / "scientific_calculator_tools.json").read_text("utf-8"))
    return ScientificCalculatorTool(
        next(t for t in tools if t["name"] == "SolutionPrep_calculate")
    )


def _convert(**kwargs):
    return _tool().run(dict(operation="concentration_convert", **kwargs))


@pytest.mark.parametrize(
    "value,from_unit,to_unit,expected",
    [
        (1.0, "M", "mM", 1000.0),
        (250.0, "nM", "uM", 0.25),
        (250.0, "mM", "nM", 250_000_000.0),
        (250.0, "\u00b5M", "nM", 250_000.0),
        (5.0, "uM", "M", 5e-6),
    ],
)
def test_amount_per_volume_units_convert_with_no_molar_mass(
    value, from_unit, to_unit, expected
):
    result = _convert(value=value, from_unit=from_unit, to_unit=to_unit)
    assert result["status"] == "success", result
    data = result.get("data", result)
    assert data["result"] == pytest.approx(expected, rel=1e-9)


def test_a_molar_conversion_reports_the_amount_per_litre_it_went_through():
    data = _convert(value=250.0, from_unit="nM", to_unit="uM").get("data", {})
    assert data["mol_per_l"] == pytest.approx(250e-9, rel=1e-9)
    assert "no molar mass is needed" in data["note"]


def test_crossing_between_amount_and_mass_still_asks_for_the_molar_mass():
    result = _convert(value=1.0, from_unit="M", to_unit="g/L")
    assert result["status"] == "error"
    assert "molar_mass" in result["error"]


def test_crossing_with_a_molar_mass_is_unchanged():
    result = _convert(value=1.0, from_unit="M", to_unit="g/L", molar_mass=58.44)
    data = result.get("data", result)
    assert data["result"] == pytest.approx(58.44, rel=1e-9)
