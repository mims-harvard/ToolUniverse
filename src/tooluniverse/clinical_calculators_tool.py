"""
Validated clinical risk calculators for ToolUniverse.

Pure-compute, deterministic implementations of standard validated clinical
scores (no network, no API key). Each calculator is selected by
``fields.calculator`` and returns the score, a risk interpretation, and the
component breakdown so the result is auditable.

These encode published, widely-used formulas (citations in each handler). They
are decision-support calculators for research/education, not a substitute for
clinical judgement.
"""

import math
import re
from typing import Dict, Any, Callable, Optional

from .base_tool import BaseTool
from .tool_registry import register_tool


_PRESENT = {"true", "yes", "y", "1", "present", "positive"}
_ABSENT = {"false", "no", "n", "0", "absent", "negative", "none", ""}


def _truthy(v: Any) -> bool:
    """Interpret a boolean-ish argument (True/'yes'/1) as a clinical 'present'.

    A word that is neither yes nor no is refused: scoring "HFrEF" or "severe"
    as absent would lower the risk of a patient who has the finding.
    """
    if v is None:
        return False
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return v != 0
    word = str(v).strip().lower()
    if word in _PRESENT:
        return True
    if word in _ABSENT:
        return False
    raise ValueError(f"{v!r} is not a yes/no value; pass true or false")


def _given(a: Dict[str, Any], key: str) -> bool:
    return a.get(key) is not None and str(a[key]).strip() != ""


# Fix-R49: Fix-R48 (below) closed the bottom of the range and left the top
# open, so the same class survived at the other end -- MELD-Na with sodium
# 134000 mmol/L answered "moderate 90-day mortality risk", and Child-Pugh with
# albumin 1000 g/dL answered "Class A (score 5): well-compensated disease".
# Both are roughly two hundred times a living value, both were reported with
# status success and no qualification.
#
# The bound belongs to the quantity rather than to the call site: `bilirubin`
# means the same thing in Child-Pugh and in MELD-Na, and four of the nine
# entries here are read by more than one calculator, so a per-call argument
# would have to be repeated identically and would drift. Looking the bound up
# by parameter name also means a calculator added later inherits it by naming
# its input, which is how Fix-R48's own reasoning about the shared helper runs.
#
# Each maximum is set an order of magnitude beyond the most extreme value
# reported in a living patient, so it refuses arithmetic nonsense without
# refusing a real crisis: the highest recorded total bilirubin is around
# 80 mg/dL against a 1000 mg/dL bound here, and the oldest verified human age
# is 122 years against 200. The cost of the choice is the mirror of Fix-R48's:
# a value beyond the bound now hard-errors instead of being scored, so a
# genuine unit mix-up (albumin in g/L rather than g/dL, say) is refused rather
# than silently mis-scored -- which is the intent -- but so is any future
# quantity whose real range exceeds these numbers, and that would show up as a
# refusal rather than as a wrong answer.
#
# `minimum` is None wherever Fix-R48's "must be greater than zero" is already
# the tightest honest floor. Sodium is the exception: it is a concentration
# with a narrow window either side of which the patient is not alive, so zero
# is not a floor at all, and sodium 5 mmol/L was being clamped into the MELD-Na
# formula and reported as a confident risk band.
#
# Its floor is the one bound not an order of magnitude clear of reality --
# survivable hyponatremia is reported into the high 70s mmol/L, so an 80 floor
# sat on top of real values and would have refused a patient who exists. 50 is
# below any case report while still refusing the arithmetic nonsense this is
# for. Sodium is also the one quantity whose clamp MELD-Na now discloses, so
# unlike albumin it had a second line of defence; the floor is kept because
# disclosure of a clamp is not the same as refusing an impossible input, and a
# sodium of 5 clamped to 125 is a fabricated score either way.
#
# `creatinine` is deliberately absent. Refusal is the right protection only
# where the calculator has no way to disclose, and both calculators that take
# a creatinine already disclose an implausible one: Fix-R46 gave CKD-EPI a
# caveat naming units (creatinine 1000 mg/dL is what a value handed over in
# umol/L looks like, and the caveat says so, which is more use to the caller
# than a refusal), and MELD-Na bounds creatinine to [1, 4] per UNOS and reports
# the bounded value in `creatinine_used`. Adding a maximum here would have
# silently reversed a shipped, tested decision from another round -- its test
# is what caught this -- for no gain.
_PHYSIOLOGIC_BOUNDS: Dict[str, "tuple[Optional[float], float]"] = {
    "age": (None, 200),  # years
    # 10 g/dL separates the two units completely: no patient has more, and no
    # albumin reported in g/L is below it. At the earlier bound of 30 a
    # cirrhotic's 25 g/L scored as a normal albumin (Child-Pugh class A).
    "albumin": (None, 10.0),  # g/dL
    "alt": (None, 100000.0),  # U/L
    "ast": (None, 100000.0),  # U/L
    "bicarbonate": (None, 100.0),  # mmol/L
    "bilirubin": (None, 1000.0),  # mg/dL
    "calcium": (3.5, 40.0),  # mg/dL; 1.5-3.5 is a value in mmol/L
    "chloride": (40.0, 200.0),  # mmol/L
    "diastolic_bp": (None, 300.0),  # mmHg
    "hdl_cholesterol": (4.0, 500.0),  # mg/dL; 0.5-3 is a value in mmol/L
    "heart_rate": (10.0, 400.0),  # beats/min
    "height_cm": (20.0, 280.0),  # cm
    "inr": (None, 100.0),
    "oxygen_saturation": (10.0, 100.0),  # percent; 0.97 is a fraction
    "plasma_sodium": (50.0, 250.0),  # mmol/L
    "platelets": (None, 5000.0),  # 10^9/L; 150000 is a count per uL
    "qt_interval_ms": (100.0, 1500.0),  # ms; 0.4 is a value in seconds
    "sodium": (50.0, 250.0),  # mmol/L
    "systolic_bp": (30.0, 400.0),  # mmHg; 16 is a value in kPa
    "total_cholesterol": (20.0, 3000.0),  # mg/dL; 3-15 is a value in mmol/L
    "weight_kg": (
        0.2,
        600.0,
    ),  # kg (covers extreme preterm neonates through severe obesity)
}


# Shared by all three out-of-range branches of `_req_number`.
_IMPOSSIBLE = (
    "This is not a physiologically possible value, so no score is "
    "reported for it -- check the value and its units."
)

# What the value most often is when it falls outside the bounds.
_UNIT_HINTS: Dict[str, str] = {
    "albumin": "The unit is g/dL; for a value in g/L also pass albumin_unit='g/L'.",
    "ast": "The unit is U/L.",
    "bilirubin": (
        "The unit is mg/dL; for a value in umol/L also pass bilirubin_unit='umol/L'."
    ),
    "calcium": (
        "The unit is mg/dL; for a value in mmol/L also pass calcium_unit='mmol/L'."
    ),
    "hdl_cholesterol": (
        "The unit is mg/dL; for values in mmol/L also pass cholesterol_unit='mmol/L'."
    ),
    "height_cm": "The unit is centimetres (1 inch = 2.54 cm, 1 m = 100 cm).",
    "oxygen_saturation": "The unit is percent: pass 97, not 0.97.",
    "platelets": "The unit is 10^9/L: 150000 per microlitre is 150.",
    "qt_interval_ms": "The unit is milliseconds: 0.4 s is 400.",
    "systolic_bp": "The unit is mmHg.",
    "total_cholesterol": (
        "The unit is mg/dL; for values in mmol/L also pass cholesterol_unit='mmol/L'."
    ),
}

# Laboratory values that are reported in another unit in much of the world.
# unit parameter -> (value parameters, own unit, {other unit: factor}, decimals).
# The published bilirubin cut-offs use 17 umol/L for 1 mg/dL (34 and 51 are
# 2 and 3 mg/dL). With 17.1, or one decimal, 52 would not count as above 3.
_UNITS: Dict[str, tuple] = {
    "albumin_unit": (("albumin",), "g/dL", {"g/L": 0.1}, 2),
    "bilirubin_unit": (("bilirubin",), "mg/dL", {"umol/L": 1 / 17}, 2),
    "calcium_unit": (("calcium",), "mg/dL", {"mmol/L": 4.008}, 2),
    "cholesterol_unit": (
        ("total_cholesterol", "hdl_cholesterol"),
        "mg/dL",
        {"mmol/L": 38.67},
        1,
    ),
    "creatinine_unit": (("creatinine",), "mg/dL", {"umol/L": 1 / 88.42}, 2),
}


def _convert_units(args: Dict[str, Any]) -> "tuple[Dict[str, Any], list]":
    """Bring values given with a ``*_unit`` argument into the formula's unit."""
    args = dict(args)
    notes = []
    for unit_key, (keys, own, others, decimals) in _UNITS.items():
        if not _given(args, unit_key):
            continue
        wanted = str(args[unit_key]).strip().lower().replace("\u00b5", "u")
        wanted = wanted.replace("\u03bc", "u")
        if wanted == own.lower():
            continue
        factor = {u.lower(): f for u, f in others.items()}.get(wanted)
        if factor is None:
            raise ValueError(
                f"'{unit_key}' must be one of {[own, *others]}, got {args[unit_key]!r}"
            )
        for key in keys:
            if not _given(args, key):
                continue
            try:
                value = float(args[key])
            except (TypeError, ValueError):
                continue  # refused by name in _req_number
            args[key] = round(value * factor, decimals)
            notes.append(f"{key} {value:g} {args[unit_key]} = {args[key]:g} {own}")
    return args, notes


def _req_number(
    args: Dict[str, Any], key: str, *, must_exceed: Optional[float] = None
) -> float:
    """A required numeric argument, optionally constrained to exceed a bound.

    Fix-R48: `must_exceed` exists because a physiologically impossible value
    was never rejected here, and each calculator then failed in its own way --
    all of them badly, and none of them naming the parameter at fault:

      * ClinicalCalc_ASCVD_risk with total_cholesterol=0 took math.log(0) and
        answered the raw text "math domain error";
      * ClinicalCalc_Child_Pugh with albumin=-1 scored the albumin component 3
        (its worst band, since -1 < 2.8) and returned status success with
        "Class B (score 7): significant functional compromise" -- an impossible
        input presented as a confident severity class;
      * ClinicalCalc_MELD_Na floors creatinine, bilirubin and INR at 1.0 per
        the UNOS specification, so a negative value is absorbed into the floor
        and contributes as though it were normal;
      * ClinicalCalc_CHA2DS2_VASc with a negative age scores both age buckets 0
        and reports a confident low-risk total.

    This is the same class Fix-R46 closed for CKD-EPI, whose non-positive
    creatinine produced a complex number and answered with "type complex
    doesn't define __round__ method". That fix guarded one equation from
    inside itself; the constraint belongs on the shared input helper instead,
    so a calculator added later gets it by declaring the bound rather than by
    remembering to re-derive it.

    Bound is exclusive: these are quantities for which zero is as impossible as
    a negative, so `must_exceed=0` is the common case rather than a minimum.

    Fix-R49: the plausible range for `key` is additionally enforced from
    `_PHYSIOLOGIC_BOUNDS`, so no call site has to remember to ask for it.
    """
    val = args.get(key)
    if val is None or val == "":
        raise ValueError(f"'{key}' is required")
    if isinstance(val, bool):
        raise ValueError(f"'{key}' must be a number, got {val!r}")
    try:
        value = float(val)
    except (TypeError, ValueError):
        raise ValueError(f"'{key}' must be a number, got {val!r}")
    if not math.isfinite(value):
        raise ValueError(f"'{key}' must be a finite number, got {val!r}")

    # The bound is formatted with %g because it is a round number written here;
    # the offending value is not, and %g rounds it to 6 significant digits. A
    # sodium of 79.999999999 formatted that way produced "'sodium' must be at
    # least 80, got 80." -- a refusal that reads as a contradiction, and the
    # opposite of the actionable message these bounds exist to give.
    advice = " ".join(filter(None, (_IMPOSSIBLE, _UNIT_HINTS.get(key))))
    if must_exceed is not None and value <= must_exceed:
        raise ValueError(
            f"'{key}' must be greater than {must_exceed:g}, got {value}. " + advice
        )

    minimum, maximum = _PHYSIOLOGIC_BOUNDS.get(key, (None, None))
    if minimum is not None and value < minimum:
        raise ValueError(
            f"'{key}' must be at least {minimum:g}, got {value}. " + advice
        )
    if maximum is not None and value > maximum:
        raise ValueError(f"'{key}' must be at most {maximum:g}, got {value}. " + advice)
    return value


# Accepted string values for the `sex` parameter (case-insensitive).
_SEX_STRING_MAP = {"female": True, "f": True, "male": False, "m": False}


def _resolve_sex(a: Dict[str, Any]) -> "tuple[bool, Any]":
    """Resolve biological sex from the `female` boolean and/or `sex` string args.

    Both are accepted for backward compatibility: `female` is the original
    parameter, `sex` is the natural-language clinical term this tool's own
    output already speaks in terms of ("components": {"sex": ...}). Accepting
    it as input too makes the interface symmetric.

    Returns (is_female, assumption_note). `assumption_note` is None unless
    neither `female` nor `sex` was supplied, in which case the *existing*
    default (male) is still used, but a note is returned so the caller can
    disclose that the default was silently assumed.

    Raises ValueError if:
      - `sex` is supplied but is not a recognised value (female/f/male/m,
        case-insensitive), or
      - both `female` and `sex` are supplied and they disagree.
    """
    has_female = "female" in a and a.get("female") is not None
    has_sex = "sex" in a and a.get("sex") is not None

    sex_is_female = None
    if has_sex:
        raw = str(a["sex"]).strip().lower()
        if raw not in _SEX_STRING_MAP:
            raise ValueError(
                "'sex' must be one of "
                f"{sorted(_SEX_STRING_MAP)} (case-insensitive), got {a['sex']!r}"
            )
        sex_is_female = _SEX_STRING_MAP[raw]

    female_is_female = _truthy(a["female"]) if has_female else None

    if has_sex and has_female:
        if sex_is_female != female_is_female:
            raise ValueError(
                "conflicting sex inputs: "
                f"'female'={a['female']!r} implies "
                f"{'female' if female_is_female else 'male'}, but "
                f"'sex'={a['sex']!r} implies "
                f"{'female' if sex_is_female else 'male'}. "
                "Provide consistent values (or only one of the two)."
            )
        return female_is_female, None

    if has_sex:
        return sex_is_female, None
    if has_female:
        return female_is_female, None

    return False, (
        "Neither 'female' nor 'sex' was supplied; male coefficients/points "
        "were assumed by default. This choice materially changes the "
        "result — supply 'sex' (or 'female') explicitly for an accurate "
        "calculation."
    )


def _ok(score, interpretation, components, **extra) -> Dict[str, Any]:
    data = {"score": score, "interpretation": interpretation, "components": components}
    data.update(extra)
    return {
        "status": "success",
        "data": data,
        "metadata": {"calculator_type": "clinical_risk_score"},
    }


# --------------------------------------------------------------------------- #
# Point-based scores
# --------------------------------------------------------------------------- #
def _cha2ds2_vasc(a: Dict[str, Any]) -> Dict[str, Any]:
    """CHA2DS2-VASc stroke risk in atrial fibrillation (Lip 2010)."""
    age = _req_number(a, "age", must_exceed=0)
    female, sex_note = _resolve_sex(a)
    comp = {
        "CHF": int(_truthy(a.get("chf"))),
        "Hypertension": int(_truthy(a.get("hypertension"))),
        # Age contributes either the >=75 (2) or 65-74 (1) bucket, never both.
        "Age>=75": 2 if age >= 75 else 0,
        "Diabetes": int(_truthy(a.get("diabetes"))),
        "Stroke/TIA/thromboembolism": 2 if _truthy(a.get("stroke_history")) else 0,
        "Vascular_disease": int(_truthy(a.get("vascular_disease"))),
        "Age_65-74": 1 if 65 <= age < 75 else 0,
        "Female": int(female),
    }
    score = sum(comp.values())
    # Female sex adds a point but is not an indication by itself: the 2019 and
    # 2023 ACC/AHA guidelines treat at 1 (men) / 2 (women) and recommend at
    # 2 / 3, so the decision is read off the score without the sex point.
    other = score - int(female)
    if other == 0:
        interp = f"Low risk ({score}) — no anticoagulation generally needed"
        if female:
            interp += "; the point is for female sex, which alone is no indication"
    elif other == 1:
        interp = (
            f"Low-moderate risk ({score}) — consider anticoagulation "
            "(one risk factor besides sex: a score of 1 in men, 2 in women)"
        )
    else:
        interp = (
            f"Elevated risk ({score}) — oral anticoagulation recommended "
            "(2 or more in men, 3 or more in women)"
        )
    extra = {"max_score": 9}
    if sex_note:
        extra["assumptions"] = [sex_note]
    return _ok(score, interp, comp, **extra)


def _has_bled(a: Dict[str, Any]) -> Dict[str, Any]:
    """HAS-BLED major bleeding risk on anticoagulation (Pisters 2010)."""
    comp = {
        "Hypertension_uncontrolled": int(_truthy(a.get("hypertension"))),
        "Abnormal_renal": int(_truthy(a.get("renal_disease"))),
        "Abnormal_liver": int(_truthy(a.get("liver_disease"))),
        "Stroke": int(_truthy(a.get("stroke_history"))),
        "Bleeding_history": int(_truthy(a.get("bleeding_history"))),
        "Labile_INR": int(_truthy(a.get("labile_inr"))),
        "Elderly_>65": 1 if _req_number(a, "age", must_exceed=0) > 65 else 0,
        "Drugs_antiplatelet_NSAID": int(_truthy(a.get("drugs"))),
        "Alcohol": int(_truthy(a.get("alcohol"))),
    }
    score = sum(comp.values())
    interp = (
        f"High bleeding risk ({score}) — caution, review reversible factors"
        if score >= 3
        else f"Lower bleeding risk ({score})"
    )
    return _ok(score, interp, comp, max_score=9)


def _curb_65(a: Dict[str, Any]) -> Dict[str, Any]:
    """CURB-65 community-acquired pneumonia severity (Lim 2003)."""
    comp = {
        "Confusion": int(_truthy(a.get("confusion"))),
        "Urea>7mmol/L": int(_truthy(a.get("elevated_urea"))),
        "RR>=30": int(_truthy(a.get("high_resp_rate"))),
        "Low_BP(SBP<90 or DBP<=60)": int(_truthy(a.get("low_bp"))),
        "Age>=65": 1 if _req_number(a, "age", must_exceed=0) >= 65 else 0,
    }
    score = sum(comp.values())
    if score <= 1:
        interp = f"Low severity ({score}) — consider outpatient treatment"
    elif score == 2:
        interp = "Moderate severity (2) — consider short inpatient/supervised treatment"
    else:
        interp = f"High severity ({score}) — hospitalize; assess for ICU if 4-5"
    return _ok(score, interp, comp, max_score=5)


def _qsofa(a: Dict[str, Any]) -> Dict[str, Any]:
    """qSOFA bedside sepsis risk (Singer 2016)."""
    comp = {
        "RR>=22": int(_truthy(a.get("high_resp_rate"))),
        "Altered_mentation": int(_truthy(a.get("altered_mentation"))),
        "SBP<=100": int(_truthy(a.get("low_sbp"))),
    }
    score = sum(comp.values())
    interp = (
        f"High risk ({score}>=2) — greater risk of poor outcome; assess for sepsis"
        if score >= 2
        else f"Lower risk ({score})"
    )
    return _ok(score, interp, comp, max_score=3)


def _child_pugh(a: Dict[str, Any]) -> Dict[str, Any]:
    """Child-Pugh cirrhosis severity (Pugh 1973)."""
    bili = _req_number(a, "bilirubin", must_exceed=0)  # mg/dL
    alb = _req_number(a, "albumin", must_exceed=0)  # g/dL
    inr = _req_number(a, "inr", must_exceed=0)
    ascites = str(a.get("ascites", "none")).strip().lower()
    enceph = str(a.get("encephalopathy", "none")).strip().lower()

    def _grade3(x, lo, hi):
        if x < lo:
            return 1
        if x <= hi:
            return 2
        return 3

    def _albumin_pts(alb):
        if alb > 3.5:
            return 1
        if alb >= 2.8:
            return 2
        return 3

    bili_pts = _grade3(bili, 2.0, 3.0)
    alb_pts = _albumin_pts(alb)
    inr_pts = _grade3(inr, 1.7, 2.3)
    ascites_map = {
        "none": 1,
        "absent": 1,
        "mild": 2,
        "slight": 2,
        "moderate": 3,
        "severe": 3,
    }
    enceph_map = {
        "none": 1,
        "absent": 1,
        "grade1-2": 2,
        "grade1": 2,
        "grade2": 2,
        "grade3-4": 3,
        "grade3": 3,
        "grade4": 3,
    }
    if ascites not in ascites_map:
        raise ValueError(
            f"'ascites' must be one of {sorted(ascites_map)}, got {ascites!r}"
        )
    if enceph not in enceph_map:
        raise ValueError(
            f"'encephalopathy' must be one of {sorted(enceph_map)}, got {enceph!r}"
        )
    ascites_pts = ascites_map[ascites]
    enceph_pts = enceph_map[enceph]

    comp = {
        "Bilirubin": bili_pts,
        "Albumin": alb_pts,
        "INR": inr_pts,
        "Ascites": ascites_pts,
        "Encephalopathy": enceph_pts,
    }
    score = sum(comp.values())
    if score <= 6:
        cls, cls_desc = "A", "well-compensated disease"
    elif score <= 9:
        cls, cls_desc = "B", "significant functional compromise"
    else:
        cls, cls_desc = "C", "decompensated disease"
    interp = f"Class {cls} (score {score}): {cls_desc}"
    return _ok(score, interp, comp, child_pugh_class=cls, max_score=15)


def _wells_dvt(a: Dict[str, Any]) -> Dict[str, Any]:
    """Wells score for DVT pretest probability (Wells 2003)."""
    comp = {
        "Active_cancer": int(_truthy(a.get("active_cancer"))),
        "Paralysis/immobilization": int(_truthy(a.get("immobilization"))),
        "Recently_bedridden/surgery": int(_truthy(a.get("recent_surgery"))),
        "Localized_tenderness": int(_truthy(a.get("localized_tenderness"))),
        "Entire_leg_swollen": int(_truthy(a.get("leg_swollen"))),
        "Calf_swelling>3cm": int(_truthy(a.get("calf_swelling"))),
        "Pitting_edema": int(_truthy(a.get("pitting_edema"))),
        "Collateral_superficial_veins": int(_truthy(a.get("collateral_veins"))),
        "Previous_DVT": int(_truthy(a.get("previous_dvt"))),
        "Alternative_dx_as_likely": -2
        if _truthy(a.get("alternative_diagnosis"))
        else 0,
    }
    score = sum(comp.values())
    interp = (
        f"DVT likely (score {score}>=2)"
        if score >= 2
        else f"DVT unlikely (score {score})"
    )
    return _ok(score, interp, comp)


def _wells_pe(a: Dict[str, Any]) -> Dict[str, Any]:
    """Wells score for PE pretest probability (Wells 2000)."""
    comp = {
        "Clinical_signs_DVT": 3.0 if _truthy(a.get("clinical_dvt")) else 0,
        "PE_most_likely_dx": 3.0 if _truthy(a.get("pe_most_likely")) else 0,
        "HR>100": 1.5 if _truthy(a.get("tachycardia")) else 0,
        "Immobilization/surgery": 1.5 if _truthy(a.get("immobilization")) else 0,
        "Previous_DVT/PE": 1.5 if _truthy(a.get("previous_vte")) else 0,
        "Hemoptysis": 1.0 if _truthy(a.get("hemoptysis")) else 0,
        "Malignancy": 1.0 if _truthy(a.get("malignancy")) else 0,
    }
    score = sum(comp.values())
    if score < 2:
        three_tier = "low"
    elif score <= 6:
        three_tier = "moderate"
    else:
        three_tier = "high"
    two_tier = "PE unlikely" if score <= 4 else "PE likely"
    interp = (
        f"{three_tier.capitalize()} probability (score {score}); two-tier: {two_tier}"
    )
    return _ok(score, interp, comp, three_tier=three_tier, two_tier=two_tier)


# --------------------------------------------------------------------------- #
# Continuous-formula scores
# --------------------------------------------------------------------------- #
def _meld_band(score: int) -> str:
    """Observed 3-month mortality by MELD band (Wiesner 2003, original MELD)."""
    if score <= 9:
        name, rate = "low", "1.9%"
    elif score <= 19:
        name, rate = "moderate", "6.0%"
    elif score <= 29:
        name, rate = "high", "19.6%"
    elif score <= 39:
        name, rate = "very high", "52.6%"
    else:
        name, rate = "extremely high", "71.3%"
    return (
        f"{name} 90-day mortality risk (~{rate} observed in this band of the "
        "original MELD score)"
    )


def _creatinine_unit_caveat(creat: float) -> list:
    if creat <= 20:
        return []
    return [
        f"Creatinine {creat:g} mg/dL is far above the range seen even in "
        "dialysis-dependent kidney failure, and the score uses the maximum for it. "
        "If the value is in umol/L, pass creatinine_unit='umol/L'."
    ]


def _meld_na(a: Dict[str, Any]) -> Dict[str, Any]:
    """MELD-Na for liver disease severity (UNOS/OPTN 2016)."""
    # The UNOS floors below (max(x, 1.0)) would otherwise absorb a negative
    # value and let it contribute as though it were normal.
    creat = _req_number(a, "creatinine", must_exceed=0)  # mg/dL
    bili = _req_number(a, "bilirubin", must_exceed=0)  # mg/dL
    inr = _req_number(a, "inr", must_exceed=0)
    na = _req_number(a, "sodium", must_exceed=0)  # mmol/L
    dialysis = _truthy(a.get("dialysis"))

    # Lower bounds of 1.0; creatinine capped at 4.0 (and set to 4.0 if dialysis).
    c = min(max(creat, 1.0), 4.0)
    if dialysis:
        c = 4.0
    b = max(bili, 1.0)
    i = max(inr, 1.0)

    meld = 0.957 * math.log(c) + 0.378 * math.log(b) + 1.120 * math.log(i) + 0.643
    meld = round(meld * 10)
    # Fix-R49: the sodium term applies only above 11, and the value it applies
    # is bounded to [125, 137]. `sodium_used` reported the raw argument in both
    # cases, so a patient with sodium 118 was told the score used 118 when the
    # formula used 125 -- and a patient below the 11 threshold was told a
    # sodium was used when none was. Its three siblings already report the
    # bounded value they used, and the component breakdown exists to make the
    # score auditable, which this one entry defeated.
    na_used = None
    if meld > 11:
        na_used = min(max(na, 125.0), 137.0)
        meld = meld + 1.32 * (137 - na_used) - (0.033 * meld * (137 - na_used))
    score = int(min(round(meld), 40))
    band = _meld_band(score)
    # Every clamped input is disclosed the same way, not just sodium. Reporting
    # only the post-clamp value is what let creatinine 900 mg/dL return
    # creatinine_used 4.0 with status success and nothing anywhere saying 900
    # had been clamped -- the same defect this round called unacceptable for
    # sodium. Two disclosure conventions in one breakdown is worse than either.
    comp = {
        "creatinine_used": c,
        "creatinine_reported": creat,
        "bilirubin_used": b,
        "bilirubin_reported": bili,
        "inr_used": i,
        "inr_reported": inr,
        "sodium_used": na_used,
        "sodium_reported": na,
        "dialysis": dialysis,
    }

    clamped = [
        f"{name} {reported:g} entered the formula as {used:g}"
        for name, reported, used in (
            ("creatinine", creat, c),
            ("bilirubin", bili, b),
            ("inr", inr, i),
            # Only when the sodium term ran at all; the None case has its own
            # note below, since "not applied" is not the same as "bounded".
            ("sodium", na, na if na_used is None else na_used),
        )
        if reported != used
    ]
    if clamped:
        comp["bounded_inputs_note"] = (
            "MELD-Na bounds its inputs per the UNOS specification before use "
            "(creatinine to [1, 4] or 4 on dialysis, bilirubin and INR to a "
            "floor of 1, sodium to [125, 137]), so these differ from what you "
            "supplied: " + "; ".join(clamped) + "."
        )
    caveats = _creatinine_unit_caveat(creat) + [
        "MELD-Na was the US liver allocation score until July 2023; allocation "
        "now uses MELD 3.0 (ClinicalCalc_MELD_3), which adds sex and albumin."
    ]
    if na_used is None:
        comp["sodium_note"] = (
            "MELD-Na applies its sodium term only when the MELD component "
            "exceeds 11, which it does not here, so sodium did not affect this "
            "score."
        )
    return _ok(
        score,
        f"MELD-Na {score}: {band}",
        comp,
        max_score=40,
        caveats=caveats,
    )


def _meld_3(a: Dict[str, Any]) -> Dict[str, Any]:
    """MELD 3.0 (Kim 2021), the US liver allocation score since July 2023."""
    creat = _req_number(a, "creatinine", must_exceed=0)  # mg/dL
    bili = _req_number(a, "bilirubin", must_exceed=0)  # mg/dL
    inr = _req_number(a, "inr", must_exceed=0)
    na = _req_number(a, "sodium", must_exceed=0)  # mmol/L
    alb = _req_number(a, "albumin", must_exceed=0)  # g/dL
    dialysis = _truthy(a.get("dialysis"))
    female, sex_note = _resolve_sex(a)

    c = 3.0 if dialysis else min(max(creat, 1.0), 3.0)
    b = max(bili, 1.0)
    i = max(inr, 1.0)
    na_used = min(max(na, 125.0), 137.0)
    alb_used = min(max(alb, 1.5), 3.5)
    raw = (
        (1.33 if female else 0.0)
        + 4.56 * math.log(b)
        + 0.82 * (137 - na_used)
        - 0.24 * (137 - na_used) * math.log(b)
        + 9.09 * math.log(i)
        + 11.14 * math.log(c)
        + 1.85 * (3.5 - alb_used)
        - 1.83 * (3.5 - alb_used) * math.log(c)
        + 6
    )
    score = int(min(max(math.floor(raw + 0.5), 6), 40))
    comp = {
        "creatinine_used": c,
        "creatinine_reported": creat,
        "bilirubin_used": b,
        "bilirubin_reported": bili,
        "inr_used": i,
        "inr_reported": inr,
        "sodium_used": na_used,
        "sodium_reported": na,
        "albumin_used": alb_used,
        "albumin_reported": alb,
        "sex": "female" if female else "male",
        "dialysis": dialysis,
        "unrounded": round(raw, 3),
    }
    extra: Dict[str, Any] = {"max_score": 40}
    caveats = _creatinine_unit_caveat(creat)
    if caveats:
        extra["caveats"] = caveats
    if sex_note:
        extra["assumptions"] = [sex_note]
    return _ok(
        score,
        f"MELD 3.0 {score}: {_meld_band(score)}",
        comp,
        **extra,
    )


def _ckd_epi(a: Dict[str, Any]) -> Dict[str, Any]:
    """eGFR by CKD-EPI 2021 creatinine equation, race-free (Inker 2021)."""
    # Fix-R48: these two bounds were hand-written here by Fix-R46 (the equation
    # raises scr/kappa to a fractional power, so a non-positive creatinine gave
    # a complex number and the tool answered "type complex doesn't define
    # __round__ method"; a negative age returned a confident "CKD stage G1
    # (normal)"). They now come from the shared helper that enforces the same
    # constraint for every other calculator, so the wording cannot drift
    # between equations.
    scr = _req_number(a, "creatinine", must_exceed=0)  # mg/dL
    age = _req_number(a, "age", must_exceed=0)
    female, sex_note = _resolve_sex(a)
    kappa = 0.7 if female else 0.9
    alpha = -0.241 if female else -0.302
    egfr = (
        142
        * (min(scr / kappa, 1.0) ** alpha)
        * (max(scr / kappa, 1.0) ** -1.200)
        * (0.9938**age)
        * (1.012 if female else 1.0)
    )
    egfr = round(egfr, 1)
    # A GFR above ~150 is not a human physiological value; it means the inputs
    # are wrong, not that the kidneys are normal. Reporting "CKD stage G1
    # (normal)" for an eGFR of 240 -- which creatinine 0.01 mg/dL produces --
    # is affirmatively wrong rather than merely unqualified, so the band is
    # named for what it is instead of being folded into G1.
    if egfr > 150:
        stage = (
            "not stageable (above the physiological range; "
            "check the creatinine value and units)"
        )
    elif egfr >= 90:
        stage = "G1 (normal, >=90)"
    elif egfr >= 60:
        stage = "G2 (mild, 60-89)"
    elif egfr >= 45:
        stage = "G3a (mild-moderate, 45-59)"
    elif egfr >= 30:
        stage = "G3b (moderate-severe, 30-44)"
    elif egfr >= 15:
        stage = "G4 (severe, 15-29)"
    else:
        stage = "G5 (kidney failure, <15)"
    comp = {"creatinine_mg_dL": scr, "age": age, "sex": "female" if female else "male"}
    extra = {"unit": "mL/min/1.73m^2"}
    if sex_note:
        extra["assumptions"] = [sex_note]
    # Conditions under which the number is computable but should not be read as
    # a measurement of this patient's kidney function. Each is silent today, and
    # each pushes eGFR in the direction that causes renally-cleared drugs to be
    # overdosed.
    caveats = []
    if age < 18:
        caveats.append(
            f"Age {age:g} is outside CKD-EPI's adult derivation population; the "
            "equation is not valid in paediatrics -- use a paediatric estimate "
            "(e.g. the CKiD/Schwartz bedside equation) instead."
        )
    elif age > 100:
        caveats.append(
            f"Age {age:g} is beyond the ages CKD-EPI 2021 was derived in; the "
            "age term extrapolates and the result is not validated."
        )
    if scr < 0.2:
        caveats.append(
            f"Serum creatinine {scr:g} mg/dL is below the lower limit of "
            "quantitation of routine assays; the result is driven by a value "
            "no laboratory reports."
        )
    elif scr > 20:
        # The low end was disclosed and the high end was not, so an impossible
        # creatinine came back as a confident "kidney failure" stage with
        # nothing said -- the same silence, in the other direction.
        caveats.append(
            f"Serum creatinine {scr:g} mg/dL is far above the range seen even "
            "in dialysis-dependent kidney failure; check the value and its "
            "units (umol/L is ~88x mg/dL)."
        )
    elif scr < 0.6 and age >= 65:
        caveats.append(
            "Creatinine-based eGFR overestimates true GFR when muscle mass is "
            "low, which is common in the elderly, so this value is likely an "
            "overestimate -- consider cystatin C before dosing renally-cleared "
            "drugs."
        )
    if caveats:
        extra["caveats"] = caveats
    if 60 <= egfr <= 150:
        stage += (
            "; G1 and G2 are CKD only with other evidence of kidney damage "
            "(e.g. albuminuria) for 3 months or more (KDIGO)"
        )
    return _ok(
        egfr,
        f"eGFR {egfr} mL/min/1.73m^2 — CKD stage {stage}",
        comp,
        **extra,
    )


# ASCVD 2013 Pooled Cohort Equations (Goff 2013). Coefficients per race/sex group;
# baseline survival S0 and group mean of the linear predictor.
_ASCVD_COEFF = {
    "white_female": {
        "ln_age": -29.799,
        "ln_age_sq": 4.884,
        "ln_tc": 13.540,
        "ln_age_tc": -3.114,
        "ln_hdl": -13.578,
        "ln_age_hdl": 3.149,
        "ln_sbp_treated": 2.019,
        "ln_sbp_untreated": 1.957,
        "smoker": 7.574,
        "ln_age_smoker": -1.665,
        "diabetes": 0.661,
        "s0": 0.9665,
        "mean": -29.18,
    },
    "white_male": {
        "ln_age": 12.344,
        "ln_tc": 11.853,
        "ln_age_tc": -2.664,
        "ln_hdl": -7.990,
        "ln_age_hdl": 1.769,
        "ln_sbp_treated": 1.797,
        "ln_sbp_untreated": 1.764,
        "smoker": 7.837,
        "ln_age_smoker": -1.795,
        "diabetes": 0.658,
        "s0": 0.9144,
        "mean": 61.18,
    },
    "black_female": {
        "ln_age": 17.114,
        "ln_tc": 0.940,
        "ln_hdl": -18.920,
        "ln_age_hdl": 4.475,
        "ln_sbp_treated": 29.291,
        "ln_age_sbp_treated": -6.432,
        "ln_sbp_untreated": 27.820,
        "ln_age_sbp_untreated": -6.087,
        "smoker": 0.691,
        "diabetes": 0.874,
        "s0": 0.9533,
        "mean": 86.61,
    },
    "black_male": {
        "ln_age": 2.469,
        "ln_tc": 0.302,
        "ln_hdl": -0.307,
        "ln_sbp_treated": 1.916,
        "ln_sbp_untreated": 1.809,
        "smoker": 0.549,
        "diabetes": 0.645,
        "s0": 0.8954,
        "mean": 19.54,
    },
}


def _resolve_race(raw: Any) -> "tuple[bool, Optional[str]]":
    """(uses the African American equations, note when the mapping is a choice)."""
    race = " ".join(re.sub(r"[^a-z]+", " ", str(raw or "").lower()).split())
    if not race:
        return False, None  # the caller has its own note for a missing race
    if not re.search(r"\b(non|not) (black|african)", race) and (
        re.search(r"\bblack\b|\bafrican americans?\b|\bafro american\b", race)
        or race in ("aa", "african")
    ):
        return True, None
    if re.search(r"\b(white|caucasian|european)\b", race) or race == "other":
        return False, None
    return False, (
        f"race {raw!r}: the Pooled Cohort Equations have no coefficients for this "
        "group, so the White coefficients were used, as the guideline advises. "
        "They may overestimate risk in East Asian and Mexican American people and "
        "underestimate it in South Asian, American Indian and Puerto Rican people."
    )


def _ascvd(a: Dict[str, Any]) -> Dict[str, Any]:
    """10-year ASCVD risk by the 2013 ACC/AHA Pooled Cohort Equations (Goff 2013).

    Valid for age 40-79, non-Hispanic White or African American. Other
    race/ethnicities use the White coefficients (per the guideline)."""
    age = _req_number(a, "age")
    if not 40 <= age <= 79:
        return {
            "status": "error",
            "error": "ASCVD PCE is validated only for ages 40-79",
        }
    # All three enter the equation through math.log, so a non-positive value is
    # a domain error rather than an extreme reading.
    tc = _req_number(a, "total_cholesterol", must_exceed=0)  # mg/dL
    hdl = _req_number(a, "hdl_cholesterol", must_exceed=0)  # mg/dL
    sbp = _req_number(a, "systolic_bp", must_exceed=0)  # mmHg
    treated = _truthy(a.get("bp_treated"))
    smoker = _truthy(a.get("smoker"))
    diabetes = _truthy(a.get("diabetes"))
    female, sex_note = _resolve_sex(a)
    race_raw = a.get("race")
    black, race_note = _resolve_race(race_raw)
    assumptions = []
    if race_note:
        assumptions.append(race_note)
    if sex_note:
        assumptions.append(sex_note)
    if race_raw is None or str(race_raw).strip() == "":
        assumptions.append(
            "'race' was not supplied; White/other coefficients were assumed "
            "by default (per the Pooled Cohort Equations guideline, which "
            "uses White coefficients for race/ethnicities other than "
            "non-Hispanic Black). This choice materially changes the result "
            "for Black patients — supply 'race' explicitly for an accurate "
            "calculation."
        )

    key = f"{'black' if black else 'white'}_{'female' if female else 'male'}"
    c = _ASCVD_COEFF[key]
    ln_age, ln_tc, ln_hdl, ln_sbp = (
        math.log(age),
        math.log(tc),
        math.log(hdl),
        math.log(sbp),
    )

    s = 0.0
    s += c["ln_age"] * ln_age
    s += c.get("ln_age_sq", 0) * ln_age * ln_age
    s += c["ln_tc"] * ln_tc + c.get("ln_age_tc", 0) * ln_age * ln_tc
    s += c["ln_hdl"] * ln_hdl + c.get("ln_age_hdl", 0) * ln_age * ln_hdl
    if treated:
        s += (
            c["ln_sbp_treated"] * ln_sbp
            + c.get("ln_age_sbp_treated", 0) * ln_age * ln_sbp
        )
    else:
        s += (
            c["ln_sbp_untreated"] * ln_sbp
            + c.get("ln_age_sbp_untreated", 0) * ln_age * ln_sbp
        )
    s += c["smoker"] * (1 if smoker else 0) + c.get("ln_age_smoker", 0) * ln_age * (
        1 if smoker else 0
    )
    s += c["diabetes"] * (1 if diabetes else 0)

    risk = (1 - c["s0"] ** math.exp(s - c["mean"])) * 100
    risk = round(risk, 1)
    if risk < 5:
        band = "low (<5%)"
    elif risk < 7.5:
        band = "borderline (5-7.4%)"
    elif risk < 20:
        band = "intermediate (7.5-19.9%)"
    else:
        band = "high (>=20%)"
    comp = {
        "group": key,
        "age": age,
        "total_cholesterol": tc,
        "hdl": hdl,
        "systolic_bp": sbp,
        "bp_treated": treated,
        "smoker": smoker,
        "diabetes": diabetes,
    }
    extra = {"unit": "percent"}
    if assumptions:
        extra["assumptions"] = assumptions
    caveats = [
        f"{name} {value:g} is outside the {low}-{high} range the equations accept; "
        "the result is an extrapolation."
        for name, value, low, high in (
            ("total_cholesterol", tc, 130, 320),
            ("hdl_cholesterol", hdl, 20, 100),
            ("systolic_bp", sbp, 90, 200),
        )
        if not low <= value <= high
    ]
    caveats.append(
        "For people without known ASCVD. The 2026 ACC/AHA dyslipidemia guideline "
        "replaced these equations by PREVENT-ASCVD, which generally gives lower risks and has "
        "other categories (<3%, 3-<5%, 5-<10%, >=10%): do not apply its treatment "
        "thresholds to this number."
    )
    extra["caveats"] = caveats
    return _ok(risk, f"10-year ASCVD risk {risk}% — {band} risk", comp, **extra)


def _bmi_caveat(weight_kg: float, height_cm: float, low: float = 10.0) -> list:
    bmi = weight_kg / (height_cm / 100.0) ** 2
    if low <= bmi <= 80:
        return []
    return [
        f"weight_kg {weight_kg:g} with height_cm {height_cm:g} is a body mass index "
        f"of {bmi:.0f}: check that the weight is in kg (1 lb = 0.4536 kg) and the "
        "height in cm (1 inch = 2.54 cm)."
    ]


def _cockcroft_gault(a: Dict[str, Any]) -> Dict[str, Any]:
    """Cockcroft-Gault Creatinine Clearance (mL/min) for renal drug dosing (Cockcroft & Gault, 1976).

    When height_cm is supplied, also computes Devine Ideal Body Weight (IBW) and
    Adjusted Body Weight (AdjBW = IBW + 0.4 * (ABW - IBW) when ABW > 1.2 * IBW)
    and selects the standard dosing weight (ABW if ABW < IBW, AdjBW if obese
    ABW > 1.2 * IBW, else IBW), reporting all three CrCl values transparently.
    """
    age = _req_number(a, "age", must_exceed=0)
    weight_kg = _req_number(a, "weight_kg", must_exceed=0)
    scr = _req_number(a, "creatinine", must_exceed=0)
    if age > 120:
        # (140 - age) turns the result negative from 140 on.
        raise ValueError(f"'age' must be at most 120 years, got {age:g}")
    female, sex_note = _resolve_sex(a)
    height_raw = a.get("height_cm")

    assumptions = []
    if sex_note:
        assumptions.append(sex_note)
    caveats = []
    if age < 18 or age > 100:
        caveats.append(
            f"age={age} is outside the adult validation range (18-100 years) of Cockcroft-Gault; "
            "use Schwartz (bedside) equation for children or population-specific renal guidance."
        )
    if scr < 0.2:
        caveats.append(
            f"creatinine={scr} mg/dL is below typical routine assay quantitation limits (0.2 mg/dL) "
            "and may overestimate CrCl in cachectic or low-muscle-mass patients."
        )
    elif scr > 15.0:
        caveats.append(
            f"creatinine={scr} mg/dL is unusually high (verify units are mg/dL, not umol/L); "
            "Cockcroft-Gault is unreliable in unstable AKI or dialysis."
        )

    sex_factor = 0.85 if female else 1.0

    def _cg(w_kg: float) -> float:
        return round(((140.0 - age) * w_kg) / (72.0 * scr) * sex_factor, 1)

    crcl_actual = _cg(weight_kg)
    comp: Dict[str, Any] = {
        "age": age,
        "weight_kg": weight_kg,
        "creatinine": scr,
        "sex": "female" if female else "male",
        "crcl_actual_bw": crcl_actual,
    }

    chosen_crcl = crcl_actual
    weight_basis = "actual_body_weight"

    if height_raw is not None and str(height_raw).strip() != "":
        height_cm = _req_number(a, "height_cm", must_exceed=0)
        caveats.extend(_bmi_caveat(weight_kg, height_cm))
        height_in = height_cm / 2.54
        inches_over_60 = max(0.0, height_in - 60.0)
        ibw = round((45.5 if female else 50.0) + 2.3 * inches_over_60, 1)
        crcl_ibw = _cg(ibw)
        comp["height_cm"] = height_cm
        comp["ibw_kg"] = ibw
        comp["crcl_ideal_bw"] = crcl_ibw

        if height_in < 60.0:
            caveats.append(
                f"height_cm={height_cm} (<152.4 cm / 60 in): Devine IBW formula is clamped at 60 inches."
            )

        if weight_kg < ibw:
            chosen_crcl = crcl_actual
            weight_basis = "actual_body_weight (actual < IBW)"
        elif weight_kg > 1.2 * ibw:
            adjbw = round(ibw + 0.4 * (weight_kg - ibw), 1)
            crcl_adj = _cg(adjbw)
            comp["adjbw_kg"] = adjbw
            comp["crcl_adjusted_bw"] = crcl_adj
            chosen_crcl = crcl_adj
            weight_basis = "adjusted_body_weight (actual > 120% IBW)"
        else:
            chosen_crcl = crcl_ibw
            weight_basis = "ideal_body_weight"
    else:
        assumptions.append(
            "'height_cm' was not supplied; CrCl was computed using actual body weight. "
            "Supply height_cm for obese patients to obtain IBW/AdjBW CrCl."
        )

    comp["weight_basis_used"] = weight_basis
    if chosen_crcl >= 90:
        band = "normal/high (>=90 mL/min)"
    elif chosen_crcl >= 60:
        band = "mildly reduced (60-89 mL/min)"
    elif chosen_crcl >= 30:
        band = "moderately reduced (30-59 mL/min; check renal dose adjustments)"
    elif chosen_crcl >= 15:
        band = "severely reduced (15-29 mL/min; renal dose adjustment/avoidance often required)"
    else:
        band = "kidney failure (<15 mL/min; check dialysis/renal contraindications)"

    extra: Dict[str, Any] = {"unit": "mL/min"}
    if caveats:
        extra["caveats"] = caveats
    if assumptions:
        extra["assumptions"] = assumptions
    return _ok(
        chosen_crcl,
        f"Cockcroft-Gault CrCl {chosen_crcl} mL/min ({weight_basis}) — {band}",
        comp,
        **extra,
    )


def _round_dose(x: float, decimals: int = 3) -> float:
    """Round to ``decimals``, but never below 4 significant digits.

    0.0003 mg (a neonate's 0.5 mcg/kg) rounded to 3 decimals is a dose of 0.
    """
    if x and abs(x) < 1:
        decimals = max(decimals, 3 - math.floor(math.log10(abs(x))))
    return round(x, decimals)


def _weight_bsa_dose(a: Dict[str, Any]) -> Dict[str, Any]:
    """Pure arithmetic weight-based (dose_per_kg) or Mosteller BSA-based (dose_per_m2) dose calculator.

    Takes only caller-supplied patient anthropometrics, target dose rate, interval,
    and optional caps; never embeds drug-specific dosing tables.
    """
    weight_kg = _req_number(a, "weight_kg", must_exceed=0)
    interval_hours = _req_number(a, "interval_hours", must_exceed=0)
    if interval_hours > 720:
        return {
            "status": "error",
            "error": "interval_hours exceeds 720 hours (30 days); verify units are hours.",
        }

    dpk = a.get("dose_per_kg")
    dpm2 = a.get("dose_per_m2")
    has_dpk = dpk is not None and str(dpk).strip() != ""
    has_dpm2 = dpm2 is not None and str(dpm2).strip() != ""
    if has_dpk and has_dpm2:
        return {
            "status": "error",
            "error": "Provide either 'dose_per_kg' OR 'dose_per_m2', not both.",
        }
    if not has_dpk and not has_dpm2:
        return {
            "status": "error",
            "error": "Provide either 'dose_per_kg' or 'dose_per_m2'.",
        }

    unit = str(a.get("dose_unit") or "mg").strip() or "mg"
    doses_per_day = 24.0 / interval_hours
    comp: Dict[str, Any] = {
        "weight_kg": weight_kg,
        "interval_hours": interval_hours,
        "doses_per_24h": round(doses_per_day, 4),
        "dose_unit": unit,
    }

    caveats: list = []
    if has_dpk:
        rate = _req_number(a, "dose_per_kg", must_exceed=0)
        raw_single = weight_kg * rate
        comp["basis"] = "weight_kg"
        comp["dose_per_kg"] = rate
    else:
        height_raw = a.get("height_cm")
        if height_raw is None or str(height_raw).strip() == "":
            return {
                "status": "error",
                "error": "'height_cm' is required when using 'dose_per_m2' (Mosteller BSA).",
            }
        height_cm = _req_number(a, "height_cm", must_exceed=0)
        rate = _req_number(a, "dose_per_m2", must_exceed=0)
        caveats = _bmi_caveat(weight_kg, height_cm, low=4.0)
        bsa = math.sqrt((height_cm * weight_kg) / 3600.0)
        raw_single = bsa * rate
        comp["basis"] = "mosteller_bsa_m2"
        comp["height_cm"] = height_cm
        comp["bsa_m2"] = round(bsa, 4)
        comp["dose_per_m2"] = rate

    single = raw_single
    capped_reasons = []
    max_single = a.get("max_single_dose")
    if max_single is not None and str(max_single).strip() != "":
        cap_s = _req_number(a, "max_single_dose", must_exceed=0)
        comp["max_single_dose"] = cap_s
        if single > cap_s:
            single = cap_s
            capped_reasons.append(
                f"single dose capped at max_single_dose ({cap_s} {unit})"
            )

    daily = single * doses_per_day
    # The most doses that can fall in one 24 h window. Given every 48 h it is a
    # whole dose, not the half dose of the 24 h average.
    window_doses = math.ceil(round(doses_per_day, 9))
    max_daily = a.get("max_daily_dose")
    if max_daily is not None and str(max_daily).strip() != "":
        cap_d = _req_number(a, "max_daily_dose", must_exceed=0)
        comp["max_daily_dose"] = cap_d
        if single * window_doses > cap_d:
            single = cap_d / window_doses
            daily = single * doses_per_day
            capped_reasons.append(
                f"daily dose capped at max_daily_dose ({cap_d} {unit}/day)"
            )

    single_r = _round_dose(single)
    daily_r = _round_dose(daily)
    comp["uncapped_single_dose"] = _round_dose(raw_single)
    comp["single_dose"] = single_r
    comp["total_daily_dose"] = daily_r
    if window_doses != doses_per_day:
        comp["max_total_in_any_24h"] = _round_dose(single * window_doses)
    comp["effective_dose_per_kg_per_dose"] = _round_dose(single / weight_kg, 4)
    comp["effective_dose_per_kg_per_day"] = _round_dose(daily / weight_kg, 4)
    if capped_reasons:
        comp["caps_applied"] = capped_reasons

    cap_note = f" [{'; '.join(capped_reasons)}]" if capped_reasons else ""
    interp = (
        f"Single dose: {single_r} {unit} every {interval_hours:g}h "
        f"({'average' if window_doses != doses_per_day else 'total'} "
        f"{daily_r} {unit}/24h, {comp['effective_dose_per_kg_per_day']} {unit}/kg/day){cap_note}"
    )
    extra: Dict[str, Any] = {"unit": unit}
    if caveats:
        extra["caveats"] = caveats
    return _ok(single_r, interp, comp, **extra)


# --------------------------------------------------------------------------- #
# Laboratory / bedside index calculators
# --------------------------------------------------------------------------- #
def _fib4(a: Dict[str, Any]) -> Dict[str, Any]:
    """FIB-4 index for hepatic fibrosis (Sterling 2006).

    FIB-4 = (age x AST) / (platelets x sqrt(ALT)). Pure arithmetic on the
    caller's own labs.
    """
    age = _req_number(a, "age", must_exceed=0)
    ast = _req_number(a, "ast", must_exceed=0)  # U/L
    alt = _req_number(a, "alt", must_exceed=0)  # U/L
    plt = _req_number(a, "platelets", must_exceed=0)  # 10^9/L
    score = round((age * ast) / (plt * math.sqrt(alt)), 2)
    if score < 1.45:
        band = "low probability of advanced fibrosis (<1.45; high negative predictive value for F0-F2)"
    elif score <= 3.25:
        band = "indeterminate (1.45-3.25; consider elastography or further staging)"
    else:
        band = "high probability of advanced fibrosis (>3.25; F3-F4 likely)"
    comp = {"age": age, "ast": ast, "alt": alt, "platelets_10e9_L": plt}
    extra: Dict[str, Any] = {}
    # Sterling's cut-offs come from HIV/HCV coinfection; for fatty liver disease
    # the AGA 2021 pathway uses 1.30 and 2.67.
    if 1.3 <= score < 1.45:
        band += "; in fatty liver disease (MASLD) indeterminate, cut-offs 1.30 and 2.67"
    elif 2.67 < score <= 3.25:
        band += "; in fatty liver disease (MASLD) high, cut-offs 1.30 and 2.67"
    if age < 35 or age > 65:
        extra["caveats"] = [
            f"FIB-4's 1.45/3.25 cutoffs were derived and validated in adults aged 35-65; "
            f"age {age:g} is outside that range. In patients >65 a higher low-risk cutoff "
            "(about 2.0) is recommended to preserve specificity."
        ]
    return _ok(score, f"FIB-4 {score}: {band}", comp, **extra)


def _apri(a: Dict[str, Any]) -> Dict[str, Any]:
    """AST-to-Platelet Ratio Index for hepatic fibrosis (Wai 2003).

    APRI = (AST / AST_upper_limit_normal) / platelets x 100.
    """
    ast = _req_number(a, "ast", must_exceed=0)  # U/L
    plt = _req_number(a, "platelets", must_exceed=0)  # 10^9/L
    uln_raw = a.get("ast_upper_limit_normal")
    uln = (
        _req_number(a, "ast_upper_limit_normal", must_exceed=0)
        if uln_raw is not None and str(uln_raw).strip() != ""
        else 40.0
    )
    score = round((ast / uln) / plt * 100, 3)
    if score < 0.5:
        band = "significant fibrosis unlikely (<0.5)"
    elif score <= 1.5:
        band = "indeterminate (0.5-1.5); >1.0 raises suspicion of cirrhosis"
    else:
        band = (
            "significant fibrosis likely (>1.5); values >2.0 are specific for cirrhosis"
        )
    comp = {"ast": ast, "ast_upper_limit_normal": uln, "platelets_10e9_L": plt}
    extra: Dict[str, Any] = {}
    if uln_raw is None or str(uln_raw).strip() == "":
        extra["assumptions"] = [
            "'ast_upper_limit_normal' was not supplied; the conventional 40 U/L was used. "
            "Supply your laboratory's AST ULN for an accurate index."
        ]
    return _ok(score, f"APRI {score}: {band}", comp, **extra)


def _mean_arterial_pressure(a: Dict[str, Any]) -> Dict[str, Any]:
    """Mean arterial pressure, MAP = (SBP + 2*DBP) / 3."""
    sbp = _req_number(a, "systolic_bp", must_exceed=0)  # mmHg
    dbp = _req_number(a, "diastolic_bp", must_exceed=0)  # mmHg
    if dbp > sbp:
        return {
            "status": "error",
            "error": f"diastolic_bp ({dbp:g}) cannot exceed systolic_bp ({sbp:g}); check the values.",
        }
    m = round((sbp + 2 * dbp) / 3.0, 1)
    if m < 65:
        band = "below 65 mmHg — commonly used threshold for inadequate organ perfusion"
    elif m <= 100:
        band = "within the usual 65-100 mmHg range"
    else:
        band = "above 100 mmHg"
    return _ok(
        m,
        f"Mean arterial pressure {m} mmHg — {band}",
        {"systolic_bp": sbp, "diastolic_bp": dbp},
        unit="mmHg",
    )


def _corrected_calcium(a: Dict[str, Any]) -> Dict[str, Any]:
    """Albumin-corrected total calcium (Payne 1973), in mg/dL.

    corrected_Ca = measured_Ca + 0.8 * (4.0 - albumin). Assumes calcium in
    mg/dL and albumin in g/dL.
    """
    ca = _req_number(a, "calcium", must_exceed=0)  # mg/dL (total)
    alb = _req_number(a, "albumin", must_exceed=0)  # g/dL
    corr = round(ca + 0.8 * (4.0 - alb), 2)
    if corr < 8.5:
        band = "below the usual reference range (<8.5 mg/dL): hypocalcemia"
    elif corr <= 10.5:
        band = "within the usual reference range (8.5-10.5 mg/dL)"
    else:
        band = "above the usual reference range (>10.5 mg/dL): hypercalcemia"
    return _ok(
        corr,
        f"Albumin-corrected calcium {corr} mg/dL — {band}",
        {"measured_calcium": ca, "albumin": alb, "normal_albumin_assumed": 4.0},
        unit="mg/dL",
        caveats=[
            "The albumin-correction formula is an approximation; where calcium status "
            "is clinically important, measure ionized calcium directly."
        ],
    )


def _anion_gap(a: Dict[str, Any]) -> Dict[str, Any]:
    """Serum anion gap = Na - (Cl + HCO3), with optional albumin correction."""
    na = _req_number(a, "sodium", must_exceed=0)  # mmol/L
    cl = _req_number(a, "chloride", must_exceed=0)  # mmol/L
    hco3 = _req_number(a, "bicarbonate", must_exceed=0)  # mmol/L
    ag = round(na - (cl + hco3), 1)
    comp: Dict[str, Any] = {"sodium": na, "chloride": cl, "bicarbonate": hco3}
    score = ag
    alb_raw = a.get("albumin")
    corrected = None
    if alb_raw is not None and str(alb_raw).strip() != "":
        alb = _req_number(a, "albumin", must_exceed=0)
        corrected = round(ag + 2.5 * (4.0 - alb), 1)
        comp["albumin"] = alb
        comp["anion_gap_uncorrected"] = ag
        comp["anion_gap_albumin_corrected"] = corrected
        score = corrected
    judged = corrected if corrected is not None else ag
    if judged > 12:
        band = "elevated (>12 mmol/L): high-anion-gap metabolic acidosis if acidemic (e.g. lactate, ketones, toxins, uremia)"
    elif judged < 8:
        band = (
            "low (<8 mmol/L): consider hypoalbuminemia, paraproteinemia, or lab error"
        )
    else:
        band = "within the usual 8-12 mmol/L range (reference range is lab-specific)"
    label = "Albumin-corrected anion gap" if corrected is not None else "Anion gap"
    return _ok(score, f"{label} {score} mmol/L — {band}", comp, unit="mmol/L")


def _fena(a: Dict[str, Any]) -> Dict[str, Any]:
    """Fractional excretion of sodium (FENa), percent.

    FENa = (urine_Na * plasma_Cr) / (plasma_Na * urine_Cr) * 100.
    """
    una = _req_number(a, "urine_sodium", must_exceed=0)  # mmol/L
    pna = _req_number(a, "plasma_sodium", must_exceed=0)  # mmol/L
    ucr = _req_number(a, "urine_creatinine", must_exceed=0)  # mg/dL
    pcr = _req_number(a, "plasma_creatinine", must_exceed=0)  # mg/dL
    fena = round((una * pcr) / (pna * ucr) * 100, 2)
    if fena > 100:
        raise ValueError(
            f"FENa would be {fena:g}%, more sodium than is filtered. Give "
            "'urine_creatinine' and 'plasma_creatinine' in the same unit "
            "(1 mmol/L = 1000 umol/L; 1 mg/dL = 88.42 umol/L)."
        )
    if fena < 1:
        band = (
            "<1%: pattern consistent with pre-renal azotemia (sodium avidly retained)"
        )
    elif fena <= 2:
        band = "1-2%: indeterminate"
    else:
        band = ">2%: pattern consistent with intrinsic renal failure / acute tubular necrosis"
    return _ok(
        fena,
        f"FENa {fena}% — {band}",
        {
            "urine_sodium": una,
            "plasma_sodium": pna,
            "urine_creatinine": ucr,
            "plasma_creatinine": pcr,
        },
        unit="percent",
        caveats=[
            "FENa is interpretable only in oliguric acute kidney injury and is confounded by "
            "diuretics and chronic kidney disease; if the patient is on a diuretic, use the "
            "fractional excretion of urea instead."
        ],
    )


def _qtc(a: Dict[str, Any]) -> Dict[str, Any]:
    """Heart-rate-corrected QT interval (Bazett and Fridericia), in ms.

    RR (s) = 60 / heart_rate. Bazett: QT / sqrt(RR). Fridericia: QT / RR**(1/3).
    """
    qt = _req_number(a, "qt_interval_ms", must_exceed=0)  # ms
    hr = _req_number(a, "heart_rate", must_exceed=0)  # bpm
    rr = 60.0 / hr
    bazett = round(qt / math.sqrt(rr), 1)
    fridericia = round(qt / (rr ** (1.0 / 3.0)), 1)
    female, sex_note = _resolve_sex(a)
    hi = 460 if female else 450

    # AHA/ACCF/HRS 2009 (Rautaharju): prolonged >=450 ms (men) / >=460 ms
    # (women), short <=390 ms. ESC 2022: suspect short QT syndrome at <=360 ms.
    def _band(qtc: float) -> str:
        if qtc >= 500:
            return "markedly prolonged"
        if qtc >= hi:
            return "prolonged"
        if qtc >= hi - 20:
            return "borderline"
        if qtc <= 360:
            return "short"
        return "normal"

    name = _band(bazett)
    band = f"{name} (QTcB {bazett} ms"
    if name == "markedly prolonged":
        band += "; >=500 ms carries substantial torsades risk"
    elif name == "prolonged":
        band += (
            f"; at or above the {hi} ms threshold for {'women' if female else 'men'}"
        )
    elif name == "short":
        band += "; <=360 ms raises the question of short QT syndrome"
    band += ")"
    if _band(fridericia) != name:
        band += f"; by Fridericia {_band(fridericia)} (QTcF {fridericia} ms)"
    comp = {
        "qt_interval_ms": qt,
        "heart_rate": hr,
        "rr_interval_s": round(rr, 3),
        "qtc_bazett_ms": bazett,
        "qtc_fridericia_ms": fridericia,
        "sex": "female" if female else "male",
    }
    extra: Dict[str, Any] = {"unit": "ms"}
    caveats = [
        "Bazett over-corrects at fast heart rates and under-corrects at slow ones; "
        "Fridericia (also reported) is more reliable outside 60-100 bpm."
    ]
    if sex_note:
        extra["assumptions"] = [sex_note]
    extra["caveats"] = caveats
    return _ok(bazett, f"QTc (Bazett) {bazett} ms — {band}", comp, **extra)


# --------------------------------------------------------------------------- #
# Additional point-based scores
# --------------------------------------------------------------------------- #
def _gcs(a: Dict[str, Any]) -> Dict[str, Any]:
    """Glasgow Coma Scale, sum of eye (1-4), verbal (1-5), motor (1-6) = 3-15."""

    def _component(key: str, lo: int, hi: int) -> int:
        v = _req_number(a, key, must_exceed=0)
        iv = int(v)
        if iv != v or not (lo <= iv <= hi):
            raise ValueError(f"'{key}' must be an integer in {lo}-{hi}, got {v}")
        return iv

    eye = _component("eye_response", 1, 4)
    verbal = _component("verbal_response", 1, 5)
    motor = _component("motor_response", 1, 6)
    total = eye + verbal + motor
    if total >= 13:
        band = "mild impairment (13-15)"
    elif total >= 9:
        band = "moderate impairment (9-12)"
    else:
        band = "severe impairment (<=8); consider definitive airway protection"
    return _ok(
        total,
        f"Glasgow Coma Scale {total} (E{eye} V{verbal} M{motor}) — {band}",
        {"eye": eye, "verbal": verbal, "motor": motor},
        max_score=15,
    )


def _chads2(a: Dict[str, Any]) -> Dict[str, Any]:
    """CHADS2 stroke risk in atrial fibrillation (Gage 2001).

    The older score that CHA2DS2-VASc refined; still used for comparison.
    """
    age = _req_number(a, "age", must_exceed=0)
    comp = {
        "CHF": int(_truthy(a.get("chf"))),
        "Hypertension": int(_truthy(a.get("hypertension"))),
        "Age>=75": 1 if age >= 75 else 0,
        "Diabetes": int(_truthy(a.get("diabetes"))),
        "Stroke/TIA": 2 if _truthy(a.get("stroke_history")) else 0,
    }
    score = sum(comp.values())
    if score == 0:
        interp = "Low risk (0)"
    elif score == 1:
        interp = "Intermediate risk (1)"
    else:
        interp = f"High risk ({score}) — anticoagulation generally recommended"
    return _ok(score, interp, comp, max_score=6)


def _perc(a: Dict[str, Any]) -> Dict[str, Any]:
    """PERC rule for pulmonary embolism rule-out (Kline 2004).

    Eight criteria; the rule is satisfied (PE can be excluded without further
    testing) only when ALL eight are negative AND clinical pretest probability
    is already low.
    """
    age = _req_number(a, "age", must_exceed=0)
    hr = _req_number(a, "heart_rate", must_exceed=0)
    spo2 = _req_number(a, "oxygen_saturation", must_exceed=0)  # percent
    criteria = {
        "age_gte_50": age >= 50,
        "heart_rate_gte_100": hr >= 100,
        "oxygen_saturation_lt_95": spo2 < 95,
        "unilateral_leg_swelling": _truthy(a.get("unilateral_leg_swelling")),
        "hemoptysis": _truthy(a.get("hemoptysis")),
        "recent_surgery_or_trauma": _truthy(a.get("recent_surgery_or_trauma")),
        "prior_vte": _truthy(a.get("prior_vte")),
        "exogenous_estrogen": _truthy(a.get("exogenous_estrogen")),
    }
    failed = [k for k, v in criteria.items() if v]
    score = len(failed)
    unknown = [k for k in _FINDINGS["perc"] if not _given(a, k)]
    if score == 0 and unknown:
        interp = (
            f"PERC incomplete: none of the {8 - len(unknown)} supplied criteria is met, "
            f"but {', '.join(unknown)} were not supplied. PE CANNOT be excluded by PERC "
            "until all 8 criteria are known to be negative."
        )
    elif score == 0:
        interp = (
            "PERC negative (0/8): in a patient whose clinical pretest probability is already "
            "low (<15%), PE can be excluded without D-dimer or imaging."
        )
    else:
        interp = (
            f"PERC positive ({score}/8): the rule does not apply; "
            f"criteria met: {', '.join(failed)}. Proceed to D-dimer or imaging per pretest probability."
        )
    return _ok(score, interp, criteria, max_score=8)


# Findings that count as absent when the caller does not mention them. The
# answer names them, because a score that leaves out a finding is too low.
_FINDINGS: Dict[str, tuple] = {
    "cha2ds2_vasc": (
        "chf",
        "hypertension",
        "diabetes",
        "stroke_history",
        "vascular_disease",
    ),
    "has_bled": (
        "hypertension",
        "renal_disease",
        "liver_disease",
        "stroke_history",
        "bleeding_history",
        "labile_inr",
        "drugs",
        "alcohol",
    ),
    "curb_65": ("confusion", "elevated_urea", "high_resp_rate", "low_bp"),
    "qsofa": ("high_resp_rate", "altered_mentation", "low_sbp"),
    "child_pugh": ("ascites", "encephalopathy"),
    "wells_dvt": (
        "active_cancer",
        "immobilization",
        "recent_surgery",
        "localized_tenderness",
        "leg_swollen",
        "calf_swelling",
        "pitting_edema",
        "collateral_veins",
        "previous_dvt",
        "alternative_diagnosis",
    ),
    "wells_pe": (
        "clinical_dvt",
        "pe_most_likely",
        "tachycardia",
        "immobilization",
        "previous_vte",
        "hemoptysis",
        "malignancy",
    ),
    "meld_na": ("dialysis",),
    "meld_3": ("dialysis",),
    "ascvd": ("bp_treated", "smoker", "diabetes"),
    "chads2": ("chf", "hypertension", "diabetes", "stroke_history"),
    "perc": (
        "unilateral_leg_swelling",
        "hemoptysis",
        "recent_surgery_or_trauma",
        "prior_vte",
        "exogenous_estrogen",
    ),
}
# The value that gives the most points; True where not listed. An alternative
# diagnosis lowers the Wells DVT score, so its worst case is its absence.
_WORST = {
    "ascites": "severe",
    "encephalopathy": "grade3-4",
    "alternative_diagnosis": False,
}


def _disclose_missing(calculator, handler, args, result) -> Dict[str, Any]:
    """Name the findings counted as absent and how far they could move the score."""
    missing = [k for k in _FINDINGS.get(calculator, ()) if not _given(args, k)]
    if not missing or result.get("status") != "success":
        return result
    data = result["data"]
    worst = handler({**args, **{k: _WORST.get(k, True) for k in missing}})["data"]
    data["not_supplied"] = missing
    data["score_if_all_present"] = worst["score"]
    if data["interpretation"].startswith("PERC incomplete"):
        return result  # already says so
    data["interpretation"] = (
        f"{data['interpretation'].rstrip('.')}. "
        f"Not supplied and counted as absent: {', '.join(missing)}"
    )
    if worst["score"] != data["score"]:
        data["interpretation"] += f"; with them the score could reach {worst['score']}"
    return result


_DISPATCH: Dict[str, Callable[[Dict[str, Any]], Dict[str, Any]]] = {
    "cha2ds2_vasc": _cha2ds2_vasc,
    "has_bled": _has_bled,
    "curb_65": _curb_65,
    "qsofa": _qsofa,
    "child_pugh": _child_pugh,
    "wells_dvt": _wells_dvt,
    "wells_pe": _wells_pe,
    "meld_na": _meld_na,
    "meld_3": _meld_3,
    "ckd_epi": _ckd_epi,
    "ascvd": _ascvd,
    "cockcroft_gault": _cockcroft_gault,
    "weight_bsa_dose": _weight_bsa_dose,
    "fib4": _fib4,
    "apri": _apri,
    "mean_arterial_pressure": _mean_arterial_pressure,
    "corrected_calcium": _corrected_calcium,
    "anion_gap": _anion_gap,
    "fena": _fena,
    "qtc": _qtc,
    "gcs": _gcs,
    "chads2": _chads2,
    "perc": _perc,
}


@register_tool("ClinicalCalculatorTool")
class ClinicalCalculatorTool(BaseTool):
    """Compute a validated clinical risk score selected by ``fields.calculator``."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.calculator = tool_config.get("fields", {}).get("calculator")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        handler = _DISPATCH.get(self.calculator)
        if handler is None:
            return {
                "status": "error",
                "error": f"Unknown calculator '{self.calculator}'. Available: {', '.join(sorted(_DISPATCH))}",
            }
        try:
            args, converted = _convert_units(arguments or {})
            findings = _FINDINGS.get(self.calculator, ())
            if self.calculator in ("qsofa", "wells_dvt", "wells_pe") and not any(
                _given(args, k) for k in findings
            ):
                raise ValueError(
                    "No finding was supplied, so there is nothing to score. Pass "
                    f"true or false for: {', '.join(findings)}"
                )
            result = handler(args)
            result = _disclose_missing(self.calculator, handler, args, result)
            if converted and result.get("status") == "success":
                result["data"]["unit_conversions"] = converted
            return result
        except ValueError as e:
            return {"status": "error", "error": str(e)}
        except Exception as e:  # noqa: BLE001 - tools must never raise
            return {
                "status": "error",
                "error": f"{self.calculator} calculation error: {str(e)}",
            }
