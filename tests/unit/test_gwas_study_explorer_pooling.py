"""The GWAS meta-analysis pools only effects that mean the same thing.

It pooled every odds ratio with a confidence interval, whatever allele it was
given for, and counted a study once per association. The replication check said
"consistent direction" without looking at a direction.

Then it left every continuous-trait effect out of the pooling, including the
ones whose unit the Catalog does name, and it matched effect alleles as the
strings they are: a study that reported the reverse-strand name of the pooled
allele counted as a different allele, an allele that is not the variant's at all
could become the one everything was pooled on, and a haplotype's allele could be
read off another variant.
"""

import importlib.util
import math
import sys
from pathlib import Path

import pytest

from tooluniverse.meta_analysis_tool import MetaAnalysisTool

pytestmark = pytest.mark.unit

SKILL = Path(__file__).resolve().parents[2] / "skills/tooluniverse-gwas-study-explorer"


@pytest.fixture(scope="module")
def skill():
    name = "gwas_study_explorer"
    spec = importlib.util.spec_from_file_location(
        name, SKILL / "python_implementation.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    yield module
    del sys.modules[name]


def row(study, allele="T", p=1e-20, **effect):
    return {
        "accession_id": study,
        "p_value": p,
        "efo_traits": [{"efo_trait": "type 2 diabetes mellitus"}],
        "reported_trait": ["Type 2 diabetes"],
        "snp_effect_allele": [f"rs1-{allele}"],
        "snp_allele": [{"rs_id": "rs1", "effect_allele": allele}],
        "beta": "-",
        **effect,
    }


def ratio(value, interval):
    return {"or_value": value, "range": interval}


def units(value, interval, unit="mmol/L", direction="increase"):
    return {"beta": f"{value} {unit} {direction}".strip(), "range": interval}


class Engine:
    # "C/T (forward) G/A (reverse)" is how the Catalog gives rs401681's own
    # alleles: G and A are C and T named from the other strand.
    def __init__(self, alleles="C/T (forward) G/A (reverse)", **answers):
        self.answers = answers
        self.alleles = alleles

    def run(self, call):
        if call["name"] == "MetaAnalysis_run":
            tool = MetaAnalysisTool({"name": "MetaAnalysis_run", "type": "x"})
            return tool.run(call["arguments"])
        if call["name"] == "gwas_get_snp_by_id":
            if self.alleles is None:
                return {"status": "error", "error": "Request failed: 404"}
            return {"rs_id": call["arguments"]["rs_id"], "alleles": self.alleles}
        key = call["arguments"].get("accession_id", "snp")
        return {"status": "success", "data": self.answers[key]}


def pool(skill, *rows, alleles="C/T (forward) G/A (reverse)"):
    engine = Engine(alleles=alleles, snp=list(rows))
    return skill.meta_analyze_locus(engine, "rs1", "type 2 diabetes")


def test_an_effect_for_the_other_allele_is_left_out(skill):
    """0.73 per C is 1.37 per T; averaged as they stand they cancel out."""
    result = pool(
        skill,
        row("A", **ratio(1.37, "[1.35-1.39]")),
        row("B", **ratio(1.36, "[1.32 - 1.40]")),
        row("C", allele="C", **ratio(0.73, "[0.71-0.75]")),
    )
    assert result.effect_allele == "T"
    assert result.pooled_studies == ["A", "B"]
    assert result.skipped == {"C": "effect given for C, not T"}
    assert 1.35 < math.exp(result.combined_beta) < 1.38
    assert "from 2 of 3 studies" in result.interpretation
    assert "per copy of T" in result.interpretation


@pytest.mark.parametrize(
    "allele, effect, reason",
    [
        ("T", {"beta": "0.28 unit increase", "range": "[0.27-0.29]"}, "change in unit"),
        ("T", {"beta": "0.28 unit decrease", "range": "[0.27-0.29]"}, "change in unit"),
        ("T", {"or_value": 1.4, "range": "[NR]"}, "no confidence interval"),
        ("T", {"or_value": 1.4, "range": "[2.0-3.0]"}, "does not fit"),
        ("?", ratio(1.4, "[1.3-1.5]"), "allele not given"),
        ("T", {}, "no effect size"),
    ],
)
def test_what_cannot_be_pooled_is_named_with_its_reason(skill, allele, effect, reason):
    result = pool(
        skill,
        row("A", **ratio(1.37, "[1.35-1.39]")),
        row("B", **ratio(1.36, "[1.32, 1.40]")),
        row("X", allele=allele, **effect),
    )
    assert result.pooled_studies == ["A", "B"]
    assert reason in result.skipped["X"]
    assert reason in result.interpretation


def test_a_study_counts_once(skill):
    result = pool(
        skill,
        row("A", p=1e-30),
        row("A", p=1e-20, **ratio(1.37, "[1.35-1.39]")),
        row("A", p=1e-10, **ratio(1.20, "[1.10-1.30]")),
        row("B", **ratio(1.36, "[1.32-1.40]")),
    )
    assert result.n_studies == 2
    assert result.pooled_studies == ["A", "B"]
    assert math.exp(result.combined_beta) > 1.35, "the usable, strongest one of A"


def test_nothing_is_called_pooled_when_nothing_was(skill):
    units = {"beta": "0.1 unit increase", "range": "[0.09-0.11]"}
    result = pool(skill, row("A", p=0.0, **units), row("B", **units))
    assert result.method == "descriptive"
    assert result.combined_beta is None and result.heterogeneity_i2 is None
    assert "nothing was pooled" in result.interpretation
    assert "p<1e-300" in result.interpretation


def test_a_named_unit_is_pooled_on_its_own_scale(skill):
    """"0.28 mmol/L decrease" says what the scale is; it was thrown away."""
    result = pool(
        skill,
        row("A", **units(0.28, "[0.27-0.29]", direction="decrease")),
        row("B", **units(0.30, "[0.28-0.32]", direction="decrease")),
    )
    assert result.scale == "mmol/l"
    assert result.pooled_studies == ["A", "B"]
    assert result.skipped == {}
    assert -0.31 < result.combined_beta < -0.27, "the direction word carries the sign"
    assert "change of -0.2" in result.interpretation
    assert "mmol/l per copy of T" in result.interpretation
    assert "random effects" in result.method and "mmol/l" in result.method


def test_a_unit_the_catalog_does_not_name_is_still_left_out(skill):
    """The Catalog writes "unit" when the paper named none: log odds or mg/dl."""
    result = pool(
        skill,
        row("A", **units(0.28, "[0.27-0.29]", unit="unit")),
        row("B", **units(0.30, "[0.28-0.32]", unit="unit")),
        row("C", **units(0.31, "[0.29-0.33]", unit="")),
    )
    assert result.method == "descriptive"
    assert result.pooled_studies == []
    assert set(result.skipped) == {"A", "B", "C"}
    assert all("does not name" in why for why in result.skipped.values())
    # The numbers are still there to look at, with the scale left empty.
    assert [r["beta"] for r in result.forest_plot_data] == [None, None, None]
    assert [r["scale"] for r in result.forest_plot_data] == [None, None, None]


def test_odds_ratios_and_a_trait_unit_are_never_pooled_together(skill):
    result = pool(
        skill,
        row("A", **ratio(1.37, "[1.35-1.39]")),
        row("B", **ratio(1.36, "[1.32-1.40]")),
        row("C", **units(0.28, "[0.27-0.29]")),
    )
    assert result.scale == "odds ratio"
    assert result.pooled_studies == ["A", "B"]
    assert result.skipped == {"C": "effect given in mmol/l, not odds ratio"}
    assert "effect given in mmol/l" in result.interpretation


def test_a_signed_confidence_interval_is_read_as_a_width(skill):
    """"1.34 unit decrease" comes with range "[-1.3--1.38]" -- both are seen."""
    result = pool(
        skill,
        row("A", **units(1.34, "[-1.3--1.38]", unit="%", direction="decrease")),
        row("B", **units(1.30, "[1.26-1.34]", unit="%", direction="decrease")),
    )
    assert result.pooled_studies == ["A", "B"]
    assert -1.35 < result.combined_beta < -1.29
    assert math.isclose(
        result.forest_plot_data[0]["se"], 0.08 / (2 * 1.96), rel_tol=1e-6
    )


def test_the_other_strands_name_of_the_pooled_allele_is_the_pooled_allele(skill):
    """rs401681 is C/T; a study that says G said C from the other strand."""
    result = pool(
        skill,
        row("A", allele="C", **ratio(1.16, "[1.14-1.18]")),
        row("B", allele="C", **ratio(1.15, "[1.12-1.18]")),
        row("G", allele="G", **ratio(1.17, "[1.15-1.19]")),
    )
    assert result.effect_allele == "C"
    assert result.pooled_studies == ["A", "B", "G"]
    assert result.skipped == {}
    note = {r["study"]: r["note"] for r in result.forest_plot_data}
    assert note == {"A": "", "B": "", "G": "reported as G on the reverse strand"}


def test_an_allele_the_variant_does_not_have_cannot_become_the_pooled_one(skill):
    """Two studies naming the same wrong allele used to outvote the right one."""
    result = pool(
        skill,
        row("A", allele="C", **ratio(1.16, "[1.14-1.18]")),
        row("X", allele="AA", **ratio(1.50, "[1.40-1.60]")),
        row("Y", allele="AA", **ratio(1.52, "[1.42-1.62]")),
    )
    assert result.effect_allele == "C"
    assert set(result.skipped) == {"X", "Y"}
    assert all(
        "not an allele of this variant (C/T)" in why for why in result.skipped.values()
    )


def test_a_variant_that_reads_the_same_from_both_strands_says_so(skill):
    result = pool(
        skill,
        row("A", allele="A", **ratio(1.16, "[1.14-1.18]")),
        row("B", allele="A", **ratio(1.15, "[1.12-1.18]")),
        alleles="T/A (forward)",
    )
    assert result.pooled_studies == ["A", "B"]
    assert any("both strands" in c for c in result.caveats)
    assert "pooled as though it agreed" in result.interpretation


def test_a_variant_whose_alleles_could_not_be_read_says_so(skill):
    result = pool(
        skill,
        row("A", **ratio(1.37, "[1.35-1.39]")),
        row("B", **ratio(1.36, "[1.32-1.40]")),
        alleles=None,
    )
    assert result.pooled_studies == ["A", "B"]
    assert any("could not be read" in c for c in result.caveats)


def test_a_haplotype_is_not_one_variants_effect(skill):
    interaction = row("X", **ratio(1.50, "[1.40-1.60]"))
    interaction["snp_interaction"] = True
    interaction["snp_effect_allele"] = ["rs1-?", "rs2-C"]
    result = pool(
        skill,
        row("A", allele="C", **ratio(1.16, "[1.14-1.18]")),
        row("B", allele="C", **ratio(1.15, "[1.12-1.18]")),
        interaction,
    )
    assert result.pooled_studies == ["A", "B"]
    assert "haplotype or an interaction" in result.skipped["X"]


def test_an_interaction_does_not_lend_another_variants_allele(skill):
    assoc = {"snp_effect_allele": ["rs1-?", "rs2-C"]}
    assert skill._effect_allele(assoc) == "C", "no rs_id: the first readable one"
    assert skill._effect_allele(assoc, "rs1") is None
    assert skill._effect_allele(assoc, "rs2") == "C"


@pytest.mark.parametrize(
    "replication, expected",
    [
        (row("R", **ratio(1.2, "[1.1-1.3]")), True),
        (row("R", **ratio(0.8, "[0.7-0.9]")), False),
        (row("R", beta="0.1 unit decrease"), False),
        (row("R", allele="C", **ratio(0.8, "[0.7-0.9]")), None),
        (row("R", allele="?", **ratio(1.2, "[1.1-1.3]")), None),
        (row("R"), None),
    ],
)
def test_a_direction_nobody_gave_is_not_called_consistent(skill, replication, expected):
    engine = Engine(D=[row("D", **ratio(1.37, "[1.35-1.39]"))], R=[replication])
    (result,) = skill.assess_replication(engine, "type 2 diabetes", "D", "R")
    assert result.replicated
    assert result.consistent_direction is expected
