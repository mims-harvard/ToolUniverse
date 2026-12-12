"""MR-Egger must orient instruments to the exposure-increasing allele (bx > 0).

Per Bowden, Davey Smith & Burgess (Int J Epidemiol 2015, 44:512-525) and
TwoSampleMR::mr_egger_regression (MRCIEU/TwoSampleMR/R/mr.R), flipping a
SNP's coding allele negates both beta_exposure and beta_outcome, so MR-Egger
orients every instrument to beta_exposure > 0 before fitting the intercept
regression. Without orientation, recoding an arbitrary subset of SNPs changes
both the Egger slope and the directional-pleiotropy intercept.
"""

import math

import pytest

from tooluniverse.mendelian_randomization_tool import MendelianRandomizationTool

pytestmark = pytest.mark.unit

BX_POS = [0.10, 0.20, 0.15, 0.30, 0.25, 0.18]
BXSE = [0.02, 0.03, 0.02, 0.03, 0.02, 0.03]
BYSE = [0.02, 0.025, 0.02, 0.03, 0.02, 0.025]


def _tool():
    return MendelianRandomizationTool({"name": "MR_estimate"})


def test_egger_is_invariant_to_flipping_coding_alleles():
    # Noisy outcome with directional pleiotropy on exposure-increasing alleles.
    by_pos = [0.085, 0.125, 0.110, 0.175, 0.160, 0.115]
    flips = [1, -1, 1, -1, 1, -1]
    bx_mixed = [s * b for s, b in zip(flips, BX_POS)]
    by_mixed = [s * b for s, b in zip(flips, by_pos)]

    ref = _tool().run(
        {
            "beta_exposure": BX_POS,
            "se_exposure": BXSE,
            "beta_outcome": by_pos,
            "se_outcome": BYSE,
        }
    )
    mixed = _tool().run(
        {
            "beta_exposure": bx_mixed,
            "se_exposure": BXSE,
            "beta_outcome": by_mixed,
            "se_outcome": BYSE,
        }
    )
    assert ref["status"] == "success" and mixed["status"] == "success"

    for key in ("estimate", "se", "p_value"):
        assert math.isclose(
            mixed["data"]["estimates"]["mr_egger"][key],
            ref["data"]["estimates"]["mr_egger"][key],
            rel_tol=1e-12,
            abs_tol=1e-12,
        )
        assert math.isclose(
            mixed["data"]["egger_intercept"][key],
            ref["data"]["egger_intercept"][key],
            rel_tol=1e-12,
            abs_tol=1e-12,
        )


def test_egger_recovers_slope_and_intercept_with_mixed_sign_exposure_betas():
    theta, alpha = 0.5, 0.03
    flips = [1, -1, 1, -1, 1, -1]
    bx_mixed = [s * b for s, b in zip(flips, BX_POS)]
    by_mixed = [s * (alpha + theta * b) for s, b in zip(flips, BX_POS)]

    out = _tool().run(
        {
            "beta_exposure": bx_mixed,
            "se_exposure": BXSE,
            "beta_outcome": by_mixed,
            "se_outcome": BYSE,
        }
    )
    assert out["status"] == "success"
    assert math.isclose(
        out["data"]["estimates"]["mr_egger"]["estimate"], theta, abs_tol=1e-9
    )
    assert math.isclose(out["data"]["egger_intercept"]["estimate"], alpha, abs_tol=1e-9)


def test_egger_intercept_sign_preserved_when_all_exposure_betas_are_negative():
    theta, alpha = 0.5, 0.03
    bx_neg = [-b for b in BX_POS]
    by_neg = [-(alpha + theta * b) for b in BX_POS]

    out = _tool().run(
        {
            "beta_exposure": bx_neg,
            "se_exposure": BXSE,
            "beta_outcome": by_neg,
            "se_outcome": BYSE,
        }
    )
    assert out["status"] == "success"
    assert math.isclose(
        out["data"]["estimates"]["mr_egger"]["estimate"], theta, abs_tol=1e-9
    )
    assert math.isclose(out["data"]["egger_intercept"]["estimate"], alpha, abs_tol=1e-9)
