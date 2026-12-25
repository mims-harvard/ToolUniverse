"""Clinical calculators: answers that would have misled a clinician.

Each case is an input a caller really sends (SI units, a finding left out, a
borderline value) together with what the published score says about it.
"""

import json
import math
from pathlib import Path

import pytest

from tooluniverse.clinical_calculators_tool import ClinicalCalculatorTool

pytestmark = pytest.mark.unit

CONFIG = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "src/tooluniverse/data/clinical_calculators_tools.json"
    ).read_text()
)


def _calc(name, **args):
    config = next(c for c in CONFIG if c["name"] == f"ClinicalCalc_{name}")
    return ClinicalCalculatorTool(config).run(args)


def _text(name, **args):
    out = _calc(name, **args)
    assert out["status"] == "success", out
    return out["data"]["interpretation"]


# -- values in another unit ------------------------------------------------ #


@pytest.mark.parametrize(
    "name,args,hint",
    [
        # 25 g/L is severe hypoalbuminaemia; it scored as a normal albumin.
        ("Child_Pugh", {"bilirubin": 1, "albumin": 25, "inr": 1.1}, "albumin_unit"),
        ("Corrected_Calcium", {"calcium": 9, "albumin": 28}, "albumin_unit"),
        ("Corrected_Calcium", {"calcium": 2.3, "albumin": 2.8}, "calcium_unit"),
        (
            "ASCVD_risk",
            {
                "age": 55,
                "total_cholesterol": 5.5,
                "hdl_cholesterol": 1.3,
                "systolic_bp": 120,
            },
            "cholesterol_unit",
        ),
        ("FIB4", {"age": 60, "ast": 80, "alt": 40, "platelets": 90000}, "10^9/L"),
        ("APRI", {"ast": 80, "platelets": 90000}, "10^9/L"),
        ("QTc", {"qt_interval_ms": 0.52, "heart_rate": 60}, "milliseconds"),
        ("PERC", {"age": 40, "heart_rate": 80, "oxygen_saturation": 0.98}, "percent"),
    ],
)
def test_a_value_in_another_unit_is_refused_and_says_which_unit(name, args, hint):
    out = _calc(name, **args)
    assert out["status"] == "error", out
    assert hint in out["error"]


@pytest.mark.parametrize(
    "name,si,conventional",
    [
        (
            "Child_Pugh",
            {
                "bilirubin": 51,
                "bilirubin_unit": "umol/L",
                "albumin": 35,
                "albumin_unit": "g/L",
                "inr": 1.1,
            },
            {"bilirubin": 3.0, "albumin": 3.5, "inr": 1.1},
        ),
        (
            "eGFR_CKD_EPI",
            {"creatinine": 106, "creatinine_unit": "\u00b5mol/L", "age": 55},
            {"creatinine": 1.2, "age": 55},
        ),
        (
            "Corrected_Calcium",
            {
                "calcium": 2.4,
                "calcium_unit": "mmol/L",
                "albumin": 28,
                "albumin_unit": "g/L",
            },
            {"calcium": 9.62, "albumin": 2.8},
        ),
    ],
)
def test_a_declared_unit_gives_the_same_score(name, si, conventional):
    converted = _calc(name, **si)["data"]
    assert converted["score"] == _calc(name, **conventional)["data"]["score"]
    assert converted["unit_conversions"]


def test_an_unknown_unit_is_refused():
    out = _calc("eGFR_CKD_EPI", creatinine=1, creatinine_unit="g/L", age=50)
    assert out["status"] == "error" and "umol/L" in out["error"]


def test_fena_above_100_percent_is_a_unit_mix_up():
    # Urine 4 mmol/L against plasma 150 umol/L answered "535.71%, ATN".
    out = _calc(
        "FENa",
        urine_sodium=20,
        plasma_sodium=140,
        urine_creatinine=4,
        plasma_creatinine=150,
    )
    assert out["status"] == "error" and "same unit" in out["error"]


def test_height_in_inches_is_pointed_out():
    args = {"weight_kg": 75, "height_cm": 69}
    dose = _calc("Weight_BSA_Dose", dose_per_m2=100, interval_hours=24, **args)
    crcl = _calc("Cockcroft_Gault", age=60, creatinine=1.0, sex="male", **args)
    for out in (dose, crcl):
        assert any("inch" in c for c in out["data"]["caveats"])


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), True])
def test_a_value_that_is_no_measurement_is_refused(bad):
    out = _calc("Child_Pugh", bilirubin=bad, albumin=4, inr=1)
    assert out["status"] == "error" and "bilirubin" in out["error"]


# -- findings the caller did not mention ----------------------------------- #


def test_perc_does_not_exclude_pe_on_three_of_eight_criteria():
    vitals = {"age": 40, "heart_rate": 80, "oxygen_saturation": 98}
    assert "PERC incomplete" in _text("PERC", **vitals)
    assert "can be excluded" not in _text("PERC", **vitals)
    rest = dict.fromkeys(
        (
            "unilateral_leg_swelling",
            "hemoptysis",
            "recent_surgery_or_trauma",
            "prior_vte",
            "exogenous_estrogen",
        ),
        False,
    )
    assert "can be excluded" in _text("PERC", **vitals, **rest)


def test_unmentioned_findings_are_named():
    data = _calc("CURB_65", age=70, confusion=True)["data"]
    assert data["score"] == 2
    assert data["not_supplied"] == ["elevated_urea", "high_resp_rate", "low_bp"]
    assert data["score_if_all_present"] == 5
    assert "elevated_urea" in data["interpretation"]
    child = _calc("Child_Pugh", bilirubin=1, albumin=4, inr=1)["data"]
    assert child["score_if_all_present"] == 9


def test_an_alternative_diagnosis_does_not_raise_the_wells_ceiling():
    assert _calc("Wells_DVT", active_cancer=True)["data"]["score_if_all_present"] == 9


def test_nothing_is_added_when_everything_was_supplied():
    data = _calc(
        "CURB_65",
        age=70,
        confusion=True,
        elevated_urea=False,
        high_resp_rate=False,
        low_bp=False,
    )["data"]
    assert "not_supplied" not in data and "supplied" not in data["interpretation"]


@pytest.mark.parametrize("name", ["qSOFA", "Wells_DVT", "Wells_PE"])
def test_a_score_of_no_findings_is_not_low_risk(name):
    assert _calc(name)["status"] == "error"


def test_a_word_that_is_no_yes_or_no_is_not_absent():
    out = _calc("CHA2DS2_VASc", age=50, sex="male", chf="HFrEF")
    assert out["status"] == "error" and "HFrEF" in out["error"]


# -- interpretation -------------------------------------------------------- #


@pytest.mark.parametrize(
    "sex,age,extra,expected",
    [
        ("female", 50, {}, "Low risk (1)"),
        ("male", 50, {}, "Low risk (0)"),
        ("female", 68, {}, "Low-moderate risk (2)"),
        ("male", 68, {}, "Low-moderate risk (1)"),
        ("female", 68, {"chf": True}, "Elevated risk (3)"),
        ("male", 68, {"chf": True}, "Elevated risk (2)"),
        ("male", 75, {}, "Elevated risk (2)"),
    ],
)
def test_the_sex_point_alone_is_no_indication(sex, age, extra, expected):
    text = _text("CHA2DS2_VASc", sex=sex, age=age, **extra)
    assert text.startswith(expected)


@pytest.mark.parametrize(
    "race,group",
    [
        ("African-American", "black_female"),
        ("Black or African American", "black_female"),
        ("non-Hispanic Black", "black_female"),
        ("african_american", "black_female"),
        ("AA", "black_female"),
        ("non-Black", "white_female"),
        ("White", "white_female"),
        ("Asian", "white_female"),
    ],
)
def test_ways_to_write_race(race, group):
    data = _calc(
        "ASCVD_risk",
        age=55,
        total_cholesterol=213,
        hdl_cholesterol=50,
        systolic_bp=120,
        sex="female",
        race=race,
    )["data"]
    assert data["components"]["group"] == group
    # Goff 2013, table A: 3.0% (African American) and 2.1% (White) women.
    assert data["score"] == pytest.approx(3.0 if group[0] == "b" else 2.1, abs=0.1)
    assert ("assumptions" in data) == (race in ("Asian", "non-Black"))


@pytest.mark.parametrize(
    "qt,sex,name",
    [
        (300, "male", "short"),
        (400, "male", "normal"),
        (449, "male", "borderline"),
        (450, "male", "prolonged"),
        (459, "female", "borderline"),
        (460, "female", "prolonged"),
        (500, "female", "markedly prolonged"),
    ],
)
def test_qtc_categories_at_60_per_minute(qt, sex, name):
    text = _text("QTc", qt_interval_ms=qt, heart_rate=60, sex=sex)
    assert f"— {name} (QTcB" in text


def test_qtc_says_when_fridericia_disagrees():
    text = _text("QTc", qt_interval_ms=340, heart_rate=120, sex="male")
    assert "by Fridericia normal" in text


def test_fib4_names_the_fatty_liver_cutoffs_where_they_matter():
    # 60 x 35 / (250 x 6) = 1.40: low in viral hepatitis, indeterminate in MASLD
    text = _text("FIB4", age=60, ast=35, alt=36, platelets=250)
    assert text.startswith("FIB-4 1.4:") and "indeterminate" in text


@pytest.mark.parametrize(
    "bilirubin,rate", [(1.0, "6.0%"), (20.0, "19.6%"), (60.0, "52.6%")]
)
def test_meld_bands_carry_their_mortality(bilirubin, rate):
    text = _text("MELD_Na", creatinine=1.6, bilirubin=bilirubin, inr=1.6, sodium=137)
    assert rate in text


def test_meld_3_matches_the_published_formula():
    """MELD 3.0: Kim 2021, Gastroenterology 161:1887; OPTN policy 9."""
    out = _calc(
        "MELD_3",
        creatinine=2.0,
        bilirubin=5.0,
        inr=2.0,
        sodium=130,
        albumin=2.5,
        sex="female",
    )["data"]
    lnb, lni, lnc = math.log(5), math.log(2), math.log(2)
    by_hand = 1.33 + 4.56 * lnb + 0.82 * 7 - 0.24 * 7 * lnb + 9.09 * lni
    by_hand += 11.14 * lnc + 1.85 - 1.83 * lnc + 6
    assert out["components"]["unrounded"] == pytest.approx(by_hand, abs=1e-3)
    assert out["score"] == round(by_hand) == 32


def test_meld_3_bounds():
    healthy = {"creatinine": 0.8, "bilirubin": 0.6, "inr": 1.0, "sodium": 140}
    assert _calc("MELD_3", **healthy, albumin=4.2, sex="male")["data"]["score"] == 6
    dialysis = _calc("MELD_3", **healthy, albumin=4.2, sex="male", dialysis=True)[
        "data"
    ]
    assert dialysis["components"]["creatinine_used"] == 3.0
    worst = _calc(
        "MELD_3", creatinine=9, bilirubin=40, inr=8, sodium=110, albumin=1, sex="female"
    )["data"]
    assert worst["score"] == 40


# -- doses ----------------------------------------------------------------- #


def test_a_neonatal_dose_does_not_round_to_zero():
    data = _calc(
        "Weight_BSA_Dose", weight_kg=0.6, dose_per_kg=0.0005, interval_hours=24
    )["data"]
    assert data["score"] == 0.0003


def test_the_daily_cap_holds_for_a_dose_given_every_48_hours():
    # The 24 h average was compared: 6 mg passed a cap of 4 mg in 24 hours.
    data = _calc(
        "Weight_BSA_Dose",
        weight_kg=1.2,
        dose_per_kg=5,
        interval_hours=48,
        max_daily_dose=4,
    )["data"]
    assert data["score"] == 4.0
    assert data["components"]["max_total_in_any_24h"] == 4.0


def test_the_daily_cap_with_divisors_of_24_is_unchanged():
    data = _calc(
        "Weight_BSA_Dose",
        weight_kg=80,
        dose_per_kg=15,
        interval_hours=6,
        max_daily_dose=3000,
    )["data"]
    assert data["score"] == 750.0


def test_no_negative_creatinine_clearance():
    out = _calc("Cockcroft_Gault", age=150, weight_kg=70, creatinine=1, sex="male")
    assert out["status"] == "error" and "age" in out["error"]


@pytest.mark.parametrize("umol,score", [(33, 5), (34, 6), (51, 6), (52, 7)])
def test_bilirubin_in_umol_scores_as_the_si_table_does(umol, score):
    """Child-Pugh in SI units: below 34, 34 to 51, above 51 umol/L."""
    out = _calc(
        "Child_Pugh", bilirubin=umol, bilirubin_unit="umol/L", albumin=4, inr=1.1
    )
    assert out["data"]["score"] == score


def test_the_missing_findings_start_one_new_sentence():
    assert ".." not in _text("PERC", age=60, heart_rate=80, oxygen_saturation=98)
