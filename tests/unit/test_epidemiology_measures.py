"""Unit tests for the measures-of-association operations of EpidemiologyTool:
association (risk ratio / odds ratio / risk difference with CIs from a 2x2
table), attributable (attributable fraction in the exposed and the population
attributable fraction) and standardize (directly standardized rate; indirect
SMR).

Pure arithmetic, no network. Each pinned value is hand-checkable from the
published definitions (Katz/Woolf/Wald intervals; Levin's and Miettinen's PAF;
direct standardization; Byar's Poisson interval for the SMR).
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


def test_z_multiplier_matches_known_values():
    assert EpidemiologyTool._z_for_confidence(0.95) == pytest.approx(1.959964, abs=1e-5)
    assert EpidemiologyTool._z_for_confidence(0.90) == pytest.approx(1.644854, abs=1e-5)
    assert EpidemiologyTool._z_for_confidence(0.99) == pytest.approx(2.575829, abs=1e-5)


# ---------------------------------------------------------------- association


def test_association_point_estimates_and_intervals(configs):
    r = run(
        configs,
        "Epidemiology_association",
        "association",
        exposed_cases=20,
        exposed_noncases=80,
        unexposed_cases=10,
        unexposed_noncases=90,
    )
    assert r["status"] == "success"
    d = r["data"]
    assert d["risk_exposed"] == pytest.approx(0.20)
    assert d["risk_unexposed"] == pytest.approx(0.10)
    # RR = 0.20 / 0.10 = 2.0; log CI = exp(ln2 +/- 1.96*sqrt(0.13))
    assert d["risk_ratio"]["estimate"] == pytest.approx(2.0)
    assert d["risk_ratio"]["ci_low"] == pytest.approx(0.986563, abs=1e-4)
    assert d["risk_ratio"]["ci_high"] == pytest.approx(4.054479, abs=1e-4)
    # OR = (20*90)/(80*10) = 2.25
    assert d["odds_ratio"]["estimate"] == pytest.approx(2.25)
    assert d["odds_ratio"]["ci_low"] == pytest.approx(0.994295, abs=1e-4)
    assert d["odds_ratio"]["ci_high"] == pytest.approx(5.091548, abs=1e-4)
    # RD = 0.10
    assert d["risk_difference"]["estimate"] == pytest.approx(0.10)
    # chi-square = 200*1000^2 / (100*100*30*170) = 3.9216; two-sided p ~ 0.0477
    assert d["chi_square"] == pytest.approx(3.921569, abs=1e-4)
    assert d["p_value"] == pytest.approx(0.04767, abs=1e-4)
    assert d["continuity_correction_applied"] is False


def test_association_zero_cell_correction(configs):
    # With a zero cell and correction on, the OR is defined via Haldane-Anscombe.
    on = run(
        configs,
        "Epidemiology_association",
        "association",
        exposed_cases=0,
        exposed_noncases=50,
        unexposed_cases=10,
        unexposed_noncases=40,
    )["data"]
    assert on["continuity_correction_applied"] is True
    assert on["odds_ratio"] is not None
    # (0.5*40.5)/(50.5*10.5) = 0.03819
    assert on["odds_ratio"]["estimate"] == pytest.approx(0.03819, abs=1e-4)

    # With correction off, the undefined ratio measure is null, not an error.
    off = run(
        configs,
        "Epidemiology_association",
        "association",
        exposed_cases=0,
        exposed_noncases=50,
        unexposed_cases=10,
        unexposed_noncases=40,
        continuity_correction=False,
    )["data"]
    assert off["continuity_correction_applied"] is False
    assert off["odds_ratio"] is None


def test_association_confidence_widens_the_interval(configs):
    narrow = run(
        configs,
        "Epidemiology_association",
        "association",
        exposed_cases=20,
        exposed_noncases=80,
        unexposed_cases=10,
        unexposed_noncases=90,
        confidence=0.90,
    )["data"]["odds_ratio"]
    wide = run(
        configs,
        "Epidemiology_association",
        "association",
        exposed_cases=20,
        exposed_noncases=80,
        unexposed_cases=10,
        unexposed_noncases=90,
        confidence=0.99,
    )["data"]["odds_ratio"]
    assert wide["ci_low"] < narrow["ci_low"]
    assert wide["ci_high"] > narrow["ci_high"]


@pytest.mark.parametrize(
    "arguments, message",
    [
        (
            {"exposed_cases": 5, "exposed_noncases": 5, "unexposed_cases": 5},
            "unexposed_noncases",
        ),
        (
            {
                "exposed_cases": -1,
                "exposed_noncases": 5,
                "unexposed_cases": 5,
                "unexposed_noncases": 5,
            },
            ">= 0",
        ),
        (
            {
                "exposed_cases": 0,
                "exposed_noncases": 0,
                "unexposed_cases": 5,
                "unexposed_noncases": 5,
            },
            "must have subjects",
        ),
    ],
)
def test_association_errors(configs, arguments, message):
    r = run(configs, "Epidemiology_association", "association", **arguments)
    assert r["status"] == "error"
    assert message in r["error"]


# ---------------------------------------------------------------- attributable


def test_attributable_levin_and_miettinen(configs):
    # RR=2, Pe=0.25: AFe = 0.5, Levin PAF = 0.25*1/(1.25) = 0.2
    levin = run(
        configs,
        "Epidemiology_attributable",
        "attributable",
        relative_risk=2,
        exposure_prevalence=0.25,
    )["data"]
    assert levin["attributable_fraction_exposed"] == pytest.approx(0.5)
    assert levin["population_attributable_fraction"] == pytest.approx(0.2)
    assert levin["paf_method"].startswith("Levin")

    # RR=3, pc=0.6: Miettinen PAF = 0.6*2/3 = 0.4
    miet = run(
        configs,
        "Epidemiology_attributable",
        "attributable",
        relative_risk=3,
        proportion_cases_exposed=0.6,
    )["data"]
    assert miet["attributable_fraction_exposed"] == pytest.approx(2 / 3)
    assert miet["population_attributable_fraction_miettinen"] == pytest.approx(0.4)
    assert miet["population_attributable_fraction"] == pytest.approx(0.4)


def test_attributable_protective_exposure_is_negative(configs):
    d = run(
        configs,
        "Epidemiology_attributable",
        "attributable",
        relative_risk=0.5,
        exposure_prevalence=0.4,
    )["data"]
    assert d["attributable_fraction_exposed"] < 0  # (0.5-1)/0.5 = -1.0
    assert any("protective" in n for n in d["notes"])


@pytest.mark.parametrize(
    "arguments, message",
    [
        ({}, "relative_risk"),
        ({"relative_risk": 0}, "> 0"),
        ({"relative_risk": 2}, "exposure_prevalence"),
        ({"relative_risk": 2, "exposure_prevalence": 1.5}, "[0, 1]"),
    ],
)
def test_attributable_errors(configs, arguments, message):
    r = run(configs, "Epidemiology_attributable", "attributable", **arguments)
    assert r["status"] == "error"
    assert message in r["error"]


# ---------------------------------------------------------------- standardize


def test_standardize_direct(configs):
    d = run(
        configs,
        "Epidemiology_standardize",
        "standardize",
        method="direct",
        strata=[
            {"stratum": "young", "events": 50, "population": 1000, "standard": 4000},
            {"stratum": "old", "events": 100, "population": 1000, "standard": 6000},
        ],
    )["data"]
    # ASR = (4000*0.05 + 6000*0.10)/10000 = 0.08 -> 8000 per 100k
    assert d["standardized_rate_per"] == pytest.approx(8000.0)
    # crude = 150/2000 = 0.075 -> 7500 per 100k (differs from standardized)
    assert d["crude_rate_per"] == pytest.approx(7500.0)
    lo, hi = d["standardized_rate_ci_per"]
    assert lo < 8000.0 < hi


def test_standardize_indirect_smr(configs):
    d = run(
        configs,
        "Epidemiology_standardize",
        "standardize",
        method="indirect",
        strata=[
            {
                "stratum": "a",
                "events": 60,
                "population": 2000,
                "reference_rate": 2500.0,
            },
            {
                "stratum": "b",
                "events": 60,
                "population": 1000,
                "reference_rate": 5000.0,
            },
        ],
    )["data"]
    # expected = 2500/1e5*2000 + 5000/1e5*1000 = 50 + 50 = 100; observed = 120
    assert d["expected"] == pytest.approx(100.0)
    assert d["observed"] == pytest.approx(120.0)
    assert d["smr"] == pytest.approx(1.2)
    lo, hi = d["smr_ci"]
    assert 0 < lo < 1.2 < hi  # Byar interval brackets the point estimate


def test_standardize_indirect_zero_observed(configs):
    d = run(
        configs,
        "Epidemiology_standardize",
        "standardize",
        method="indirect",
        strata=[{"events": 0, "population": 1000, "reference_rate": 5000}],
    )["data"]
    # expected = 5000/1e5*1000 = 50; SMR = 0; upper = -ln(0.025)/50
    assert d["smr"] == pytest.approx(0.0)
    assert d["smr_ci"][0] == pytest.approx(0.0)
    assert d["smr_ci"][1] == pytest.approx(0.073778, abs=1e-4)


@pytest.mark.parametrize(
    "arguments, message",
    [
        (
            {
                "method": "foo",
                "strata": [{"events": 1, "population": 1, "standard": 1}],
            },
            "direct' or 'indirect",
        ),
        ({"method": "direct", "strata": []}, "strata"),
        (
            {
                "method": "direct",
                "strata": [{"events": 1, "population": 0, "standard": 1}],
            },
            "population > 0",
        ),
        (
            {
                "method": "indirect",
                "strata": [{"events": 1, "population": 100, "reference_rate": 0}],
            },
            "Expected count is 0",
        ),
    ],
)
def test_standardize_errors(configs, arguments, message):
    r = run(configs, "Epidemiology_standardize", "standardize", **arguments)
    assert r["status"] == "error"
    assert message in r["error"]
