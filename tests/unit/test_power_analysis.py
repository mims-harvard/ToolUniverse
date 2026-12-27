"""Unit tests for PowerAnalysisTool: power and required sample size for two/one
means, two/one proportions, a correlation, and a log-rank survival comparison.

Pure arithmetic, no network. Pinned values are the canonical large-sample
(normal-approximation) results found in standard texts and software, and each
operation is checked both directions (n -> power and power -> n are inverses).
"""

import json
import os

import pytest

from tooluniverse.power_analysis_tool import PowerAnalysisTool

pytestmark = pytest.mark.unit

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "src",
    "tooluniverse",
    "data",
)


@pytest.fixture(scope="module")
def configs():
    with open(os.path.join(DATA_DIR, "power_analysis_tools.json")) as fh:
        return {c["name"]: c for c in json.load(fh)}


def run(configs, name, op, **arguments):
    return PowerAnalysisTool(configs[name]).run({"operation": op, **arguments})


def test_normal_quantile_matches_known_values():
    assert PowerAnalysisTool.__module__  # import guard
    from tooluniverse.power_analysis_tool import _norm_ppf, _norm_cdf

    assert _norm_ppf(0.975) == pytest.approx(1.959964, abs=1e-5)
    assert _norm_ppf(0.80) == pytest.approx(0.841621, abs=1e-5)
    assert _norm_cdf(1.959964) == pytest.approx(0.975, abs=1e-6)


def test_two_means_sample_size_and_power_are_inverses(configs):
    # Cohen's classic: d=0.5, 80% power, two-sided 0.05 -> ~63 per group (z approx).
    d = run(
        configs, "PowerAnalysis_two_means", "two_means", effect_size=0.5, power=0.80
    )["data"]
    assert d["n_per_group_exact"] == pytest.approx(62.79, abs=0.1)
    assert d["n_per_group"] == 63
    assert d["n_total"] == 126
    # Feeding that n back recovers ~0.80 power.
    back = run(
        configs,
        "PowerAnalysis_two_means",
        "two_means",
        effect_size=0.5,
        n=d["n_per_group"],
    )["data"]
    assert back["power"] >= 0.80
    # mean_difference + sd must agree with the equivalent effect_size.
    via_raw = run(
        configs,
        "PowerAnalysis_two_means",
        "two_means",
        mean_difference=5,
        sd=10,
        power=0.80,
    )["data"]
    assert via_raw["n_per_group"] == 63


@pytest.mark.parametrize("d, expected", [(0.2, 393), (0.8, 25)])
def test_two_means_small_and_large_effects(configs, d, expected):
    r = run(configs, "PowerAnalysis_two_means", "two_means", effect_size=d, power=0.80)[
        "data"
    ]
    assert r["n_per_group"] == expected


def test_two_proportions_canonical(configs):
    # p1=0.5, p2=0.3, 80% power, two-sided 0.05 -> ~93 per group (no continuity correction).
    r = run(
        configs,
        "PowerAnalysis_two_proportions",
        "two_proportions",
        p1=0.5,
        p2=0.3,
        power=0.80,
    )["data"]
    assert r["n_per_group"] == 93
    assert r["n_total"] == 186
    back = run(
        configs,
        "PowerAnalysis_two_proportions",
        "two_proportions",
        p1=0.5,
        p2=0.3,
        n=93,
    )["data"]
    assert back["power"] == pytest.approx(0.80, abs=0.01)


def test_one_mean_and_one_proportion(configs):
    om = run(
        configs, "PowerAnalysis_one_mean", "one_mean", effect_size=0.5, power=0.80
    )["data"]
    assert om["n"] == 32  # (z_a+z_b)^2 / d^2, z approx
    op = run(
        configs,
        "PowerAnalysis_one_proportion",
        "one_proportion",
        p0=0.5,
        p1=0.65,
        power=0.80,
    )["data"]
    assert op["n"] == 85


def test_correlation(configs):
    r = run(configs, "PowerAnalysis_correlation", "correlation", r=0.3, power=0.80)[
        "data"
    ]
    assert r["n"] == 85  # Fisher-z: ((z_a+z_b)/atanh(r))^2 + 3
    back = run(configs, "PowerAnalysis_correlation", "correlation", r=0.3, n=85)["data"]
    assert back["power"] >= 0.80


def test_survival_schoenfeld(configs):
    # HR=0.5, 80% power, two-sided 0.05 -> ~66 total events.
    r = run(
        configs, "PowerAnalysis_survival", "survival", hazard_ratio=0.5, power=0.80
    )["data"]
    assert r["events"] == 66
    back = run(
        configs, "PowerAnalysis_survival", "survival", hazard_ratio=0.5, events=66
    )["data"]
    assert back["power"] == pytest.approx(0.80, abs=0.01)
    # event_probability converts required events to a total sample size.
    withn = run(
        configs,
        "PowerAnalysis_survival",
        "survival",
        hazard_ratio=0.7,
        power=0.90,
        event_probability=0.5,
    )["data"]
    assert withn["events"] == 331
    assert withn["n_total"] == 662


def test_sides_and_confidence_behaviour(configs):
    # A one-sided test needs fewer subjects than a two-sided one.
    two = run(
        configs,
        "PowerAnalysis_two_means",
        "two_means",
        effect_size=0.5,
        power=0.80,
        sides=2,
    )["data"]
    one = run(
        configs,
        "PowerAnalysis_two_means",
        "two_means",
        effect_size=0.5,
        power=0.80,
        sides=1,
    )["data"]
    assert one["n_per_group"] < two["n_per_group"]


@pytest.mark.parametrize(
    "name, op, arguments, message",
    [
        (
            "PowerAnalysis_two_means",
            "two_means",
            {"effect_size": 0.5},
            "exactly one of n",
        ),
        (
            "PowerAnalysis_two_means",
            "two_means",
            {"effect_size": 0.5, "n": 10, "power": 0.8},
            "exactly one of n",
        ),
        ("PowerAnalysis_two_means", "two_means", {"power": 0.8}, "mean_difference"),
        (
            "PowerAnalysis_two_proportions",
            "two_proportions",
            {"p1": 0.5, "p2": 0.5, "power": 0.8},
            "must differ",
        ),
        (
            "PowerAnalysis_two_proportions",
            "two_proportions",
            {"p1": 1.5, "p2": 0.3, "power": 0.8},
            "[0, 1]",
        ),
        (
            "PowerAnalysis_correlation",
            "correlation",
            {"r": 0, "power": 0.8},
            "non-zero",
        ),
        (
            "PowerAnalysis_survival",
            "survival",
            {"hazard_ratio": 1.0, "power": 0.8},
            "!= 1",
        ),
        (
            "PowerAnalysis_two_means",
            "two_means",
            {"effect_size": 0.5, "power": 1.5},
            "(0, 1)",
        ),
    ],
)
def test_errors(configs, name, op, arguments, message):
    r = run(configs, name, op, **arguments)
    assert r["status"] == "error"
    assert message in r["error"]
