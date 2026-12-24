"""Unit tests for the burden-of-disease operations of EpidemiologyTool:
yld (years lived with disability), daly (disability-adjusted life years =
YLL + YLD) and pyll (potential years of life lost before a reference age).

Pure arithmetic, no network. Each pinned value is hand-checkable from the
published definitions (GBD DALY decomposition; the classic PYLL formula).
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
def configs():
    with open(os.path.join(DATA_DIR, "epidemiology_tools.json")) as fh:
        return {c["name"]: c for c in json.load(fh)}


def run(configs, name, op, **arguments):
    return EpidemiologyTool(configs[name]).run({"operation": op, **arguments})


# ---------------------------------------------------------------- YLD


def test_yld_prevalence_and_incidence_based(configs):
    r = run(
        configs,
        "Epidemiology_yld",
        "yld",
        conditions=[
            # prevalence-based: 1000 x 0.052 = 52.0
            {
                "name": "moderate anemia",
                "prevalent_cases": 1000,
                "disability_weight": 0.052,
            },
            # incidence-based: 200 x 0.2 x 0.1 = 4.0
            {
                "name": "acute episode",
                "incident_cases": 200,
                "duration_years": 0.1,
                "disability_weight": 0.2,
            },
        ],
    )
    assert r["status"] == "success"
    data = r["data"]
    assert data["yld_total"] == pytest.approx(56.0)
    assert data["by_condition"][0]["yld"] == pytest.approx(52.0)
    assert data["by_condition"][1]["yld"] == pytest.approx(4.0)
    assert "prevalence-based" in data["by_condition"][0]["method"]
    assert "incidence-based" in data["by_condition"][1]["method"]


def test_yld_errors(configs):
    assert run(configs, "Epidemiology_yld", "yld")["status"] == "error"
    assert (
        run(configs, "Epidemiology_yld", "yld", conditions=[{"prevalent_cases": 10}])[
            "status"
        ]
        == "error"
    )  # no dw
    assert (
        run(
            configs,
            "Epidemiology_yld",
            "yld",
            conditions=[{"disability_weight": 1.5, "prevalent_cases": 10}],
        )["status"]
        == "error"
    )  # dw>1
    assert (
        run(
            configs,
            "Epidemiology_yld",
            "yld",
            conditions=[{"disability_weight": 0.2, "incident_cases": 10}],
        )["status"]
        == "error"
    )  # missing duration
    assert (
        run(
            configs, "Epidemiology_yld", "yld", conditions=[{"disability_weight": 0.2}]
        )["status"]
        == "error"
    )  # no cases


# ---------------------------------------------------------------- DALY


def test_daly_from_totals_and_from_causes(configs):
    r = run(configs, "Epidemiology_daly", "daly", yll=1500, yld=350)
    assert r["data"]["daly_total"] == pytest.approx(1850.0)
    assert r["data"]["yll_share"] == pytest.approx(1500 / 1850, abs=1e-4)

    r2 = run(
        configs,
        "Epidemiology_daly",
        "daly",
        causes=[
            {"name": "A", "yll": 1000, "yld": 250},
            {"name": "B", "yll": 500, "yld": 100},
        ],
        population=100000,
    )
    assert r2["data"]["daly_total"] == pytest.approx(1850.0)
    assert r2["data"]["yll"] == pytest.approx(1500.0)
    assert r2["data"]["yld"] == pytest.approx(350.0)
    assert r2["data"]["daly_per_100k"] == pytest.approx(1850.0)
    assert len(r2["data"]["by_cause"]) == 2


def test_daly_errors(configs):
    assert (
        run(configs, "Epidemiology_daly", "daly")["status"] == "error"
    )  # nothing supplied
    assert (
        run(configs, "Epidemiology_daly", "daly", yll=-1, yld=0)["status"] == "error"
    )  # negative


# ---------------------------------------------------------------- PYLL


def test_pyll_uses_midpoints_and_excludes_ages_at_or_above_reference(configs):
    r = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[
            {"age_group": "0", "deaths": 5},  # age 0 -> 75 lost x5 = 375
            {
                "age_group": "60-64",
                "deaths": 100,
            },  # midpoint 62.5 -> 12.5 lost x100 = 1250
            {"age_group": "85+", "deaths": 300},  # 87.5 -> 0
        ],
        reference_age=75,
    )
    assert r["status"] == "success"
    data = r["data"]
    assert data["pyll_total"] == pytest.approx(1625.0)
    assert data["deaths_before_reference_age"] == pytest.approx(105)
    assert data["reference_age"] == 75
    by = {row["age_group"]: row for row in data["by_age"]}
    assert by["0"]["years_lost_per_death"] == pytest.approx(75.0)
    assert by["60-64"]["age_used"] == pytest.approx(62.5)
    assert by["85+"]["pyll"] == pytest.approx(0.0)


def test_pyll_reference_age_default_and_rate(configs):
    r = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[
            {"age_group": "40-44", "deaths": 10}
        ],  # midpoint 42.5 -> 75-42.5 = 32.5 x10 = 325
        population=50000,
    )
    assert r["data"]["reference_age"] == 75  # default
    assert r["data"]["pyll_total"] == pytest.approx(325.0)
    assert r["data"]["pyll_rate_per_100k"] == pytest.approx(325.0 / 50000 * 100000)


def test_pyll_errors(configs):
    assert run(configs, "Epidemiology_pyll", "pyll")["status"] == "error"  # no deaths
    assert (
        run(
            configs,
            "Epidemiology_pyll",
            "pyll",
            deaths=[{"age_group": "0", "deaths": 1}],
            reference_age=-5,
        )["status"]
        == "error"
    )
    assert (
        run(
            configs,
            "Epidemiology_pyll",
            "pyll",
            deaths=[{"age_group": "0", "deaths": -1}],
        )["status"]
        == "error"
    )


def test_pyll_splits_a_closed_group_that_spans_the_reference_age(configs):
    # 70-79 spans 75. With its deaths spread evenly, half of the 200 die before
    # 75, at 72.5 on average, which is what 70-74 and 75-79 with 100 each give.
    one = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[{"age_group": "70-79", "deaths": 200}],
        reference_age=75,
    )
    two = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[
            {"age_group": "70-74", "deaths": 100},  # 72.5 -> 2.5 lost x100 = 250
            {"age_group": "75-79", "deaths": 100},  # 77.5 -> 0
        ],
        reference_age=75,
    )
    assert one["status"] == two["status"] == "success"
    assert two["data"]["pyll_total"] == pytest.approx(250.0)
    assert one["data"]["pyll_total"] == pytest.approx(250.0)
    assert one["data"]["deaths_before_reference_age"] == pytest.approx(100.0)
    row = one["data"]["by_age"][0]
    assert row["age_used"] == pytest.approx(72.5)
    assert row["years_lost_per_death"] == pytest.approx(1.25)  # 250 / 200
    assert "spans the reference age" in row["method"]
    # age_used is the mean age of the deaths that count, years_lost_per_death is
    # averaged over the whole group, so the row has to say which deaths the
    # average is over or the two numbers read as a contradiction: a reader who
    # computes 75 - 72.5 gets 2.5, not 1.25.
    assert row["deaths_before_reference_age"] == pytest.approx(100.0)
    assert row["deaths_before_reference_age"] * (
        one["data"]["reference_age"] - row["age_used"]
    ) == pytest.approx(row["pyll"])


def test_pyll_rows_that_do_not_span_agree_with_their_own_age_used(configs):
    """Outside the split case the row's two per-death readings must coincide."""
    result = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[
            {"age_group": "70-74", "deaths": 100},
            {"age_group": "85+", "deaths": 300},
        ],
        reference_age=75,
    )
    assert result["status"] == "success"
    counted, ignored = result["data"]["by_age"]
    assert counted["deaths_before_reference_age"] == pytest.approx(100.0)
    assert counted["years_lost_per_death"] == pytest.approx(
        result["data"]["reference_age"] - counted["age_used"]
    )
    # A group entirely at or above the reference age counts no deaths at all.
    assert ignored["deaths_before_reference_age"] == pytest.approx(0.0)
    assert ignored["pyll"] == pytest.approx(0.0)


def test_pyll_ten_year_group_with_reference_age_70(configs):
    # The tail 65-74, 75+ (WHO Mortality Database age format 07) at reference
    # age 70: 65-74 spans 70, so 50 of its 100 deaths count, at 67.5 each.
    r = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[
            {"age_group": "65-74", "deaths": 100},
            {"age_group": "75+", "deaths": 50},
        ],
        reference_age=70,
    )
    assert r["status"] == "success"
    assert r["data"]["pyll_total"] == pytest.approx(125.0)  # 50 x 2.5
    assert r["data"]["deaths_before_reference_age"] == pytest.approx(50.0)


def test_pyll_open_group_starting_below_the_reference_age_is_an_error(configs):
    # Nothing says how the deaths in 65+ are spread, so the share before 75
    # cannot be known; start plus 2.5 years would count all 100 at 67.5.
    r = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[{"age_group": "65+", "deaths": 100}],
        reference_age=75,
    )
    assert r["status"] == "error"
    assert "65+" in r["error"]
    # An open group that starts at the reference age still contributes 0.
    ok = run(
        configs,
        "Epidemiology_pyll",
        "pyll",
        deaths=[{"age_group": "75+", "deaths": 100}],
        reference_age=75,
    )
    assert ok["status"] == "success"
    assert ok["data"]["pyll_total"] == pytest.approx(0.0)
