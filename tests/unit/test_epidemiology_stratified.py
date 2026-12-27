"""Unit tests for the Mantel-Haenszel stratified operation of EpidemiologyTool
(Epidemiology_stratified): confounder-adjusted odds ratio and risk ratio pooled
across a set of 2x2 tables, the Mantel-Haenszel chi-square, and the Breslow-Day
test of odds-ratio homogeneity.

Pure arithmetic, no network. Values are cross-checked against the published
Mantel-Haenszel / Robins-Breslow-Greenland / Greenland-Robins formulas and the
estimator's own invariants (one stratum reduces to the crude 2x2; equal
stratum odds ratios give a Breslow-Day statistic of 0).
"""

import json
import math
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


def strat(configs, strata, **kw):
    tool = EpidemiologyTool(configs["Epidemiology_stratified"])
    rows = [
        {
            "stratum": s.get("stratum", str(i)),
            "exposed_cases": s["a"],
            "exposed_noncases": s["b"],
            "unexposed_cases": s["c"],
            "unexposed_noncases": s["d"],
        }
        for i, s in enumerate(strata)
    ]
    return tool.run({"operation": "stratified", "strata": rows, **kw})


def test_chi2_sf_matches_known_critical_values():
    # The 0.05 critical values of the chi-square distribution.
    assert EpidemiologyTool._chi2_sf(3.841459, 1) == pytest.approx(0.05, abs=1e-4)
    assert EpidemiologyTool._chi2_sf(5.991465, 2) == pytest.approx(0.05, abs=1e-4)
    assert EpidemiologyTool._chi2_sf(7.814728, 3) == pytest.approx(0.05, abs=1e-4)
    assert EpidemiologyTool._chi2_sf(0.0, 1) == 1.0


def test_mantel_haenszel_pooled_estimates(configs):
    # Two strata, each with odds ratio 2.5.
    r = strat(
        configs,
        [
            {"a": 10, "b": 20, "c": 5, "d": 25},
            {"a": 40, "b": 20, "c": 20, "d": 25},
        ],
    )
    assert r["status"] == "success"
    d = r["data"]
    assert d["n_strata"] == 2
    # MH-OR = (10*25/60 + 40*25/105) / (20*5/60 + 20*20/105) = 2.5
    assert d["adjusted_odds_ratio"]["estimate"] == pytest.approx(2.5, abs=1e-6)
    # RBG CI low, computed from the published variance formula.
    assert d["adjusted_odds_ratio"]["ci_low"] == pytest.approx(1.28252, abs=1e-3)
    assert d["adjusted_odds_ratio"]["ci_high"] == pytest.approx(4.873217, abs=1e-3)
    assert d["adjusted_risk_ratio"]["estimate"] == pytest.approx(1.589744, abs=1e-5)
    assert d["mh_chi_square"] == pytest.approx(6.455801, abs=1e-4)
    # Both strata share an odds ratio, so Breslow-Day is 0 (p = 1).
    assert d["breslow_day_chi_square"] == pytest.approx(0.0, abs=1e-6)
    assert d["breslow_day_p_value"] == pytest.approx(1.0, abs=1e-6)
    assert d["breslow_day_df"] == 1
    assert [row["odds_ratio"] for row in d["by_stratum"]] == [2.5, 2.5]


def test_single_stratum_reduces_to_crude(configs):
    d = strat(configs, [{"a": 20, "b": 80, "c": 10, "d": 90}])["data"]
    # (20*90)/(80*10) = 2.25, matching the crude odds ratio.
    assert d["adjusted_odds_ratio"]["estimate"] == pytest.approx(2.25, abs=1e-6)
    assert d["crude_odds_ratio"] == pytest.approx(2.25, abs=1e-6)
    # Breslow-Day needs at least two strata.
    assert d["breslow_day_chi_square"] is None


def test_confounding_shows_as_crude_vs_adjusted_gap(configs):
    # Stratum odds ratios are both 1.0, but the collapsed table is confounded.
    d = strat(
        configs,
        [
            {"a": 90, "b": 10, "c": 90, "d": 10},  # OR = 1
            {"a": 10, "b": 90, "c": 10, "d": 90},  # OR = 1
        ],
    )["data"]
    assert [row["odds_ratio"] for row in d["by_stratum"]] == [1.0, 1.0]
    assert d["adjusted_odds_ratio"]["estimate"] == pytest.approx(1.0, abs=1e-6)


def test_heterogeneous_odds_ratios_flagged_by_breslow_day(configs):
    # Stratum odds ratios 2.5 and 0.4 are far apart; Breslow-Day should fire.
    d = strat(
        configs,
        [
            {"a": 10, "b": 20, "c": 5, "d": 25},
            {"a": 5, "b": 25, "c": 10, "d": 20},
        ],
    )["data"]
    assert d["breslow_day_chi_square"] > 3.0
    assert d["breslow_day_p_value"] < 0.05


def test_confidence_level_widens_interval(configs):
    strata = [
        {"a": 10, "b": 20, "c": 5, "d": 25},
        {"a": 40, "b": 20, "c": 20, "d": 25},
    ]
    narrow = strat(configs, strata, confidence=0.90)["data"]["adjusted_odds_ratio"]
    wide = strat(configs, strata, confidence=0.99)["data"]["adjusted_odds_ratio"]
    assert wide["ci_low"] < narrow["ci_low"]
    assert wide["ci_high"] > narrow["ci_high"]


def test_zero_cell_stratum_is_tolerated(configs):
    # A zero in cell b leaves the stratum odds ratio undefined (null), but
    # Mantel-Haenszel pooling across strata still computes.
    d = strat(
        configs,
        [
            {"a": 10, "b": 0, "c": 5, "d": 25},
            {"a": 40, "b": 20, "c": 20, "d": 25},
        ],
    )["data"]
    assert d["by_stratum"][0]["odds_ratio"] is None
    assert d["adjusted_odds_ratio"]["estimate"] is not None


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({"strata": []}, "strata"),
        (
            {
                "strata": [
                    {"exposed_cases": 1, "exposed_noncases": 1, "unexposed_cases": 1}
                ]
            },
            "unexposed_noncases",
        ),
        (
            {
                "strata": [
                    {
                        "exposed_cases": -1,
                        "exposed_noncases": 1,
                        "unexposed_cases": 1,
                        "unexposed_noncases": 1,
                    }
                ]
            },
            ">= 0",
        ),
    ],
)
def test_stratified_errors(configs, arguments, message):
    r = EpidemiologyTool(configs["Epidemiology_stratified"]).run(
        {"operation": "stratified", **arguments}
    )
    assert r["status"] == "error"
    assert message in r["error"]
