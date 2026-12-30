"""Regression guard: PopGen_inbreeding used F_t = base + (1 - base) * F_{t-1}
for every mating type. That holds for selfing. A sib pair also shares its
grandparents, so three full-sib matings gave F = 0.578 where the pedigree
gives 0.5.

The expected values here are computed from the pedigrees themselves with the
kinship recursion, not from the closed-form recurrences the tool uses.
"""

from functools import cache

import pytest

from tooluniverse.popgen_tool import PopGenTool

pytestmark = pytest.mark.unit


def _tool_f(pedigree, generations):
    result = PopGenTool({"name": "popgen_test"}).run(
        {"operation": "inbreeding", "pedigree": pedigree, "generations": generations}
    )
    assert result["status"] == "success"
    return result["data"]


def _pedigree_f(parents_of, couple, generations):
    """F of the offspring of ``couple(t)`` for t = 0 .. generations - 1.

    ``parents_of((t, i))`` gives the two parents of an individual, generation 0
    being unrelated founders.
    """

    @cache
    def kinship(a, b):
        if a[0] < b[0]:
            a, b = b, a
        if a[0] == 0:
            return 0.5 if a == b else 0.0
        father, mother = parents_of(a)
        if a == b:
            return 0.5 * (1 + kinship(father, mother))
        return 0.5 * (kinship(father, b) + kinship(mother, b))

    return [kinship(*couple(t)) for t in range(1, generations + 1)]


def _full_sib(ind):
    t, _ = ind
    return (t - 1, 0), (t - 1, 1)


def _half_sib(ind):
    # One sire per generation, mated to a different half sister for each offspring.
    t, i = ind
    return (t - 1, 0), (t - 1, i + 1)


def _double_first_cousin(ind):
    # Two couples per generation; each new couple takes one child of each.
    t, i = ind
    return ((t - 1, 0), (t - 1, 2)) if i in (0, 1) else ((t - 1, 1), (t - 1, 3))


@pytest.mark.parametrize(
    "pedigree, parents_of, couple",
    [
        ("full-sib", _full_sib, lambda t: ((t, 0), (t, 1))),
        ("half-sib", _half_sib, lambda t: ((t, 0), (t, 1))),
    ],
)
def test_repeated_sib_mating_matches_the_pedigree(pedigree, parents_of, couple):
    expected = _pedigree_f(parents_of, couple, 8)
    data = _tool_f(pedigree, 8)
    assert data["F_per_generation"] == pytest.approx(expected, abs=1e-6)
    assert data["heterozygosity_retained"] == pytest.approx(1 - expected[-1], abs=1e-6)


def test_repeated_double_first_cousin_mating_matches_the_pedigree():
    # The first generation of couples are founders, so cousins exist from t = 2.
    expected = _pedigree_f(_double_first_cousin, lambda t: ((t, 0), (t, 2)), 9)
    assert expected[0] == 0.0
    data = _tool_f("double-first-cousin", 8)
    assert data["F_per_generation"] == pytest.approx(expected[1:], abs=1e-6)


def test_three_full_sib_matings_reach_one_half():
    # Falconer & Mackay, Introduction to Quantitative Genetics, table 5.1.
    assert _tool_f("full-sib", 3)["F_per_generation"] == [0.25, 0.375, 0.5]


def test_selfing_and_single_matings_are_unchanged():
    assert _tool_f("self", 4)["F_per_generation"] == [0.5, 0.75, 0.875, 0.9375]
    for pedigree, f in [
        ("full-sib", 0.25),
        ("half-sib", 0.125),
        ("double-first-cousin", 0.125),
        ("first-cousin", 0.0625),
        ("second-cousin", 0.015625),
    ]:
        assert _tool_f(pedigree, 1)["cumulative_F"] == f
