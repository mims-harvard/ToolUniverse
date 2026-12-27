"""Unit tests for HealthEconomicsTool: the cost-effectiveness efficiency
frontier (ICER, strong and extended dominance), net monetary / net health
benefit, present-value discounting, and a cohort Markov trace. Pure
arithmetic, no network; every value is hand-derived from the defining
formula."""

import json
import os

import pytest

from tooluniverse.health_economics_tool import HealthEconomicsTool

pytestmark = pytest.mark.unit

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "src",
    "tooluniverse",
    "data",
)


@pytest.fixture(scope="module")
def configs():
    with open(os.path.join(DATA_DIR, "health_economics_tools.json")) as fh:
        return {c["name"]: c for c in json.load(fh)}


def run(configs, name, op, **arguments):
    return HealthEconomicsTool(configs[name]).run({"operation": op, **arguments})


# ----------------------------------------------------------------------
# ICER frontier
# ----------------------------------------------------------------------


def test_icer_strong_dominance_and_frontier(configs):
    d = run(
        configs,
        "HealthEcon_icer",
        "icer",
        strategies=[
            {"name": "A", "cost": 1000, "effect": 5},
            {"name": "B", "cost": 2000, "effect": 6},
            {"name": "C", "cost": 3000, "effect": 6.5},
            {"name": "D", "cost": 2500, "effect": 5.5},
        ],
        wtp=1500,
    )["data"]
    names = [f["name"] for f in d["frontier"]]
    assert names == ["A", "B", "C"]
    icers = {f["name"]: f["icer_vs_previous_frontier"] for f in d["frontier"]}
    assert icers["A"] is None
    assert icers["B"] == pytest.approx(1000.0)  # (2000-1000)/(6-5)
    assert icers["C"] == pytest.approx(2000.0)  # (3000-2000)/(6.5-6)
    assert d["dominated"] == ["D"]  # higher cost, lower effect than B
    assert d["extended_dominated"] == []
    assert d["optimal_strategy"] == "B"  # argmax NMB at wtp=1500


def test_icer_extended_dominance(configs):
    d = run(
        configs,
        "HealthEcon_icer",
        "icer",
        strategies=[
            {"name": "A", "cost": 0, "effect": 0},
            {"name": "M", "cost": 500, "effect": 0.3},
            {"name": "C", "cost": 1000, "effect": 1},
        ],
    )["data"]
    # M's ICER vs A (1666.7) exceeds C's ICER vs M (714.3): M is extendedly dominated.
    assert [f["name"] for f in d["frontier"]] == ["A", "C"]
    assert d["extended_dominated"] == ["M"]
    assert d["frontier"][1]["icer_vs_previous_frontier"] == pytest.approx(1000.0)


def test_icer_requires_strategies(configs):
    assert run(configs, "HealthEcon_icer", "icer", strategies=[])["status"] == "error"
    assert (
        run(configs, "HealthEcon_icer", "icer", strategies=[{"name": "A", "cost": 1}])[
            "status"
        ]
        == "error"
    )  # missing effect


# ----------------------------------------------------------------------
# Net benefit
# ----------------------------------------------------------------------


def test_net_benefit_single_and_incremental(configs):
    d = run(configs, "HealthEcon_net_benefit", "net_benefit", cost=20000, effect=1.5, wtp=50000)[
        "data"
    ]
    assert d["nmb"] == pytest.approx(55000.0)  # 50000*1.5 - 20000
    assert d["nhb"] == pytest.approx(1.1)  # 1.5 - 20000/50000
    d2 = run(
        configs,
        "HealthEcon_net_benefit",
        "net_benefit",
        cost=20000,
        effect=1.5,
        wtp=50000,
        comparator_cost=10000,
        comparator_effect=1.0,
    )["data"]
    assert d2["incremental_cost"] == pytest.approx(10000.0)
    assert d2["incremental_effect"] == pytest.approx(0.5)
    assert d2["icer"] == pytest.approx(20000.0)  # 10000/0.5
    assert d2["incremental_nmb"] == pytest.approx(15000.0)  # 50000*0.5 - 10000
    assert d2["cost_effective_at_wtp"] is True


def test_net_benefit_not_cost_effective(configs):
    # ICER 60000 > wtp 50000 -> not cost-effective, INMB negative.
    d = run(
        configs,
        "HealthEcon_net_benefit",
        "net_benefit",
        cost=70000,
        effect=1.5,
        wtp=50000,
        comparator_cost=10000,
        comparator_effect=1.0,
    )["data"]
    assert d["icer"] == pytest.approx(120000.0)  # 60000/0.5
    assert d["cost_effective_at_wtp"] is False


def test_net_benefit_bad_wtp(configs):
    assert (
        run(configs, "HealthEcon_net_benefit", "net_benefit", cost=1, effect=1, wtp=0)[
            "status"
        ]
        == "error"
    )


# ----------------------------------------------------------------------
# Discounting
# ----------------------------------------------------------------------


def test_discount_present_value(configs):
    d0 = run(configs, "HealthEcon_discount", "discount", cashflows=[1000, 1000, 1000], rate=0.03, first_period=0)[
        "data"
    ]
    # 1000 + 1000/1.03 + 1000/1.03^2
    assert d0["present_value"] == pytest.approx(2913.4697, abs=1e-3)
    assert d0["discounted_flows"][0] == pytest.approx(1000.0)
    d1 = run(configs, "HealthEcon_discount", "discount", cashflows=[1000, 1000, 1000], rate=0.03, first_period=1)[
        "data"
    ]
    assert d1["present_value"] == pytest.approx(2828.6114, abs=1e-3)
    # Zero rate is just the sum.
    dz = run(configs, "HealthEcon_discount", "discount", cashflows=[5, 5, 5], rate=0.0)["data"]
    assert dz["present_value"] == pytest.approx(15.0)


def test_discount_bad_inputs(configs):
    assert run(configs, "HealthEcon_discount", "discount", cashflows=[1], rate=-1)["status"] == "error"
    assert (
        run(configs, "HealthEcon_discount", "discount", cashflows=[1], rate=0.03, first_period=2)[
            "status"
        ]
        == "error"
    )


# ----------------------------------------------------------------------
# Markov cohort trace
# ----------------------------------------------------------------------


def test_markov_trace_undiscounted(configs):
    d = run(
        configs,
        "HealthEcon_markov_trace",
        "markov_trace",
        transition_matrix=[[0.9, 0.1], [0, 1]],
        initial=[1, 0],
        state_costs=[100, 0],
        state_utilities=[1, 0],
        cycles=3,
        discount_rate=0.0,
    )["data"]
    # Memberships 1.0, 0.9, 0.81 in the live state over 3 cycles.
    assert d["total_discounted_cost"] == pytest.approx(271.0)  # 100+90+81
    assert d["total_discounted_qaly"] == pytest.approx(2.71)  # 1+0.9+0.81


def test_markov_trace_discounted_and_trace(configs):
    d = run(
        configs,
        "HealthEcon_markov_trace",
        "markov_trace",
        transition_matrix=[[0.9, 0.1], [0, 1]],
        initial=[1, 0],
        state_costs=[100, 0],
        state_utilities=[1, 0],
        cycles=3,
        discount_rate=0.03,
        return_trace=True,
    )["data"]
    # 1 + 0.9/1.03 + 0.81/1.03^2
    assert d["total_discounted_qaly"] == pytest.approx(2.637289, abs=1e-5)
    assert len(d["trace"]) == 3
    assert d["trace"][1]["distribution"][0] == pytest.approx(0.9)


def test_markov_half_cycle_correction(configs):
    base = dict(
        transition_matrix=[[0.9, 0.1], [0, 1]],
        initial=[1, 0],
        state_costs=[100, 0],
        state_utilities=[1, 0],
        cycles=3,
        discount_rate=0.0,
    )
    hc = run(configs, "HealthEcon_markov_trace", "markov_trace", half_cycle_correction=True, **base)[
        "data"
    ]
    # Trapezoid over the four cycle boundaries of three cycles. The time really
    # lived is the integral of 0.9**t from 0 to 3, which is 2.572.
    expected = 0.5 * 1 + 0.9 + 0.81 + 0.5 * 0.729
    assert hc["total_discounted_qaly"] == pytest.approx(expected)
    assert hc["total_discounted_qaly"] == pytest.approx(2.572, abs=0.01)
    assert hc["total_discounted_cost"] == pytest.approx(100 * expected)


@pytest.mark.parametrize("cycles", [1, 10])
def test_half_cycle_correction_keeps_the_time_horizon(configs, cycles):
    """Nobody dies: 10 yearly cycles are 10 years. The answer used to be 9."""
    out = run(
        configs,
        "HealthEcon_markov_trace",
        "markov_trace",
        transition_matrix=[[1.0]],
        initial=[1],
        state_costs=[100],
        state_utilities=[1],
        cycles=cycles,
        discount_rate=0.0,
        half_cycle_correction=True,
        return_trace=True,
    )["data"]
    assert out["total_discounted_qaly"] == pytest.approx(cycles)
    assert out["total_discounted_cost"] == pytest.approx(100 * cycles)
    assert len(out["trace"]) == cycles + 1


def test_repeated_strategy_names_are_refused(configs):
    out = run(
        configs,
        "HealthEcon_icer",
        "icer",
        strategies=[
            {"name": "A", "cost": 1000, "effect": 5},
            {"name": "A", "cost": 9000, "effect": 1},
        ],
    )
    assert out["status"] == "error" and "different names" in out["error"]


@pytest.mark.parametrize(
    "cost,effect,start",
    [
        (12000, 2.0, "costs more, more effective"),
        (8000, 2.0, "dominant"),
        (12000, 1.0, "dominated"),
        (8000, 1.0, "costs less, less effective"),
        (10000, 1.5, "same cost"),
    ],
)
def test_net_benefit_says_what_the_icer_means(configs, cost, effect, start):
    out = run(
        configs,
        "HealthEcon_net_benefit",
        "net_benefit",
        cost=cost,
        effect=effect,
        wtp=50000,
        comparator_cost=10000,
        comparator_effect=1.5,
    )["data"]
    assert out["icer_interpretation"].startswith(start)


def test_markov_bad_matrix(configs):
    # Row does not sum to 1.
    r = run(
        configs,
        "HealthEcon_markov_trace",
        "markov_trace",
        transition_matrix=[[0.8, 0.1], [0, 1]],
        initial=[1, 0],
        state_costs=[1, 0],
        state_utilities=[1, 0],
        cycles=2,
    )
    assert r["status"] == "error"
    assert "sum" in r["error"]


def test_unknown_operation(configs):
    r = HealthEconomicsTool(configs["HealthEcon_icer"]).run({"operation": "nope"})
    assert r["status"] == "error"
    assert "available_operations" in r


# ----------------------------------------------------------------------
# Probabilistic sensitivity analysis (PSA)
# ----------------------------------------------------------------------


def test_psa_fixed_reduces_to_point_estimate(configs):
    # With fixed costs/effects there is no uncertainty, so PSA must reproduce
    # the deterministic net-benefit calculation exactly.
    d = run(
        configs,
        "HealthEcon_psa",
        "psa",
        iterations=50,
        seed=1,
        strategies=[
            {"name": "SoC", "cost": 5000, "effect": 4.0},
            {"name": "New", "cost": 35000, "effect": 5.0},
        ],
        wtp=50000,
        wtp_values=[25000, 30000, 50000],
        baseline="SoC",
    )["data"]
    assert [s["mean_cost"] for s in d["strategies"]] == [5000.0, 35000.0]
    assert [s["mean_effect"] for s in d["strategies"]] == [4.0, 5.0]
    # NMB: SoC 50000*4-5000=195000, New 50000*5-35000=215000.
    nmb = {s["name"]: s["mean_nmb"] for s in d["at_wtp"]["net_monetary_benefit"]}
    assert nmb == {"SoC": 195000.0, "New": 215000.0}
    # No uncertainty => the 95% CI collapses to the point value.
    for s in d["at_wtp"]["net_monetary_benefit"]:
        assert s["nmb_ci_95"] == [nmb[s["name"]], nmb[s["name"]]]
    # Incremental NMB of New vs SoC = +20000, certainly cost-effective.
    inc = d["at_wtp"]["incremental_vs_baseline"][0]
    assert inc["name"] == "New"
    assert inc["mean_incremental_nmb"] == 20000.0
    assert inc["prob_cost_effective"] == 1.0
    # EVPI is zero when there is no uncertainty.
    assert all(c["evpi"] == 0.0 for c in d["ceac"])


def test_psa_ceac_crosses_at_the_icer(configs):
    # SoC and New differ only through uncertain effects; the ICER point
    # estimate is 30000, so P(New cost-effective) should cross 0.5 near there.
    d = run(
        configs,
        "HealthEcon_psa",
        "psa",
        iterations=20000,
        seed=42,
        strategies=[
            {"name": "SoC", "cost": 5000, "effect": {"dist": "normal", "mean": 4.0, "sd": 0.3}},
            {"name": "New", "cost": 35000, "effect": {"dist": "normal", "mean": 5.0, "sd": 0.6}},
        ],
        wtp_values=[0, 30000, 100000],
    )["data"]
    probs = {c["wtp"]: {p["name"]: p["prob"] for p in c["prob_cost_effective"]} for c in d["ceac"]}
    # Probabilities are a proper distribution at every threshold.
    for row in probs.values():
        assert row["SoC"] + row["New"] == pytest.approx(1.0)
    # Monotone acceptance of the more-effective option as WTP rises.
    assert probs[0]["New"] < probs[30000]["New"] < probs[100000]["New"]
    assert probs[0]["New"] < 0.05
    assert probs[30000]["New"] == pytest.approx(0.5, abs=0.05)
    assert probs[100000]["New"] > 0.8


def test_psa_seed_is_reproducible(configs):
    args = dict(
        iterations=500,
        seed=123,
        strategies=[
            {"name": "A", "cost": {"dist": "gamma", "shape": 100, "scale": 50}, "effect": 4.0},
            {"name": "B", "cost": {"dist": "gamma", "shape": 49, "scale": 714.3}, "effect": 5.0},
        ],
        wtp_values=[50000],
    )
    d1 = run(configs, "HealthEcon_psa", "psa", **args)["data"]
    d2 = run(configs, "HealthEcon_psa", "psa", **args)["data"]
    assert d1 == d2


def test_psa_gamma_mean_recovered(configs):
    # A gamma(shape, scale) has mean shape*scale; the sample mean should be close.
    d = run(
        configs,
        "HealthEcon_psa",
        "psa",
        iterations=40000,
        seed=5,
        strategies=[{"name": "A", "cost": {"dist": "gamma", "shape": 9, "scale": 1000}, "effect": 1.0}],
        wtp_values=[1000],
    )["data"]
    assert d["strategies"][0]["mean_cost"] == pytest.approx(9000.0, rel=0.02)


def test_psa_wtp_range_grid(configs):
    d = run(
        configs,
        "HealthEcon_psa",
        "psa",
        iterations=10,
        seed=1,
        strategies=[{"name": "A", "cost": 1, "effect": 1}],
        wtp_range={"min": 0, "max": 100000, "step": 25000},
    )["data"]
    assert [c["wtp"] for c in d["ceac"]] == [0.0, 25000.0, 50000.0, 75000.0, 100000.0]


def test_psa_requires_a_threshold(configs):
    r = run(
        configs,
        "HealthEcon_psa",
        "psa",
        strategies=[{"name": "A", "cost": 1, "effect": 1}],
    )
    assert r["status"] == "error"
    assert "wtp" in r["error"]


def test_psa_rejects_unknown_distribution(configs):
    r = run(
        configs,
        "HealthEcon_psa",
        "psa",
        strategies=[{"name": "A", "cost": {"dist": "weibull", "k": 1}, "effect": 1}],
        wtp=50000,
    )
    assert r["status"] == "error"
    assert "unknown dist" in r["error"]


def test_psa_rejects_bad_baseline(configs):
    r = run(
        configs,
        "HealthEcon_psa",
        "psa",
        strategies=[{"name": "A", "cost": 1, "effect": 1}],
        wtp=50000,
        baseline="Z",
    )
    assert r["status"] == "error"
    assert "baseline" in r["error"]
