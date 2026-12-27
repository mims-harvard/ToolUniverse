"""Unit tests for OpenFDA generic dedup guard, SPL table compaction, name resolution, and FDA_search_label_text."""

from unittest.mock import patch

import pytest

from tooluniverse.openfda_tool import (
    FDADrugLabelTool,
    FDALabelTextSearchTool,
    _class_name_error,
    _compact_label_tables,
    _fix5_dedup_rows,
    _fix5_dedup_split,
    _g7_plan,
    _html_table_to_text,
)


@pytest.mark.unit
def test_dedup_collapses_same_route_generic_but_preserves_unique_dose_and_other_routes():
    """Near-duplicate generic labels collapse only when route matches and numeric dose facts are preserved."""
    base_prose = (
        "Dosage and Administration: Recommended adult dosage for acute gout flares is 1.2 mg at the first sign "
        "of a flare followed by 0.6 mg one hour later for a maximum total dose of 1.8 mg over a one hour period. "
        "Patients with severe renal impairment require careful dose reduction and close monitoring for myopathy "
        "and myelosuppression throughout therapy. Avoid concomitant strong CYP3A4 inhibitors in renal impairment."
    )
    row_oral_1 = {
        "openfda.route": ["ORAL"],
        "effective_time": "20250101",
        "dosage_and_administration": [
            base_prose + " Manufactured by Generic Pharma A, Street 100."
        ],
    }
    row_oral_2 = {
        "openfda.route": ["ORAL"],
        "effective_time": "20240101",
        "dosage_and_administration": [
            base_prose + " Distributed by Generic Pharma B, Street 200."
        ],
    }
    row_oral_unique_dose = {
        "openfda.route": ["ORAL"],
        "effective_time": "20240101",
        "dosage_and_administration": [
            base_prose
            + " For pediatric familial Mediterranean fever, give 0.3 mg once daily in children aged 4 to 6 years."
        ],
    }
    row_iv = {
        "openfda.route": ["INTRAVENOUS"],
        "effective_time": "20240101",
        "dosage_and_administration": [base_prose],
    }
    kept, dropped = _fix5_dedup_rows(
        [row_oral_1, row_oral_2, row_oral_unique_dose, row_iv]
    )
    assert dropped == 1
    assert len(kept) == 3
    routes = [r["openfda.route"][0] for r in kept]
    assert "INTRAVENOUS" in routes
    assert any("0.3 mg once daily" in r["dosage_and_administration"][0] for r in kept)


@pytest.mark.unit
def test_spl_table_compaction_expands_rowspan_and_preserves_all_cells():
    """SPL HTML tables render to compact pipe-delimited text with exact rowspan alignment and zero text loss."""
    html = (
        "<table><caption>Table 1: Renal Dosing</caption>"
        "<tr><th>CrCl</th><th>Dose</th><th>Interval</th></tr>"
        "<tr><td rowspan='2'>&lt;30 mL/min</td><td>15 mg/kg</td><td>q48h</td></tr>"
        "<tr><td>10 mg/kg</td><td>q24h</td></tr>"
        "<tr><td colspan='3'>Monitor trough before next dose</td></tr>"
        "</table>"
    )
    rendered = _html_table_to_text(html)
    assert "Table 1: Renal Dosing" in rendered
    assert "<30 mL/min | 15 mg/kg | q48h" in rendered
    assert "<30 mL/min | 10 mg/kg | q24h" in rendered
    assert "Monitor trough before next dose" in rendered

    wrapped = _compact_label_tables(
        {"results": [{"dosage_and_administration_table": [html]}]}
    )
    assert wrapped["results"][0]["dosage_and_administration_table"][0] == rendered


@pytest.mark.unit
def test_drug_abbreviation_plan_and_class_name_guard():
    """Clinical abbreviations expand cleanly and generic drug-class queries return a clear error."""
    plan = _g7_plan("TMP-SMX")
    assert plan is not None
    assert plan["abbreviated"] is True
    assert plan["whole"] == "sulfamethoxazole and trimethoprim"

    err = _class_name_error("ACE inhibitor")
    assert err is not None and err["status"] == "error"
    assert _class_name_error("lisinopril") is None


@pytest.mark.unit
def test_fda_label_text_search_ranks_matching_sentences_across_sections():
    """FDALabelTextSearchTool retrieves and IDF-ranks relevant sentences across label sections."""
    fake_payload = {
        "meta": {"results": {"total": 1}},
        "results": [
            {
                "set_id": "set-1",
                "effective_time": "20250101",
                "openfda": {
                    "brand_name": ["ULTRAM"],
                    "generic_name": ["TRAMADOL HYDROCHLORIDE"],
                    "route": ["ORAL"],
                    "product_type": ["HUMAN PRESCRIPTION DRUG"],
                },
                "boxed_warning": [
                    "5.6 Ultra-Rapid Metabolism of Tramadol and Other Risk Factors for Life-Threatening Respiratory Depression. "
                    "Patients who are CYP2D6 ultra-rapid metabolizers convert tramadol to its active metabolite more rapidly and completely."
                ],
                "indications_and_usage": [
                    "Indicated in adults for management of pain severe enough to require an opioid analgesic."
                ],
            }
        ],
    }
    tool = FDALabelTextSearchTool(
        {
            "name": "FDA_search_label_text",
            "fields": {
                "search_fields": {
                    "drug_name": ["openfda.brand_name", "openfda.generic_name"]
                },
                "return_fields": [],
            },
        }
    )
    with patch("tooluniverse.openfda_tool._openfda_get", return_value=fake_payload):
        res = tool.run(
            {"drug_name": "tramadol", "query": "CYP2D6 ultra-rapid metabolizer"}
        )

    assert res["status"] == "success"
    assert res["passages"]
    assert res["passages"][0]["section"] == "boxed_warning"
    assert "cyp2d6" in res["passages"][0]["matched_terms"]


@pytest.mark.unit
def test_superscripts_do_not_join_the_number_before_them():
    """10<sup>9</sup>/L must not read as 109/L, nor a dose with footnote 1 as ten times the dose."""
    html = (
        "<table><tr><td>ANC &lt; 1.0 x 10<sup>9</sup>/L</td><td>100 mg <sup>1</sup></td>"
        "<td>30<sup>2</sup></td><td>2<sup>nd</sup> dose</td><td>Jakafi<sup>&#174;</sup></td></tr></table>"
    )
    assert _html_table_to_text(html) == (
        "ANC < 1.0 x 10^9/L | 100 mg^1 | 30^2 | 2nd dose | Jakafi®"
    )


@pytest.mark.unit
def test_a_table_whose_numbers_would_change_stays_html():
    html = "<table><tr><td>dose</td><td><content>1</content>00 mg</td></tr></table>"
    assert _html_table_to_text(html) == html


def _label(brand, generic):
    return {
        "set_id": brand,
        "effective_time": "20250101",
        "openfda.brand_name": [brand],
        "openfda.generic_name": [generic],
        "dosage_and_administration": ["Give 20 units/kg."],
    }


@pytest.mark.unit
@pytest.mark.parametrize(
    "name, rows, refused",
    [
        (
            "C1 esterase inhibitor",
            [_label("RUCONEST", "C1 ESTERASE INHIBITOR RECOMBINANT")],
            False,
        ),
        ("ACE inhibitor", [_label("DIGOXIN", "DIGOXIN")], True),
        ("statins", [], True),
    ],
)
def test_a_medicine_named_like_a_class_is_still_answered(name, rows, refused):
    """Only a name that no returned label carries is refused as a drug class."""
    tool = FDADrugLabelTool(
        {
            "name": "FDA_get_dosage_by_drug_name",
            "fields": {
                "search_fields": {
                    "drug_name": ["openfda.brand_name", "openfda.generic_name"]
                },
                "return_fields": ["dosage_and_administration"],
            },
        }
    )
    found = {"meta": {"skip": 0, "total": len(rows)}, "results": rows}
    with patch("tooluniverse.openfda_tool._g7_unresolved_run", return_value=found):
        out = tool.run({"drug_name": name})
    assert (out.get("status") == "error") is refused


@pytest.mark.unit
def test_a_failed_request_for_a_class_name_is_reported_as_the_failure():
    tool = FDADrugLabelTool(
        {
            "name": "FDA_get_dosage_by_drug_name",
            "fields": {
                "search_fields": {"drug_name": ["openfda.brand_name"]},
                "return_fields": ["dosage"],
            },
        }
    )
    failure = {"error": {"code": "TRANSPORT_ERROR", "message": "down"}}
    with patch("tooluniverse.openfda_tool._g7_unresolved_run", return_value=failure):
        assert tool.run({"drug_name": "statins"}) == failure


@pytest.mark.unit
def test_near_duplicates_are_counted_apart_from_exact_ones():
    prose = " ".join("word%d" % i for i in range(120))
    rows = [
        {"openfda.route": ["ORAL"], "effective_time": day, "warnings": [text]}
        for day, text in [
            ("20250101", prose),
            ("20250101", prose),
            ("20240101", prose + " Made by Pharma B."),
        ]
    ]
    kept, exact, near = _fix5_dedup_split(rows)
    assert (len(kept), exact + near, near) == (1, 2, 1)
