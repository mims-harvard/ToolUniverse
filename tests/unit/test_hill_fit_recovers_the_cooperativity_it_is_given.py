"""The Hill operation reported a cooperativity 25% away from the true one.

``EnzymeKinetics_calculate(operation="hill")`` guessed Vmax as
``1.1 * max(velocity)``, built a Hill plot on that guess, and kept only the
points between 10% and 90% of it. On noiseless data generated from
Vmax = 100, K0.5 = 10 it reported:

    true nH   reported nH   reported K0.5   points used   R2
    1.0       1.0           10.0            5             1.0
    2.0       1.5272        11.93           4             0.98
    3.0       2.6169        11.25           3             0.996
    4.0       2.8308        10.66           2             1.0
    0.5       0.6237         4.74           6             0.995

-- the headline number of the operation, wrong by a quarter, with an R2 beside
it that looked like a good fit (at nH = 4 it is 1.0 because a straight line
through two points always fits perfectly).

Its sibling operation, michaelis_menten, had already been moved from a guessed
grid to a real least-squares fit. This does the same for Hill: Vmax, K0.5 and
nH are fitted together on every supplied point.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.scientific_calculator_tools import ScientificCalculatorTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"
SUBSTRATE = [1, 2, 5, 10, 20, 50, 100]


def _tool():
    tools = json.loads((DATA / "scientific_calculator_tools.json").read_text("utf-8"))
    return ScientificCalculatorTool(
        next(t for t in tools if t["name"] == "EnzymeKinetics_calculate")
    )


def _hill_curve(vmax, k05, nH):
    return [vmax * s**nH / (k05**nH + s**nH) for s in SUBSTRATE]


@pytest.mark.parametrize("true_nH", [0.5, 1.0, 1.7, 2.0, 3.0, 4.0])
def test_a_noiseless_hill_curve_gives_back_its_own_parameters(true_nH):
    result = _tool().run(
        {
            "operation": "hill",
            "substrate_concs": SUBSTRATE,
            "velocities": _hill_curve(100.0, 10.0, true_nH),
        }
    )
    data = result.get("data", result)
    assert result["status"] == "success", result
    assert data["hill_coefficient"] == pytest.approx(true_nH, abs=0.02), data
    assert data["K05"] == pytest.approx(10.0, rel=0.02), data
    assert data["Vmax"] == pytest.approx(100.0, rel=0.02), data


def test_the_fit_uses_every_point_it_was_given():
    result = _tool().run(
        {
            "operation": "hill",
            "substrate_concs": SUBSTRATE,
            "velocities": _hill_curve(100.0, 10.0, 4.0),
        }
    )
    data = result.get("data", result)
    assert data["data_points_used"] == len(SUBSTRATE)


def test_a_half_saturation_outside_the_measured_range_is_disclosed():
    result = _tool().run(
        {
            "operation": "hill",
            "substrate_concs": SUBSTRATE,
            "velocities": _hill_curve(100.0, 500.0, 2.0),
        }
    )
    data = result.get("data", result)
    assert data["notes"], data
    assert "above the largest concentration" in " ".join(data["notes"])


def test_the_schema_names_what_the_hill_fit_returns():
    tools = json.loads((DATA / "scientific_calculator_tools.json").read_text("utf-8"))
    config = next(t for t in tools if t["name"] == "EnzymeKinetics_calculate")
    properties = config["return_schema"]["oneOf"][0]["properties"]
    for field in ("hill_coefficient", "K05", "R2", "notes", "data_points_used"):
        assert field in properties, field
