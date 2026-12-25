"""Enrichment scores come from the set members only, and rounding decides nothing."""

from fractions import Fraction

import numpy as np
import pytest

from tooluniverse.gsea_prerank_tool import GSEAPrerankTool

pytestmark = pytest.mark.unit


def _running_sum_score(scores, hits, weight):
    """The definition: walk the whole ranking and keep the largest deviation."""
    member = np.zeros(len(scores), dtype=bool)
    member[hits] = True
    rise = np.where(member, np.abs(scores) ** weight, 0.0)
    if rise.sum() == 0:
        return 0.0
    fall = ~member / (len(scores) - len(hits))
    running = np.cumsum(rise / rise.sum() - fall)
    return running[np.argmax(np.abs(running))]


def _run(ranked, **arguments):
    tool = GSEAPrerankTool({"name": "GSEA_prerank", "type": "GSEAPrerankTool"})
    return tool.run({"ranked_genes": ranked, **arguments})


@pytest.mark.parametrize(
    "n_hits,weight", [(2, 1.0), (15, 0.5), (300, 1.0), (2400, 2.0)]
)
def test_scores_equal_the_full_running_sum(n_hits, weight):
    rng = np.random.default_rng(1)
    scores = np.sort(rng.normal(size=2500))[::-1]
    scores[1000:1300] = 0.0  # genes without a signal
    draws = np.sort(
        [rng.choice(2500, n_hits, replace=False) for _ in range(200)], axis=1
    )

    fast, _ = GSEAPrerankTool._enrichment_scores(np.abs(scores) ** weight, draws)

    full = [_running_sum_score(scores, d, weight) for d in draws]
    np.testing.assert_allclose(fast, full, rtol=0, atol=1e-10)


def test_a_set_without_any_signal_scores_zero():
    fast, _ = GSEAPrerankTool._enrichment_scores(np.zeros(2500), np.array([[3, 9]]))
    assert fast.tolist() == [0.0]


@pytest.mark.parametrize(
    "members,expected",
    [((0, 2000), 0.5), ((0, 1000, 1999), 1 / 3), ((1000, 1001), -1000 / 1999)],
)
def test_of_an_equal_rise_and_fall_the_first_one_counts(members, expected):
    """Members at both ends of 2001 equal genes: up to +0.5, then down to -0.5.

    Rounding used to choose the sign, so the observed set and a random draw of
    the very same genes could get opposite ones.
    """
    fast, _ = GSEAPrerankTool._enrichment_scores(np.ones(2001), np.array([members]))
    assert fast[0] == pytest.approx(expected, abs=1e-12)


def _exact_score(members, n):
    """Score of a set among n genes of equal weight, in whole fractions."""
    level = best = Fraction(0)
    for rank in range(n):
        if rank in members:
            level += Fraction(1, len(members))
        else:
            level -= Fraction(1, n - len(members))
        if abs(level) > abs(best):
            best = level
    return best


@pytest.mark.parametrize("members", [(1, 2, 4, 20), (3, 7, 8, 9, 15, 30)])
def test_the_p_value_equals_the_one_counted_with_fractions(members):
    """Genes of equal weight give the same score again and again.

    Every repeat of the observed score is "at least as extreme". Compared as
    floats, a repeat counted or not depending on its last digit.
    """
    n = 60
    ranked = {f"g{i}": 1.0 + 1e-12 * (n - i) for i in range(n)}  # keeps the order
    row = _run(ranked, gene_set=[f"g{i}" for i in members], weight=0)
    row = row["data"]["results"][0]

    rng = np.random.default_rng(0)
    null = [
        _exact_score(set(rng.choice(n, len(members), replace=False).tolist()), n)
        for _ in range(1000)
    ]
    observed = _exact_score(set(members), n)
    assert observed > 0
    same_sign = sum(x >= 0 for x in null)
    p = (sum(x >= observed for x in null) + 1) / (same_sign + 1)
    assert row["es"] == pytest.approx(float(observed))
    assert row["p_value"] == pytest.approx(p, abs=1e-12)


def test_weight_zero_is_used_and_not_replaced_by_the_default():
    ranked = {f"g{i}": float(20 - i) for i in range(20)}
    result = _run(ranked, gene_set=["g0", "g19"], weight=0)
    assert result["metadata"]["weight"] == 0
    assert result["data"]["results"][0]["es"] == pytest.approx(0.5)


def test_a_set_of_every_ranked_gene_has_a_score():
    ranked = {f"g{i}": float(20 - i) for i in range(20)}
    row = _run(ranked, gene_set=list(ranked))["data"]["results"][0]
    assert (row["es"], row["p_value"]) == (pytest.approx(1.0), 1.0)


@pytest.mark.parametrize("bad", [{"weight": -1}, {"n_permutations": 0}])
def test_an_impossible_setting_is_an_error(bad):
    ranked = {f"g{i}": float(20 - i) for i in range(20)}
    assert _run(ranked, gene_set=["g0", "g1"], **bad)["status"] == "error"


def test_the_largest_array_grows_with_the_set_not_with_the_ranking(monkeypatch):
    """20,000 genes and 1,000 permutations took half a second for each set."""
    shapes = []
    original = GSEAPrerankTool._enrichment_scores

    def recorded(weights, hits):
        shapes.append(hits.shape)
        return original(weights, hits)

    monkeypatch.setattr(GSEAPrerankTool, "_enrichment_scores", staticmethod(recorded))
    rng = np.random.default_rng(2)
    ranked = {f"g{i}": x for i, x in enumerate(rng.normal(size=20000).tolist())}
    sets = {f"s{j}": [f"g{i}" for i in range(j * 50, j * 50 + 50)] for j in range(5)}

    assert _run(ranked, gene_sets=sets)["status"] == "success"
    assert shapes == [(1, 50), (400, 50), (400, 50), (200, 50)] * 5
