"""Unit and live API tests for EMA_Medicines, ClinicalCalc dosing extensions, and openFDA fix5_v1 + special-population dosing."""

from __future__ import annotations

import pytest

from tooluniverse.clinical_calculators_tool import ClinicalCalculatorTool
from tooluniverse.ema_medicines_tool import EMAMedicinesTool
from tooluniverse.openfda_tool import _attach_population_applicability, _default_label_window


def test_cockcroft_gault_normal_and_obese():
    tool = ClinicalCalculatorTool({"fields": {"calculator": "cockcroft_gault"}})
    # 72M, 75 kg, 175 cm (IBW=70.5 kg -> actual within 120% IBW -> IBW used), Cr 1.4
    res = tool.run({"age": 72, "weight_kg": 75, "creatinine": 1.4, "sex": "male", "height_cm": 175})
    assert res["status"] == "success"
    data = res["data"]
    assert "score" in data and data["unit"] == "mL/min"
    assert data["components"]["ibw_kg"] == 70.5
    assert data["components"]["weight_basis_used"] == "ideal_body_weight"
    assert 45.0 <= data["score"] <= 52.0

    # Obese female: 68F, 95 kg, 160 cm (IBW=52.4 kg, AdjBW=69.4 kg)
    res_ob = tool.run({"age": 68, "weight_kg": 95, "creatinine": 1.3, "sex": "female", "height_cm": 160})
    assert res_ob["status"] == "success"
    data_ob = res_ob["data"]
    assert data_ob["components"]["weight_basis_used"].startswith("adjusted_body_weight")
    assert "crcl_adjusted_bw" in data_ob["components"]

    # Pediatric age caveat
    res_ped = tool.run({"age": 10, "weight_kg": 30, "creatinine": 0.6, "sex": "male"})
    assert res_ped["status"] == "success"
    assert "caveats" in res_ped["data"] and any("18-100" in c for c in res_ped["data"]["caveats"])


def test_weight_bsa_dose_pure_arithmetic():
    tool = ClinicalCalculatorTool({"fields": {"calculator": "weight_bsa_dose"}})
    # 1.2 kg preterm neonate, 5 mg/kg q48h -> 6 mg/dose, 3 mg/24h
    r_neo = tool.run({"weight_kg": 1.2, "dose_per_kg": 5.0, "interval_hours": 48, "dose_unit": "mg"})
    assert r_neo["status"] == "success"
    assert r_neo["data"]["score"] == 6.0
    assert r_neo["data"]["components"]["total_daily_dose"] == 3.0
    assert r_neo["data"]["components"]["doses_per_24h"] == 0.5

    # Weight-based with max_single_dose cap
    r_cap = tool.run({
        "weight_kg": 80,
        "dose_per_kg": 15.0,
        "interval_hours": 6,
        "max_single_dose": 1000,
        "max_daily_dose": 3000,
    })
    assert r_cap["status"] == "success"
    assert r_cap["data"]["score"] == 750.0  # capped to 3000/day across 4 doses
    assert r_cap["data"]["components"]["total_daily_dose"] == 3000.0
    assert len(r_cap["data"]["components"]["caps_applied"]) == 2

    # BSA-based (Mosteller)
    r_bsa = tool.run({"weight_kg": 70, "height_cm": 175, "dose_per_m2": 100, "interval_hours": 24})
    assert r_bsa["status"] == "success"
    assert 180.0 <= r_bsa["data"]["score"] <= 190.0
    assert r_bsa["data"]["components"]["basis"] == "mosteller_bsa_m2"

    # Mutually exclusive error handling (never raises)
    r_err = tool.run({"weight_kg": 70, "dose_per_kg": 5, "dose_per_m2": 100, "interval_hours": 24})
    assert r_err["status"] == "error"


def test_openfda_fix5_window_and_population_applicability():
    # 10 combos first + 2 single-ingredient labels beyond index 8 (ORAL & INTRAVENOUS)
    rows = [
        {"openfda.generic_name": ["METOPROLOL AND HYDROCHLOROTHIAZIDE"], "openfda.route": ["ORAL"], "dosage_and_administration": [f"combo {i}"]}
        for i in range(10)
    ] + [
        {"openfda.generic_name": ["METOPROLOL TARTRATE"], "openfda.route": ["ORAL"], "dosage_and_administration": ["oral single"]},
        {"openfda.generic_name": ["METOPROLOL TARTRATE"], "openfda.route": ["INTRAVENOUS"], "dosage_and_administration": ["iv single"]},
        {"openfda.generic_name": ["METOPROLOL TARTRATE"], "openfda.route": ["ORAL"], "dosage_and_administration": ["oral single"]},
    ]
    res = _default_label_window({"results": rows, "result_count": len(rows)}, {"drug_name": "metoprolol"})
    assert res["result_count"] == 2
    inv = res["label_inventory"]
    assert inv["openfda_filter_version"] == "fix5_v1"
    assert inv["combination_products_excluded"] == 10
    assert inv["exact_duplicates_removed"] == 1
    assert set(inv["routes_of_shown_labels"]) == {"ORAL", "INTRAVENOUS"}

    # Population applicability summary
    pop_res = _attach_population_applicability(
        {
            "results": [
                {
                    "dosage_and_administration": ["Adult dose 5 mg once daily; renal impairment CrCl <40 mL/min start 2.5 mg."],
                    "pediatric_use": ["Safety and effectiveness in pediatric patients have not been established."],
                    "geriatric_use": ["No overall differences observed."],
                    "contraindications": ["Caution in bronchospastic disease / asthma."],
                }
            ]
        },
        ["dosage_and_administration", "pediatric_use", "geriatric_use", "use_in_specific_populations"],
    )
    pa = pop_res["population_applicability"]
    assert pa["labels_with_pediatric_use"] == 1
    assert pa["mentions_renal_adjustment"] is True
    assert pa["mentions_bronchospasm_or_asthma"] is True
    assert len(pa["not_established_statements"]) == 1


@pytest.mark.network
def test_ema_medicines_live_api():
    tool = EMAMedicinesTool({})
    s = tool.run({"operation": "search", "query": "apixaban", "category": "Human", "limit": 5})
    assert s["status"] == "success"
    assert len(s["data"]) >= 1
    assert any("eliquis" in (r.get("name_of_medicine") or "").lower() for r in s["data"])

    d = tool.run({"operation": "get_details", "medicine_name": "Tryngolza"})
    assert d["status"] == "success"
    assert "olezarsen" in (d["data"].get("active_substance") or "").lower()

    err = tool.run({"operation": "get_details"})
    assert err["status"] == "error"


def test_ema_unescape_entities_decodes_html():
    """EMA free text with HTML entities is decoded to plain text at load."""
    from tooluniverse.ema_medicines_tool import _unescape_entities

    assert _unescape_entities("Adults&nbsp;Prevention &amp; cure") == "Adults Prevention & cure"
    assert _unescape_entities("plain") == "plain"
    # non-breaking space (U+00A0) is normalised to a regular space
    assert _unescape_entities("a\xa0b") == "a b"
    # recurses into nested containers and leaves non-strings untouched
    nested = _unescape_entities({"k": ["x&amp;y", 3, None]})
    assert nested == {"k": ["x&y", 3, None]}


def test_new_calculators_match_published_reference_values():
    """Each added calculator is a published formula; pin a hand-checkable value."""

    def calc(name, args):
        return ClinicalCalculatorTool({"fields": {"calculator": name}}).run(args)

    # FIB-4 = (age*AST)/(plt*sqrt(ALT)) = (60*50)/(150*sqrt(40)) = 3.16
    assert calc("fib4", {"age": 60, "ast": 50, "alt": 40, "platelets": 150})["data"]["score"] == 3.16
    # APRI = (AST/ULN)/plt*100 = (80/40)/150*100 = 1.333 (ULN defaults to 40)
    assert calc("apri", {"ast": 80, "platelets": 150})["data"]["score"] == 1.333
    # MAP = (120 + 2*80)/3 = 93.3
    assert calc("mean_arterial_pressure", {"systolic_bp": 120, "diastolic_bp": 80})["data"]["score"] == 93.3
    # Corrected Ca = 8.0 + 0.8*(4-2) = 9.6
    assert calc("corrected_calcium", {"calcium": 8.0, "albumin": 2.0})["data"]["score"] == 9.6
    # Anion gap = 140 - (100+24) = 16; albumin-corrected 2.0 -> 16 + 2.5*2 = 21
    assert calc("anion_gap", {"sodium": 140, "chloride": 100, "bicarbonate": 24})["data"]["score"] == 16.0
    assert calc("anion_gap", {"sodium": 140, "chloride": 100, "bicarbonate": 24, "albumin": 2.0})["data"]["score"] == 21.0
    # FENa = (20*2)/(140*40)*100 = 0.71
    assert calc("fena", {"urine_sodium": 20, "plasma_sodium": 140, "urine_creatinine": 40, "plasma_creatinine": 2.0})["data"]["score"] == 0.71
    # QTc Bazett: QT 400, HR 75 -> RR 0.8 -> 400/sqrt(0.8) = 447.2
    assert calc("qtc", {"qt_interval_ms": 400, "heart_rate": 75, "sex": "male"})["data"]["components"]["qtc_bazett_ms"] == 447.2
    # GCS E4V5M6 = 15; out-of-range component errors
    assert calc("gcs", {"eye_response": 4, "verbal_response": 5, "motor_response": 6})["data"]["score"] == 15
    assert calc("gcs", {"eye_response": 7, "verbal_response": 5, "motor_response": 6})["status"] == "error"
    # CHADS2: HTN + age>=75 + stroke(2) = 4
    assert calc("chads2", {"age": 76, "hypertension": True, "stroke_history": True})["data"]["score"] == 4
    # PERC: all negative -> 0 (rule-out eligible); one positive -> 1
    assert calc("perc", {"age": 40, "heart_rate": 80, "oxygen_saturation": 98})["data"]["score"] == 0
    assert calc("perc", {"age": 55, "heart_rate": 80, "oxygen_saturation": 98})["data"]["score"] == 1


def test_clinical_calculators_reject_unknown_parameters():
    """Every clinical score locks its schema so a misspelled flag errors instead
    of being silently scored as absent (which would change the recommendation)."""
    import json
    from pathlib import Path

    import tooluniverse

    data = Path(tooluniverse.__file__).parent / "data" / "clinical_calculators_tools.json"
    tools = json.loads(data.read_text())
    assert tools, "clinical_calculators_tools.json is empty"
    for t in tools:
        assert t["parameter"].get("additionalProperties") is False, (
            f"{t['name']} must set additionalProperties:false to reject typo'd params"
        )
