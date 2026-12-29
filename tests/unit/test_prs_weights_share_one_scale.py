"""A polygenic risk score is a sum, so its weights are one quantity.

``parse_effect_size`` ran ``float()`` over the GWAS Catalog's ``beta``, which is
"0.28 mmol/L decrease", so every continuous-trait effect failed to parse and was
dropped without a word -- and a beta that did parse lost the direction word that
carries its sign and was added to log odds ratios. A SNP whose effect allele the
study never named ("rs123-?") still got a weight, and counted as used with a
contribution of nothing.
"""

import importlib.util
import math
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SKILL = Path(__file__).resolve().parents[2] / "skills/tooluniverse-polygenic-risk-score"


@pytest.fixture(scope="module")
def skill():
    name = "polygenic_risk_score"
    spec = importlib.util.spec_from_file_location(
        name, SKILL / "python_implementation.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    yield module
    del sys.modules[name]


def row(rs_id, allele="T", p=1e-20, **effect):
    return {
        "p_value": p,
        "snp_allele": [{"rs_id": rs_id, "effect_allele": allele}],
        "locations": [f"1:{abs(hash(rs_id)) % 10**6}"],
        "mapped_genes": ["GENE"],
        "risk_frequency": "0.3",
        **effect,
    }


def build(skill, monkeypatch, *rows):
    monkeypatch.setattr(
        skill,
        "gwas_get_associations_for_trait",
        lambda **kwargs: {"status": "success", "data": list(rows)},
    )
    return skill.build_polygenic_risk_score("type 2 diabetes")


@pytest.mark.parametrize(
    "beta, odds, effect, scale",
    [
        ("0.28 mmol/L decrease", None, -0.28, "mmol/l"),
        ("0.28 mmol/l increase", None, 0.28, "mmol/l"),
        ("0.059 increase", None, 0.059, "an unnamed unit"),
        ("0.28 unit decrease", None, -0.28, "an unnamed unit"),
        ("-", None, None, None),
        (None, "1.5", math.log(1.5), "log odds ratio"),
    ],
)
def test_the_catalogs_own_spelling_of_a_beta_is_read(skill, beta, odds, effect, scale):
    size, read = skill.parse_effect_size(beta, odds)
    assert read == scale
    if effect is None:
        assert size is None
    else:
        assert math.isclose(size, effect, rel_tol=1e-9)


def test_a_named_unit_becomes_a_weight(skill, monkeypatch):
    prs = build(
        skill,
        monkeypatch,
        row("rs1", **{"beta": "0.28 mmol/L decrease", "or_value": None}),
        row("rs2", **{"beta": "0.31 mmol/L increase", "or_value": None}),
    )
    assert prs.snp_count == 2
    assert prs.metadata["scale"] == "mmol/l"
    assert [w.effect_size for w in prs.snp_weights] == [-0.28, 0.31]
    assert prs.metadata["left_out"] == {}


def test_a_score_holds_one_scale_and_says_what_it_dropped(skill, monkeypatch):
    prs = build(
        skill,
        monkeypatch,
        row("rs1", or_value="1.5"),
        row("rs2", or_value="1.4"),
        row("rs3", **{"beta": "0.28 mmol/L decrease"}),
        row("rs4", **{"beta": "0.28 unit decrease"}),
        row("rs5", allele="?", or_value="1.6"),
    )
    assert [w.rs_id for w in prs.snp_weights] == ["rs1", "rs2"]
    assert {w.scale for w in prs.snp_weights} == {"log odds ratio"}
    left_out = prs.metadata["left_out"]
    assert "mmol/l" in left_out["rs3"] and "log odds ratio" in left_out["rs3"]
    assert "does not name" in left_out["rs4"]
    assert "effect allele" in left_out["rs5"]


def test_a_haplotype_carries_no_weight(skill, monkeypatch):
    haplotype = row("rs9", or_value="1.5")
    haplotype["snp_interaction"] = True
    prs = build(skill, monkeypatch, row("rs1", or_value="1.5"), haplotype)
    assert [w.rs_id for w in prs.snp_weights] == ["rs1"]
    assert "haplotype or an interaction" in prs.metadata["left_out"]["rs9"]


def test_two_scales_are_not_added_into_one_score(skill, monkeypatch):
    prs = build(skill, monkeypatch, row("rs1", or_value="1.5"))
    prs.snp_weights.append(
        skill.SNPWeight(
            rs_id="rs2",
            chromosome="1",
            position=2,
            effect_allele="T",
            other_allele="?",
            effect_size=0.28,
            p_value=1e-20,
            scale="mmol/l",
        )
    )
    with pytest.raises(ValueError, match="more than one scale"):
        skill.calculate_personal_prs(prs, {"rs1": ("T", "T"), "rs2": ("T", "T")})


def test_a_score_in_a_unit_nobody_named_is_refused(skill, monkeypatch):
    prs = build(skill, monkeypatch, row("rs1", or_value="1.5"))
    prs.snp_weights[0].scale = skill.UNNAMED_SCALE
    with pytest.raises(ValueError, match="does not"):
        skill.calculate_personal_prs(prs, {"rs1": ("T", "T")})


def test_a_snp_without_an_effect_allele_is_not_a_snp_that_carries_no_risk(
    skill, monkeypatch, capsys
):
    """It was counted among the SNPs used, contributing nothing: "no risk"."""
    prs = build(skill, monkeypatch, row("rs1", or_value="1.5"))
    prs.snp_weights.append(
        skill.SNPWeight(
            rs_id="rs2",
            chromosome="1",
            position=2,
            effect_allele="?",
            other_allele="?",
            effect_size=math.log(1.6),
            p_value=1e-20,
        )
    )
    scored = skill.calculate_personal_prs(prs, {"rs1": ("T", "T"), "rs2": ("A", "A")})
    assert math.isclose(scored.prs_value, 2 * math.log(1.5), rel_tol=1e-9)
    assert "using 1 SNPs" in capsys.readouterr().out
