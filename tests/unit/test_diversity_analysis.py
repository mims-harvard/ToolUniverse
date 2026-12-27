"""Unit tests for DiversityAnalysisTool: alpha diversity, beta diversity and
Hurlbert rarefaction. Pure arithmetic, no network. Every pinned value is
hand-derived from the defining formula (and the abundance beta metrics agree
with scipy's braycurtis/canberra/euclidean)."""

import json
import math
import os

import pytest

from tooluniverse.diversity_analysis_tool import DiversityAnalysisTool

pytestmark = pytest.mark.unit

DATA_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
    "src",
    "tooluniverse",
    "data",
)


@pytest.fixture(scope="module")
def configs():
    with open(os.path.join(DATA_DIR, "diversity_analysis_tools.json")) as fh:
        return {c["name"]: c for c in json.load(fh)}


def run(configs, name, op, **arguments):
    return DiversityAnalysisTool(configs[name]).run({"operation": op, **arguments})


# ----------------------------------------------------------------------
# Alpha diversity
# ----------------------------------------------------------------------


def test_alpha_core_indices(configs):
    # counts [10,20,30,40], p=[.1,.2,.3,.4].
    d = run(configs, "Diversity_alpha", "alpha", counts=[10, 20, 30, 40])["data"]
    assert d["observed_species"] == 4
    assert d["individuals"] == 100
    assert d["shannon"] == pytest.approx(1.279854, abs=1e-5)  # nats
    assert d["shannon_units"] == "nats"
    assert d["simpson_index"] == pytest.approx(0.30, abs=1e-6)  # sum p^2
    assert d["gini_simpson"] == pytest.approx(0.70, abs=1e-6)
    assert d["inverse_simpson"] == pytest.approx(10.0 / 3.0, abs=1e-5)
    assert d["pielou_evenness"] == pytest.approx(1.279854 / math.log(4), abs=1e-5)
    # Hill numbers: q0=S, q1=exp(H), q2=1/D.
    assert d["hill_q0"] == pytest.approx(4.0)
    assert d["hill_q1"] == pytest.approx(math.exp(1.279854), abs=1e-4)
    assert d["hill_q2"] == pytest.approx(10.0 / 3.0, abs=1e-5)


def test_alpha_shannon_base(configs):
    d2 = run(configs, "Diversity_alpha", "alpha", counts=[10, 20, 30, 40], base=2)["data"]
    assert d2["shannon"] == pytest.approx(1.279854 / math.log(2), abs=1e-5)
    assert d2["shannon_units"] == "bits"
    d10 = run(configs, "Diversity_alpha", "alpha", counts=[10, 20, 30, 40], base=10)["data"]
    assert d10["shannon"] == pytest.approx(1.279854 / math.log(10), abs=1e-5)


def test_alpha_count_estimators(configs):
    # v=[1,1,1,2,2,3,5,10]: S=8, singletons F1=3, doubletons F2=2, N=25.
    d = run(configs, "Diversity_alpha", "alpha", counts=[1, 1, 1, 2, 2, 3, 5, 10])["data"]
    assert d["singletons"] == 3
    assert d["doubletons"] == 2
    assert d["chao1"] == pytest.approx(8 + 9 / 4, abs=1e-6)  # 10.25
    assert d["chao1_bias_corrected"] == pytest.approx(8 + 3 * 2 / (2 * 3), abs=1e-6)  # 9.0
    assert d["goods_coverage"] == pytest.approx(1 - 3 / 25, abs=1e-6)  # 0.88
    assert d["ace"] == pytest.approx(11.880165, abs=1e-4)
    # Fisher's alpha solves S = a*ln(1+N/a).
    a = d["fisher_alpha"]
    assert a * math.log1p(25 / a) == pytest.approx(8.0, abs=1e-3)


def test_alpha_chao1_no_doubletons(configs):
    # F2 == 0 falls back to S + F1(F1-1)/2.
    d = run(configs, "Diversity_alpha", "alpha", counts=[1, 1, 5, 10])["data"]
    # S=4, F1=2, F2=0 -> 4 + 2*1/2 = 5.
    assert d["chao1"] == pytest.approx(5.0, abs=1e-6)


def test_alpha_relative_abundances_null_estimators(configs):
    # Non-integer abundances: count-based estimators are undefined, not guessed.
    d = run(configs, "Diversity_alpha", "alpha", counts=[0.1, 0.2, 0.3, 0.4])["data"]
    assert d["observed_species"] == 4
    assert d["shannon"] == pytest.approx(1.279854, abs=1e-5)
    assert d["chao1"] is None
    assert d["ace"] is None
    assert d["fisher_alpha"] is None
    assert d["goods_coverage"] is None
    assert "note" in d


def test_alpha_zeros_ignored_and_single_species(configs):
    d = run(configs, "Diversity_alpha", "alpha", counts=[5, 0, 0])["data"]
    assert d["observed_species"] == 1
    assert d["shannon"] == pytest.approx(0.0, abs=1e-9)
    assert d["pielou_evenness"] is None  # undefined for S=1


# ----------------------------------------------------------------------
# Beta diversity
# ----------------------------------------------------------------------


def test_beta_pairwise_all_metrics(configs):
    d = run(configs, "Diversity_beta", "beta", sample1=[1, 2, 3], sample2=[0, 2, 4])[
        "data"
    ]["dissimilarities"]
    assert d["bray_curtis"] == pytest.approx(2 / 12, abs=1e-6)  # scipy: 0.166667
    assert d["jaccard"] == pytest.approx(1 / 3, abs=1e-6)  # shared 2 of 3
    assert d["sorensen"] == pytest.approx(0.2, abs=1e-6)
    assert d["canberra"] == pytest.approx(1 + 1 / 7, abs=1e-6)  # scipy: 1.142857
    assert d["euclidean"] == pytest.approx(math.sqrt(2), abs=1e-6)
    assert d["morisita_horn"] == pytest.approx(1 - 32 / 34, abs=1e-6)  # 0.058824
    assert d["whittaker"] == pytest.approx(0.2, abs=1e-6)  # 3/2.5 - 1


def test_beta_identical_samples_zero(configs):
    d = run(configs, "Diversity_beta", "beta", sample1=[3, 1, 4], sample2=[3, 1, 4])[
        "data"
    ]["dissimilarities"]
    for m in ("bray_curtis", "jaccard", "sorensen", "canberra", "euclidean", "morisita_horn", "whittaker"):
        assert d[m] == pytest.approx(0.0, abs=1e-9)


def test_beta_length_mismatch_errors(configs):
    r = run(configs, "Diversity_beta", "beta", sample1=[1, 2, 3], sample2=[1, 2])
    assert r["status"] == "error"
    assert "same length" in r["error"]


def test_beta_matrix_mode(configs):
    r = run(
        configs,
        "Diversity_beta",
        "beta",
        matrix=[[1, 0, 0], [0, 1, 0], [1, 1, 0]],
        metric="bray_curtis",
        labels=["a", "b", "c"],
    )["data"]
    assert r["metric"] == "bray_curtis"
    assert r["labels"] == ["a", "b", "c"]
    dm = r["distance_matrix"]
    assert dm[0][0] == 0.0
    assert dm[0][1] == pytest.approx(1.0, abs=1e-6)
    assert dm[0][2] == pytest.approx(1 / 3, abs=1e-6)
    assert dm[1][2] == pytest.approx(1 / 3, abs=1e-6)
    assert dm[0][1] == dm[1][0]  # symmetric


def test_beta_unknown_metric_errors(configs):
    r = run(configs, "Diversity_beta", "beta", matrix=[[1, 0], [0, 1]], metric="nope")
    assert r["status"] == "error"


# ----------------------------------------------------------------------
# Rarefaction
# ----------------------------------------------------------------------


def test_rarefaction_single_depth(configs):
    r = run(configs, "Diversity_rarefaction", "rarefaction", counts=[1, 1, 2], depth=2)[
        "data"
    ]
    assert r["observed_species"] == 3
    assert r["individuals"] == 4
    assert r["expected_species"] == pytest.approx(11 / 6, abs=1e-6)  # 1.833333


def test_rarefaction_curve(configs):
    r = run(
        configs, "Diversity_rarefaction", "rarefaction", counts=[1, 1, 2], depths=[1, 2, 3, 4, 5]
    )["data"]
    curve = {row["depth"]: row["expected_species"] for row in r["rarefaction"]}
    assert curve[1] == pytest.approx(1.0, abs=1e-6)
    assert curve[2] == pytest.approx(11 / 6, abs=1e-6)
    assert curve[3] == pytest.approx(2.5, abs=1e-6)
    assert curve[4] == pytest.approx(3.0, abs=1e-6)  # full sample = observed
    assert curve[5] is None  # beyond the total individuals


def test_rarefaction_requires_integers(configs):
    r = run(configs, "Diversity_rarefaction", "rarefaction", counts=[1.5, 2.0], depth=1)
    assert r["status"] == "error"
    assert "integer" in r["error"]


# ----------------------------------------------------------------------
# Shared / errors
# ----------------------------------------------------------------------


def test_missing_and_bad_inputs(configs):
    assert run(configs, "Diversity_alpha", "alpha")["status"] == "error"
    assert run(configs, "Diversity_alpha", "alpha", counts=[])["status"] == "error"
    assert run(configs, "Diversity_alpha", "alpha", counts=[0, 0])["status"] == "error"
    assert run(configs, "Diversity_alpha", "alpha", counts=[1, -2])["status"] == "error"
    assert (
        run(configs, "Diversity_alpha", "alpha", counts=[1, 2], base=1)["status"]
        == "error"
    )


def test_unknown_operation(configs):
    r = DiversityAnalysisTool(configs["Diversity_alpha"]).run({"operation": "nope"})
    assert r["status"] == "error"
    assert "available_operations" in r
