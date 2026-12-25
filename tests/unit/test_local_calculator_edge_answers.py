"""Local calculators that returned a wrong or empty answer as a success.

Reference values come from the authors' own code: TwoSampleMR (mr.R) for
Mendelian randomization, YuanyueLi/SpectralEntropy for the weighted entropy
similarity, and closed forms elsewhere.
"""

import importlib.util
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from tooluniverse.coexpression_module_tool import CoexpressionModuleTool
from tooluniverse.colocalization_tool import ColocalizationTool
from tooluniverse.dn_ds_tool import DnDsTool
from tooluniverse.expression_anova_tool import ExpressionANOVAPerGeneTool
from tooluniverse.finemap_abf_tool import FinemapABFTool
from tooluniverse.gsva_tool import GSVATool
from tooluniverse.mendelian_randomization_tool import MendelianRandomizationTool
from tooluniverse.phykit_tool import PhyKITTool
from tooluniverse.popgen_tool import PopGenTool
from tooluniverse.spectral_match_tool import SpectralMatchTool
from tooluniverse.spredixcan_tool import SPrediXcanTool
from tooluniverse.ssgsea_tool import SSGSEATool
from tooluniverse.variant_fraction_tool import CodingVariantFractionTool

pytestmark = pytest.mark.unit

NAN = float("nan")
ROOT = Path(__file__).resolve().parents[2]


def ok(tool, **arguments):
    out = tool({}).run(arguments)
    assert out["status"] == "success", out
    return out["data"]


def refused(tool, **arguments):
    out = tool({}).run(arguments)
    assert out["status"] == "error", out
    return out["error"]


# ---------------------------------------------------------------- p-values


def test_spredixcan_keeps_a_very_small_p():
    d = ok(SPrediXcanTool, weight=[1, 1], gwas_z=[20 / math.sqrt(2)] * 2)
    assert d["p_value"] == pytest.approx(5.5072482372e-89, rel=1e-6)
    assert "missing" in refused(SPrediXcanTool, weight=[1, NAN], gwas_z=[1, 1])


MR = dict(
    beta_exposure=[0.1, 0.12, 0.2, 0.15],
    se_exposure=[0.01] * 4,
    beta_outcome=[0.051, 0.058, 0.101, 0.075],
    se_outcome=[0.005] * 4,
)


def test_mr_p_values_follow_twosamplemr():
    d = ok(MendelianRandomizationTool, **MR)
    ivw, egger = d["estimates"]["ivw"], d["estimates"]["mr_egger"]
    assert 0 < ivw["p_value"] < 1e-100
    # t = 7.6926 on 2 degrees of freedom; the normal gave 1.4e-14
    assert egger["p_value"] == pytest.approx(0.0164822795, rel=1e-6)
    assert d["heterogeneity"]["q_p_value"] == pytest.approx(0.95, abs=0.06)


def test_mr_weighted_median_uses_second_order_weights():
    bx, sx = np.array([0.1, 0.3, 0.2]), np.array([0.05, 0.01, 0.02])
    by, sy = np.array([0.2, 0.03, 0.08]), np.array([0.01, 0.02, 0.02])
    d = ok(
        MendelianRandomizationTool,
        beta_exposure=bx.tolist(),
        se_exposure=sx.tolist(),
        beta_outcome=by.tolist(),
        se_outcome=sy.tolist(),
    )
    ratio = by / bx
    w = 1 / (sy**2 / bx**2 + by**2 * sx**2 / bx**4)
    order = np.argsort(ratio)
    mid = (np.cumsum(w[order]) - 0.5 * w[order]) / w.sum()
    expected = np.interp(0.5, mid, ratio[order])
    assert d["estimates"]["weighted_median"]["estimate"] == pytest.approx(expected)


def test_mr_egger_says_when_it_cannot_be_computed():
    out = MendelianRandomizationTool({}).run({**MR, "beta_exposure": [0.1] * 4})
    egger = out["data"]["estimates"]["mr_egger"]
    assert egger == {"estimate": None, "se": None, "p_value": None}
    assert "not computed" in out["metadata"]["note"]
    assert "missing" in refused(
        MendelianRandomizationTool, **{**MR, "se_outcome": [0.01, NAN, 0.01, 0.01]}
    )


# --------------------------------------------------------- spectral entropy


def test_entropy_score_uses_the_published_weighting():
    d = ok(
        SpectralMatchTool,
        operation="entropy",
        spectrum1=[[69.071, 7.917962], [86.066, 1.021589], [86.0969, 100.0]],
        spectrum2=[[41.04, 37.16], [69.07, 66.83], [86.1, 999.0]],
        tolerance=0.05,
    )

    def entropy(p):
        p = np.asarray(p, dtype=float)
        p = p[p > 0] / p.sum()
        return float(-(p * np.log(p)).sum())

    def similarity(a, b):
        return 1 - (2 * entropy(a + b) - entropy(a) - entropy(b)) / math.log(4)

    # columns: 41.04, 69.07, 86.066, 86.0969
    a = np.array([0, 7.917962, 1.021589, 100.0])
    b = np.array([37.16, 66.83, 0, 999.0])
    a, b = a / a.sum(), b / b.sum()
    assert d["unweighted_score"] == pytest.approx(similarity(a, b), abs=1e-6)
    a, b = (x ** (0.25 + 0.25 * entropy(x)) * (x > 0) for x in (a, b))
    expected = similarity(a / a.sum(), b / b.sum())
    assert d["score"] == pytest.approx(expected, abs=1e-6)
    assert abs(d["score"] - d["unweighted_score"]) > 0.02


# ------------------------------------------------------------ genetics


def test_coloc_names_the_hypothesis_that_wins():
    se = [0.02] * 5
    none, one = [0.0] * 5, [0.3, 0, 0, 0, 0]
    cases = (
        (none, none, "no association"),
        (one, none, "trait 1"),
        (none, one, "trait 2"),
    )
    for b1, b2, words in cases:
        d = ok(ColocalizationTool, beta1=b1, se1=se, beta2=b2, se2=se)
        assert words in d["interpretation"]


def test_coloc_and_finemap_refuse_what_they_cannot_use():
    base = dict(beta1=[0.1, 0.2], se1=[0.1, 0.1], beta2=[0.1, 0.2], se2=[0.1, 0.1])
    assert "missing" in refused(ColocalizationTool, **{**base, "beta1": [NAN, 0.1]})
    for bad in ({"p1": -1}, {"p12": 0}, {"sd_prior": 0}):
        assert next(iter(bad)) in refused(ColocalizationTool, **base, **bad)
    assert "missing" in refused(FinemapABFTool, beta=[NAN, 0.1], se=[0.1, 0.1])
    assert "sd_prior" in refused(
        FinemapABFTool, beta=[0, 0.1], se=[0.1, 0.1], sd_prior=0
    )
    assert "rs1" in refused(
        FinemapABFTool, beta=[0.1, 0.3, 0.1], se=[0.05] * 3, snp=["rs1", "rs1", "rs2"]
    )
    tiny = ok(FinemapABFTool, beta=[0.1, 0.1], se=[1e-9, 1e-9])
    assert tiny["top_pip"] == pytest.approx(0.5)


def haplotypes(**arguments):
    return ok(PopGenTool, operation="haplotype_count", **arguments)


def test_haplotype_estimate_never_exceeds_the_chromosomes():
    d = haplotypes(n_snps=20, generations=10, recomb_rate=0.01)
    assert d["estimated_distinct_haplotypes"] is None
    assert "population_size" in d["note"]
    d = haplotypes(n_snps=20, generations=10, recomb_rate=0.01, population_size=100)
    assert d["max_possible_haplotypes"] == 200
    assert 30 < d["estimated_distinct_haplotypes"] < 60
    again = haplotypes(n_snps=20, generations=10, recomb_rate=0.01, population_size=100)
    assert again == d


def test_haplotype_simulation_agrees_with_exact_cases():
    """Generation 0 keeps two founders; one meiosis at r = 0.5 is a uniform draw."""
    d = haplotypes(n_snps=6, generations=0, population_size=50)
    assert d["estimated_distinct_haplotypes"] == 2
    d = haplotypes(n_snps=6, generations=5, recomb_rate=0, population_size=50)
    assert d["estimated_distinct_haplotypes"] <= 2
    d = haplotypes(n_snps=8, generations=12, recomb_rate=0.5, population_size=100)
    assert d["estimated_distinct_haplotypes"] == pytest.approx(130, abs=20)


def test_a_large_haplotype_simulation_is_not_started():
    d = haplotypes(n_snps=50, generations=100, population_size=100000)
    assert d["estimated_distinct_haplotypes"] is None
    assert "Not simulated" in d["note"] and d["max_possible_haplotypes"] == 200000
    assert "population_size" in refused(
        PopGenTool, operation="haplotype_count", n_snps=5, population_size=0
    )


def test_dn_ds_leaves_stop_codons_out():
    a = "ATGAAACCCGGGTTTGCTGCAACC"
    b = "ATGAAGCCCGGGTTTGATGCAACC"
    plain = ok(DnDsTool, seq1=a, seq2=b)
    stop = ok(DnDsTool, seq1=a + "TAA", seq2=b + "TGA")
    assert stop["stop_codons_skipped"] == 1
    for key in ("dN", "dS", "Nd", "Sd", "codons_compared"):
        assert stop[key] == plain[key]
    assert "different lengths" in ok(DnDsTool, seq1=a, seq2=b[:-3])["note"]


# ---------------------------------------------------------- expression


@pytest.mark.parametrize("tool", [SSGSEATool, GSVATool])
def test_set_scores_do_not_depend_on_row_order_when_values_tie(tool):
    rows = {f"g{i}": [0.0 if i < 20 else i, i % 3] for i in range(30)}
    genes = [f"g{i}" for i in range(6)]
    scores = [
        ok(tool, expression=dict(order), gene_set=genes)["enrichment_scores"][
            "gene_set"
        ]
        for order in (rows.items(), reversed(list(rows.items())))
    ]
    assert scores[0] == pytest.approx(scores[1])


@pytest.mark.parametrize("tool", [SSGSEATool, GSVATool])
def test_set_scores_refuse_bad_input(tool):
    rows = {f"g{i}": [i, 2 * i % 7] for i in range(12)}
    pair = ["g1", "g2"]
    d = ok(tool, expression=rows, gene_sets={"all": list(rows), "two": pair})
    assert d["skipped_sets"] == ["all"]
    assert "samples" in refused(
        tool, expression=rows, gene_set=pair, samples=["a", "a"]
    )
    assert "missing" in refused(
        tool, expression={**rows, "g3": [NAN, 1]}, gene_set=pair
    )


def test_ssgsea_alpha_zero_is_used():
    rows = {f"g{i}": [i] for i in range(12)}
    out = SSGSEATool({}).run({"expression": rows, "gene_set": ["g1", "g9"], "alpha": 0})
    assert out["metadata"]["alpha"] == 0
    # unweighted walk: sum over positions of (hits so far / 2 - misses so far / 10)
    hits = np.array([g in (1, 9) for g in range(11, -1, -1)])
    walk = np.cumsum(hits) / 2 - np.cumsum(~hits) / 10
    got = out["data"]["enrichment_scores"]["gene_set"]["sample_1"]
    assert got == pytest.approx(walk.sum())


def test_coexpression_threshold_zero_is_used():
    pytest.importorskip("networkx")
    rows = {f"g{i}": np.sin(np.arange(9) * (i + 1)).tolist() for i in range(6)}
    out = CoexpressionModuleTool({}).run(
        {"expression": rows, "correlation_threshold": 0}
    )
    assert out["metadata"]["correlation_threshold"] == 0


def write(path, text):
    path.write_text(text)
    return str(path)


def test_expression_anova_reads_numeric_names_and_groups(tmp_path):
    pytest.importorskip("scipy")
    counts = write(
        tmp_path / "c.csv",
        "gene,1,2,3,4,5,6\n"
        + "".join(
            f"g{i},{i},{i + 1},{2 * i},{2 * i + 1},{9 * i},{i}\n" for i in range(9)
        ),
    )
    meta = write(tmp_path / "m.csv", "id,grp\n1,1\n2,1\n3,2\n4,2\n5,3\n6,\n")
    d = ok(
        ExpressionANOVAPerGeneTool,
        counts_file=counts,
        meta_file=meta,
        group_col="grp",
        exclude_groups=["3"],
    )
    assert d["n_samples"] == 4 and d["groups"] == ["1", "2"]
    assert math.isfinite(d["p_value"])


def test_variant_fraction_reads_percent_and_tabs(tmp_path):
    body = "VAF\tSequence Ontology\n10%\tsynonymous_variant\n0.2\tmissense_variant\n?\tstop_gained\n"
    d = ok(CodingVariantFractionTool, file=write(tmp_path / "v.tsv", body))
    assert d["fraction"] == 0.5 and d["coding_variants_below_vaf"] == 2
    assert "1 variant(s) have no readable VAF" in d["notes"][0]
    body = "VAF,Sequence Ontology\n10,synonymous_variant\n20,missense_variant\n"
    d = ok(CodingVariantFractionTool, file=write(tmp_path / "p.csv", body))
    assert d["fraction"] is None and "percent" in d["notes"][0]


# ------------------------------------------------------------ others


def test_gap_percentage_needs_no_phykit_function(tmp_path):
    write(tmp_path / "a.fa", ">x\nAC-T\n>y\nACGT\n")
    ok(PhyKITTool, operation="gap_percentage", directory=str(tmp_path))


def test_vcf_pipe_survives_many_warnings(monkeypatch):
    from tooluniverse import vcf_stats_tool

    monkeypatch.setattr(vcf_stats_tool, "_BCFTOOLS_TIMEOUT", 20)
    noisy = "import sys; sys.stderr.write('w' * 300000); print('done')"
    echo = "import sys; print(sys.stdin.read().strip())"
    out = vcf_stats_tool._run(
        [[sys.executable, "-c", noisy], [sys.executable, "-c", echo]]
    )
    assert out == "done\n"
    out = vcf_stats_tool._run([[sys.executable, "-c", "raise SystemExit('bad file')"]])
    assert out["status"] == "error" and "bad file" in out["error"]


# --------------------------------------------- three-arm ordinal regression


def _skill_script():
    path = (
        ROOT / "skills/tooluniverse-statistical-modeling/scripts/prepare_ae_cohort.py"
    )
    spec = importlib.util.spec_from_file_location("ae_cohort_skill", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def three_arms(tmp_path):
    """Arms A and C are alike, B is far worse; one subject has no arm."""
    pytest.importorskip("statsmodels")
    dm, ae = ["USUBJID,ARM"], ["USUBJID,AESEV"]
    pattern = {
        "A": [1, 1, 2, 1, 2, 3],
        "B": [3, 3, 2, 3, 3, 1],
        "C": [1, 2, 1, 2, 1, 3],
    }
    for arm, grades in pattern.items():
        for i in range(60):
            dm.append(f"{arm}{i},{arm}")
            ae.append(f"{arm}{i},{grades[i % 6]}")
    dm.append("lost,")
    ae.append("lost,3")
    return {
        "dm_file": write(tmp_path / "dm.csv", "\n".join(dm)),
        "ae_file": write(tmp_path / "ae.csv", "\n".join(ae)),
        "group_col": "ARM",
    }


def test_three_arms_are_not_fitted_as_a_trend(three_arms):
    from tooluniverse.clinical_trial_stats_tool import ClinicalTrialAESeverityTestTool

    d = ok(ClinicalTrialAESeverityTestTool, test="ordinal", **three_arms)
    assert d["p_value"] < 1e-6
    assert d["or"] is None and "each odds ratio" in d["note"]
    assert d["odds_ratios"]["ARM[B]"]["or"] > 5
    assert d["odds_ratios"]["ARM[C]"]["or"] == pytest.approx(1, abs=0.05)
    assert d["reference_levels"] == {"ARM": "A"}
    assert (d["n_subjects_in_model"], d["n_excluded_missing"]) == (180, 1)


def test_the_skill_script_gives_the_same_ordinal_answer(three_arms):
    from tooluniverse.clinical_trial_stats_tool import prepare_cohort, run_ordinal

    df = prepare_cohort(three_arms["dm_file"], three_arms["ae_file"])
    ours, skill = (f(df, "ARM", []) for f in (run_ordinal, _skill_script().run_ordinal))
    assert ours["group_p_value"] == skill["group_p_value"]
    assert ours["odds_ratios"] == skill["odds_ratios"]


def test_two_arms_keep_one_odds_ratio(three_arms):
    from tooluniverse.clinical_trial_stats_tool import ClinicalTrialAESeverityTestTool

    path = Path(three_arms["dm_file"])
    rows = path.read_text().splitlines()
    path.write_text("\n".join(r for r in rows if not r.startswith("C")))
    d = ok(ClinicalTrialAESeverityTestTool, test="ordinal", **three_arms)
    assert d["or"] > 5 and d["odds_ratios"]["ARM"]["or"] == d["or"]
    assert d["note"] is None
