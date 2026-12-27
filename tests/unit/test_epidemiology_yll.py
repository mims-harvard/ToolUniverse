"""Unit tests for the ``yll`` operation of EpidemiologyTool (Epidemiology_yll).

Pure arithmetic, no network. The published worked example is Table 1 of
Martinez R, Soliz P, Caixeta R, Ordunez P. Reflection on modern methods: years
of life lost due to premature mortality, a versatile and comprehensive measure
for monitoring non-communicable disease mortality. Int J Epidemiol.
2019;48(4):1367-1376. doi:10.1093/ije/dyy254 (CC BY 4.0).
"""

import json
import os

import pytest

from tooluniverse.epidemiology_tool import EpidemiologyTool

pytestmark = pytest.mark.unit

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "src",
    "tooluniverse",
    "data",
)


@pytest.fixture(scope="module")
def tool():
    with open(os.path.join(DATA_DIR, "epidemiology_tools.json")) as fh:
        configs = json.load(fh)
    (config,) = [c for c in configs if c["name"] == "Epidemiology_yll"]
    return EpidemiologyTool(config)


def run(tool, **arguments):
    return tool.run({"operation": "yll", **arguments})


def test_loss_per_death_standard(tool):
    result = run(
        tool,
        deaths=[
            {"age_group": "0-4", "deaths": 10},
            {"age_group": "60-64", "deaths": 100},
        ],
        standard=[
            {"age_group": "0-4", "loss_per_death": 89.41},
            {"age_group": "60-64", "loss_per_death": 30.0},
        ],
    )
    assert result["status"] == "success"
    data = result["data"]
    assert data["yll_total"] == pytest.approx(10 * 89.41 + 100 * 30.0)
    assert data["deaths_used"] == 110
    assert data["yll_per_death"] == pytest.approx((894.1 + 3000) / 110, abs=1e-4)


def test_exact_age_standard_uses_midpoints_and_open_groups(tool):
    standard = [
        {"age": 0, "life_expectancy": 80.0},
        {"age": 100, "life_expectancy": 0.0},
    ]
    result = run(
        tool,
        deaths=[
            {"age_group": "0", "deaths": 1},
            {"age_group": "50-54", "deaths": 1},
            {"age_group": "90+", "deaths": 1},
        ],
        standard=standard,
    )
    by_age = {r["age_group"]: r["loss_per_death"] for r in result["data"]["by_age"]}
    assert by_age["0"] == pytest.approx(80.0)
    assert by_age["50-54"] == pytest.approx(80 * (1 - 52.5 / 100))
    assert by_age["90+"] == pytest.approx(80 * (1 - 92.5 / 100))


def test_unspecified_age_deaths_are_spread_or_left_out(tool):
    common = dict(
        deaths=[{"age_group": "0-4", "deaths": 30}, {"age_group": "5-9", "deaths": 10}],
        standard=[
            {"age_group": "0-4", "loss_per_death": 10.0},
            {"age_group": "5-9", "loss_per_death": 1.0},
        ],
        unspecified_age_deaths=10,
    )
    spread = run(tool, **common)["data"]
    assert spread["deaths_used"] == pytest.approx(50)
    assert spread["yll_total"] == pytest.approx((300 + 10) * 50 / 40)
    left_out = run(tool, unspecified_age="exclude", **common)["data"]
    assert left_out["deaths_used"] == pytest.approx(40)
    assert left_out["yll_total"] == pytest.approx(310)


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"standard": [{"age_group": "0", "loss_per_death": 1}]}, "deaths"),
        ({"deaths": [{"age_group": "0", "deaths": 1}]}, "standard"),
        (
            {
                "deaths": [
                    {"age_group": "0-9", "deaths": 1},
                    {"age_group": "5-14", "deaths": 1},
                ],
                "standard": [
                    {"age": 0, "life_expectancy": 80},
                    {"age": 100, "life_expectancy": 0},
                ],
            },
            "overlap",
        ),
        (
            {
                "deaths": [{"age_group": "0-4", "deaths": 1}],
                "standard": [{"age_group": "5-9", "loss_per_death": 1}],
            },
            "no loss per death",
        ),
        (
            {
                "deaths": [{"age_group": "0-4", "deaths": -1}],
                "standard": [{"age_group": "0-4", "loss_per_death": 1}],
            },
            ">= 0",
        ),
    ],
)
def test_errors(tool, arguments, message):
    result = run(tool, **arguments)
    assert result["status"] == "error"
    assert message in result["error"]


# Table 1 of Martinez et al. 2019: age group, deaths (a), standard life
# expectancy SLE (d) and printed YLL (e) = (a) x (d).
MARTINEZ_TABLE_1 = [
    ("0-4", 10109, 89.41, 903870),
    ("5-9", 4844, 84.52, 409448),
    ("10-14", 4925, 79.53, 391663),
    ("15-19", 8965, 74.54, 668288),
    ("20-24", 12334, 69.57, 858048),
    ("25-29", 17215, 64.6, 1112097),
    ("30-34", 26836, 59.63, 1600214),
    ("35-39", 39472, 54.67, 2157925),
    ("40-44", 64154, 49.73, 3190381),
    ("45-49", 105182, 44.81, 4713227),
    ("50-54", 181543, 39.92, 7247186),
    ("55-59", 266676, 35.07, 9352322),
    ("60-64", 342106, 30.25, 10348705),
    ("65-69", 414043, 25.49, 10553962),
    ("70-74", 464968, 20.77, 9657395),
    ("75-79", 497750, 16.43, 8178032),
    ("80-84", 527106, 12.51, 6594092),
    ("85+", 944280, 7.6, 7176528),
]
MARTINEZ_TOTAL_DEATHS, MARTINEZ_TOTAL_YLL = 3932508, 85113383


def test_reproduces_martinez_2019_table_1(tool):
    """Every printed YLL within the rounding of the printed numbers.

    Deaths are printed as whole numbers, SLE to two decimals and YLL as whole
    numbers, so a row may differ by at most 0.5 x SLE + 0.005 x deaths + 0.5.
    """
    result = run(
        tool,
        deaths=[{"age_group": g, "deaths": d} for g, d, _, _ in MARTINEZ_TABLE_1],
        standard=[
            {"age_group": g, "loss_per_death": s} for g, _, s, _ in MARTINEZ_TABLE_1
        ],
    )
    by_age = {r["age_group"]: r["yll"] for r in result["data"]["by_age"]}
    bounds = []
    for group, deaths, sle, yll in MARTINEZ_TABLE_1:
        bound = 0.5 * sle + 0.005 * deaths + 0.5
        bounds.append(bound)
        assert by_age[group] == pytest.approx(yll, abs=bound), group
    assert result["data"]["deaths_used"] == MARTINEZ_TOTAL_DEATHS
    assert result["data"]["yll_total"] == pytest.approx(
        MARTINEZ_TOTAL_YLL, abs=sum(bounds)
    )


def test_rejects_negative_standard_values(tool):
    """A negative remaining life expectancy or loss per death is meaningless;
    YLL cannot be negative, so both standard formats reject it. Zero stays
    valid (a death at the reference age loses no years)."""
    deaths = [{"age_group": "60-64", "deaths": 2}]

    # loss-per-death format
    neg_loss = run(tool, deaths=deaths, standard=[{"age_group": "60-64", "loss_per_death": -3}])
    assert neg_loss["status"] == "error"
    assert "loss_per_death" in neg_loss["error"]
    zero_loss = run(tool, deaths=deaths, standard=[{"age_group": "60-64", "loss_per_death": 0}])
    assert zero_loss["status"] == "success"
    assert zero_loss["data"]["yll_total"] == 0.0

    # life-expectancy format
    neg_life = run(
        tool,
        deaths=deaths,
        standard=[{"age": 60, "life_expectancy": -3}, {"age": 65, "life_expectancy": -3}],
    )
    assert neg_life["status"] == "error"
    assert "life_expectancy" in neg_life["error"]
    zero_life = run(
        tool,
        deaths=deaths,
        standard=[{"age": 60, "life_expectancy": 0}, {"age": 65, "life_expectancy": 0}],
    )
    assert zero_life["status"] == "success"
    assert zero_life["data"]["yll_total"] == 0.0
