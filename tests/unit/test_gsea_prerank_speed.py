"""The permutation null looks only at set members and gives the same scores."""

import numpy as np
import pytest

from tooluniverse.gsea_prerank_tool import GSEAPrerankTool


@pytest.mark.parametrize(
    "n_hits,weight", [(2, 1.0), (15, 0.5), (300, 1.0), (2400, 2.0)]
)
def test_null_scores_equal_the_full_running_sum(n_hits, weight):
    rng = np.random.default_rng(1)
    scores = np.sort(rng.normal(size=2500))[::-1]
    scores[1000:1300] = 0.0  # genes without a signal
    draws = [rng.choice(2500, n_hits, replace=False) for _ in range(200)]

    full = [GSEAPrerankTool._running_es(scores, d, weight) for d in draws]
    fast = GSEAPrerankTool._null_es(
        np.abs(scores) ** weight, iter(draws), n_hits, 200, scores, weight
    )

    np.testing.assert_allclose(fast, full, rtol=0, atol=1e-10)


def test_a_set_without_any_signal_scores_zero():
    weights = np.zeros(2500)
    fast = GSEAPrerankTool._null_es(weights, iter([np.array([3, 9])]), 2, 1)
    assert fast.tolist() == [0.0]


def test_a_full_library_run_does_not_sum_the_whole_ranking(monkeypatch):
    """20,000 genes and 1,000 permutations took half a second for each set."""
    calls = []
    original = GSEAPrerankTool._running_es

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(GSEAPrerankTool, "_running_es", staticmethod(counted))
    rng = np.random.default_rng(2)
    genes = [f"g{i}" for i in range(20000)]
    ranked = dict(zip(genes, rng.normal(size=20000).tolist()))
    sets = {f"s{j}": genes[j * 50 : j * 50 + 50] for j in range(5)}
    tool = GSEAPrerankTool({"name": "GSEA_prerank", "type": "GSEAPrerankTool"})

    result = tool.run({"ranked_genes": ranked, "gene_sets": sets})

    assert result["status"] == "success"
    assert len(calls) == 5  # once for each observed set


@pytest.mark.parametrize(
    "hits,running_sum_says",
    [((0, 2000), -0.5), ((500, 850, 1500), 0.250250125062531)],
)
def test_a_tie_between_the_largest_rise_and_fall_keeps_the_running_sum_sign(
    hits, running_sum_says
):
    """On an exact tie the two ways of scoring report opposite signs.

    Scanning only the members covers every extremum but not which of two equal
    ones comes first. With the first and last gene of a 2001-gene ranking drawn
    at weight 0, where every gene weighs 1, the sum rises to +0.5 and falls to
    -0.5: the scan reports +0.5 and the full running sum reports -0.5, its
    answer decided by the rounding it accumulated over 1999 additions. The
    observed score is the running sum's and the p-value compares the two by
    sign, so the null has to answer the same way, not the more accurate way.
    """
    n = 2001
    scores = np.ones(n)
    drawn = np.array(hits)

    assert GSEAPrerankTool._running_es(scores, drawn, 0.0) == pytest.approx(
        running_sum_says
    )
    fast = GSEAPrerankTool._null_es(
        np.ones(n), iter([drawn]), len(hits), 1, scores, 0.0
    )
    assert fast[0] == pytest.approx(running_sum_says)
