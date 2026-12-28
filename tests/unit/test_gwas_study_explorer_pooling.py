"""The GWAS meta-analysis pools only effects that mean the same thing.

It pooled every odds ratio with a confidence interval, whatever allele it was
given for, and counted a study once per association. The replication check said
"consistent direction" without looking at a direction.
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


class Engine:
    def __init__(self, **answers):
        self.answers = answers

    def run(self, call):
        if call["name"] == "MetaAnalysis_run":
            tool = MetaAnalysisTool({"name": "MetaAnalysis_run", "type": "x"})
            return tool.run(call["arguments"])
        key = call["arguments"].get("accession_id", "snp")
        return {"status": "success", "data": self.answers[key]}


def pool(skill, *rows):
    return skill.meta_analyze_locus(Engine(snp=list(rows)), "rs1", "type 2 diabetes")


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
