"""Unit tests for OpenFDA generic dedup guard, SPL table compaction, name resolution, and FDA_search_label_text."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import tooluniverse

from tooluniverse.openfda_tool import (
    FDADrugLabelTool,
    FDALabelTextSearchTool,
    _class_name_error,
    _compact_label_tables,
    _fix5_dedup_rows,
    _g7_names,
    _g7_plan,
    _html_table_to_text,
)


@pytest.mark.unit
def test_only_labels_with_exactly_the_same_text_are_dropped():
    """One sentence more, in one label only, is what a reader may be looking for."""
    prose = "Give 1.2 mg at the first sign of a flare. " * 20
    rows = [
        {"warnings": [prose]},
        {"warnings": [prose]},
        {"warnings": [prose + "Not for patients with mitochondrial disease."]},
    ]
    kept, dropped = _fix5_dedup_rows(rows)
    assert dropped == 1 and kept == [rows[0], rows[2]]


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
        assert tool.run({"drug_name": "ACE inhibitor"}) == failure


FAILURE = {"error": {"code": "TRANSPORT_ERROR", "message": "down"}}
NOT_FOUND = {"error": {"code": "NOT_FOUND", "message": "No matches found!"}}


def _raw(brand, generic, **sections):
    """A label as openFDA returns it."""
    return {
        "set_id": brand,
        "effective_time": "20250101",
        "openfda": {
            "brand_name": [brand],
            "generic_name": [generic],
            "route": ["ORAL"],
            "product_type": ["HUMAN PRESCRIPTION DRUG"],
        },
        **{k: [v] for k, v in sections.items()},
    }


def _search(drug, query, *labels, answer=None):
    tool = FDALabelTextSearchTool({"name": "FDA_search_label_text", "fields": {}})
    payload = {"meta": {"results": {"total": len(labels)}}, "results": list(labels)}
    with patch(
        "tooluniverse.openfda_tool._openfda_get",
        side_effect=answer or (lambda url: payload),
    ):
        return tool.run({"drug_name": drug, "query": query})


@pytest.mark.unit
@pytest.mark.parametrize(
    "one, other",
    [
        ("to 5 mg once daily", "to 2 mg once daily"),
        ("to 5 mg once daily", "to 5 mcg once daily"),
        ("if below 30 mL/min", "if above 30 mL/min"),
        ("if <30 mL/min", "if >30 mL/min"),
    ],
)
def test_sentences_that_differ_in_one_sign_are_both_shown(one, other):
    text = "In patients with renal impairment reduce the dose of this medicine %s."
    out = _search(
        "drugazole",
        "renal impairment",
        _raw("A", "DRUGAZOLE", warnings=text % one),
        _raw("B", "DRUGAZOLE", warnings=text % other),
    )
    assert len(out["passages"]) == 2
    assert not any("also_in_labels" in p for p in out["passages"])


@pytest.mark.unit
def test_also_in_labels_counts_labels_and_the_limit_is_told():
    def text(name):
        return f"{name} may cause renal failure [see Warnings (5.1)]."

    twice = text("Drugazole") + " Stop it. " + text("Drugazole")
    many = " ".join(f"Renal case number {i} was mild." for i in range(20))
    out = _search(
        "drugazole",
        "renal failure",
        _raw("Alpha", "DRUGAZOLE", warnings=text("ALPHA"), precautions=many),
        _raw("Beta", "DRUGAZOLE", warnings=twice, adverse_reactions=twice),
        _raw("Gamma", "DRUGAZOLE", warnings=twice),
    )
    assert out["passages"][0]["also_in_labels"] == 2
    assert len(out["passages"]) == 8
    assert out["more_matches"] == 13
    assert "At most 8 are shown; 13 other sentences" in out["note"]


@pytest.mark.unit
def test_a_hit_inside_a_table_points_to_the_table():
    html = (
        "<table><tr><th>CrCl</th><th>Dose</th></tr>"
        "<tr><td>30 to 50</td><td>250 mg renal dose daily</td></tr></table>"
    )
    label = _raw(
        "A",
        "DRUGAZOLE",
        dosage_and_administration="CrCl Dose 30 to 50 250 mg renal dose daily",
        warnings="Watch renal function.",
    )
    label["dosage_and_administration_table"] = [html]
    label["warnings_table"] = [html]
    label["precautions"] = ["A 250 mg renal dose daily was well tolerated by all."]
    label["precautions_table"] = [html]
    by_section = {
        p["section"]: p for p in _search("drugazole", "renal", label)["passages"]
    }
    hit = by_section["dosage_and_administration"]
    assert hit["table_field"] == "dosage_and_administration_table"
    assert "FDA_get_dosage" in hit["table_note"]
    assert "table_field" not in by_section["warnings"]
    assert "table_field" not in by_section["precautions"]


@pytest.mark.unit
def test_a_strength_in_the_query_is_looked_for():
    text = "Give a dose of 5 mg twice daily. Give a dose of 2.5 mg twice daily."
    out = _search("drugazole", "dose 2.5 mg", _raw("A", "DRUGAZOLE", dosage=text))
    assert "2.5 mg" in out["passages"][0]["sentence"]


@pytest.mark.unit
def test_the_antidote_of_a_drug_is_not_the_drug():
    antidote = _raw("DigiFab", "OVINE DIGOXIN IMMUNE FAB", warnings="Renal failure.")
    unnamed = {
        "set_id": "x",
        "spl_product_data_elements": ["DIGIBIND digoxin immune fab ovine DIGOXIN"],
        "warnings": ["Renal failure."],
    }
    lanoxin = _raw("Lanoxin", "DIGOXIN", warnings="Reduce in renal failure.")
    out = _search("digoxin", "renal", antidote, unnamed, lanoxin)
    assert [label["product"] for label in out["labels_searched"]] == ["Lanoxin"]
    out = _search("digibind", "renal", unnamed)
    assert out["status"] == "success"


@pytest.mark.unit
@pytest.mark.parametrize("name", ["NSAID", "NSAIDs", "opioids"])
def test_a_class_is_refused_though_product_names_contain_it(name):
    label = _raw("Ibuprofen (NSAID) opioids nsaids", "IBUPROFEN", warnings="Renal.")
    assert "drug class" in _search(name, "renal", label)["error"]
    with patch("tooluniverse.openfda_tool._g7_unresolved_run") as run:
        assert "drug class" in _section_tool().run({"drug_name": name})["error"]
    run.assert_not_called()


def _section_tool():
    fields = {
        "search_fields": {"drug_name": ["openfda.generic_name"]},
        "return_fields": ["dosage_and_administration"],
    }
    return FDADrugLabelTool({"name": "FDA_get_dosage_by_drug_name", "fields": fields})


def _ask_sections(name, answers, combination=NOT_FOUND):
    """The section tool with openFDA answering per drug name."""
    with (
        patch(
            "tooluniverse.openfda_tool._g7_unresolved_run",
            side_effect=lambda tool, args: answers.get(args["drug_name"], NOT_FOUND),
        ),
        patch("tooluniverse.openfda_tool._openfda_get", return_value=combination),
    ):
        return _section_tool().run({"drug_name": name})


OXACILLIN = {"meta": {"total": 1}, "results": [_label("OXACILLIN", "OXACILLIN")]}


@pytest.mark.unit
@pytest.mark.parametrize(
    "other, answers, words",
    [
        ("nafcillin", {"nafcillin": FAILURE}, "request for 'nafcillin' FAILED (down)"),
        ("xyzzyx", {}, "No label is named 'xyzzyx'"),
    ],
)
def test_the_missing_half_of_two_drugs_is_named(other, answers, words):
    out = _ask_sections(f"oxacillin/{other}", {"oxacillin": OXACILLIN, **answers})
    assert words in out["note"]
    assert [e["searched_as"] for e in out["name_resolution"]["per_name"]] == [
        "oxacillin",
        other,
    ]


@pytest.mark.unit
def test_a_combination_that_could_not_be_looked_up_is_an_error():
    """Not the labels of one half, as if the combination did not exist."""
    name = "sacubitril/valsartan"
    half = {"valsartan": {"results": [_label("DIOVAN", "VALSARTAN")]}}
    assert _ask_sections(name, {**half, name: FAILURE}) == FAILURE
    combined = {**half, "sacubitril and valsartan": FAILURE}
    assert _ask_sections(name, combined) == FAILURE
    assert _ask_sections(name, half, combination=FAILURE) == FAILURE


@pytest.mark.unit
def test_text_search_names_the_unknown_half_and_fails_with_a_failed_one():
    label = _raw("OXACILLIN", "OXACILLIN", warnings="Renal failure.")

    def answer(url):
        if "xyzzyx" in url.lower():
            return NOT_FOUND
        if "nafcillin" in url.lower() and "oxacillin" not in url.lower():
            return FAILURE
        if "nafcillin" in url.lower():
            return NOT_FOUND
        return {"results": [label]}

    out = _search("oxacillin/xyzzyx", "renal", answer=answer)
    assert out["name_resolution"]["not_found"] == ["xyzzyx"]
    assert "No label is named 'xyzzyx'" in out["note"]
    assert _search("oxacillin/nafcillin", "renal", answer=answer)["status"] == "error"


@pytest.mark.unit
def test_every_field_of_an_answer_is_in_the_schema():
    path = Path(tooluniverse.__file__).parent / "data/fda_drug_labeling_tools.json"
    configs = {t["name"]: t for t in json.loads(path.read_text())}
    schema = configs["FDA_search_label_text"]["return_schema"]["properties"]
    label = _raw("OXACILLIN", "OXACILLIN", warnings="Renal failure.")
    empty = {"results": []}
    out = _search(
        "oxacillin/xyzzyx",
        "renal",
        answer=lambda url: empty if "xyzzyx" in url.lower() else {"results": [label]},
    )
    assert set(out) <= set(schema)
    assert set(out["passages"][0]) <= set(schema["passages"]["items"]["properties"])
    assert set(out["labels_searched"][0]) <= set(
        schema["labels_searched"]["items"]["properties"]
    )


def _unnamed(blob, **sections):
    """A label to which openFDA has given no names, as many have."""
    return {
        "set_id": blob[:20],
        "spl_product_data_elements": [blob],
        **{k: [v] for k, v in sections.items()},
    }


LACOSAMIDE = (
    "Lacosamide Lacosamide LACOSAMIDE LACOSAMIDE POTASSIUM CHLORIDE SODIUM CHLORIDE "
    "MANNITOL LACTOSE LACTOSE MONOHYDRATE GLYCERIN WATER"
)


@pytest.mark.unit
@pytest.mark.parametrize(
    "name, blob, named",
    [
        ("lacosamide", LACOSAMIDE, True),
        ("potassium chloride", LACOSAMIDE, False),
        ("sodium chloride", LACOSAMIDE, False),
        ("mannitol", LACOSAMIDE, False),
        ("lactose", LACOSAMIDE, False),
        ("glycerin", LACOSAMIDE, False),
        ("sodium chloride", "Fluconazole Fluconazole " * 2 + "SODIUM CHLORIDE", False),
        ("mannitol", "Osmitrol Mannitol MANNITOL MANNITOL WATER", True),
        ("lanoxin", "LANOXIN digoxin STARCH, CORN DIGOXIN DIGOXIN TABLET", True),
        ("digoxin", "LANOXIN digoxin STARCH, CORN DIGOXIN DIGOXIN TABLET", True),
        (
            "potassium chloride",
            "KLOR-CON M potassium chloride POTASSIUM CHLORIDE POTASSIUM CATION TALC",
            True,
        ),
        (
            "calcium gluconate",
            "X CALCIUM GLUCONATE MONOHYDRATE CALCIUM CATION HYDROCHLORIC ACID",
            True,
        ),
        ("heparin", "Bebulin COAGULATION FACTOR IX HUMAN SODIUM CHLORIDE HEPARIN", 0),
        ("heparin", "Hep-Lock HEPARIN SODIUM HEPARIN WATER", True),
        (
            "clopidogrel",
            "Plavix clopidogrel bisulfate CLOPIDOGREL BISULFATE CLOPIDOGREL MANNITOL",
            True,
        ),
        (
            "amoxicillin clavulanate",
            "Amoxicillin and Clavulanate Potassium AMOXICILLIN AMOXICILLIN ANHYDROUS",
            True,
        ),
    ],
)
def test_a_label_is_named_by_active_ingredients_only(name, blob, named):
    assert _g7_names(_unnamed(blob), name) is bool(named)


@pytest.mark.unit
def test_openfda_names_need_the_words_of_a_salt_together():
    losartan = _raw("X", "LOSARTAN POTASSIUM")
    losartan["openfda"]["substance_name"] = ["LOSARTAN POTASSIUM", "ZINC CHLORIDE"]
    assert not _g7_names(losartan, "potassium chloride")
    assert _g7_names(losartan, "losartan potassium")
    both = _raw("Y", "POTASSIUM CHLORIDE AND SODIUM CHLORIDE")
    assert _g7_names(both, "sodium chloride and potassium chloride")
    assert not _g7_names(losartan, "losartan and hydrochlorothiazide")


@pytest.mark.unit
def test_products_with_the_name_as_inactive_ingredient_are_left_out_and_counted():
    klor = _raw("Klor-Con", "POTASSIUM CHLORIDE", dosage="The maximum dose is 40 mEq.")
    lacosamide = _unnamed(LACOSAMIDE, dosage="The maximum dose is 200 mg twice daily.")
    out = _search("potassium chloride", "maximum dose", klor, lacosamide)
    assert [p["product"] for p in out["passages"]] == ["Klor-Con"]
    assert out["label_counts"]["left_out"] == 1
    assert "1 label was read and left out" in out["note"]
    out = _search("potassium chloride", "maximum dose", lacosamide)
    assert out["status"] == "no_match" and "left out" in out["note"]


@pytest.mark.unit
def test_the_ingredient_list_is_searched_apart_from_the_names():
    """openFDA counts every product with the salt in it, thousands for each."""
    urls = []

    def answer(url):
        urls.append(url)
        return NOT_FOUND

    _search("potassium chloride", "dose", answer=answer)
    blob = [u for u in urls if "spl_product_data_elements" in u]
    assert len(blob) == 1 and "NOT+_exists_:openfda.generic_name" in blob[0]
    assert "openfda.brand_name" not in blob[0]


@pytest.mark.unit
def test_a_combination_is_not_found_in_the_inactive_ingredients():
    """The section tools look a combination up with the same rule."""
    name = "potassium chloride/mannitol"
    half = {"potassium chloride": {"results": [_label("K", "POTASSIUM CHLORIDE")]}}
    only_inactive = {"results": [_unnamed(LACOSAMIDE, dosage="200 mg")]}
    out = _ask_sections(name, half, combination=only_inactive)
    assert out["name_resolution"]["rule"] == "separate_drugs"
    assert "No label is named 'mannitol'" in out["note"]
