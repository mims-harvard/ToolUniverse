"""Which applications are generics of the drug that was asked about.

Before: every ANDA holding the brand's first ingredient counted. Janumet
(metformin + sitagliptin) got the generics of metformin, Lipitor those of
Caduet, and semaglutide was "available" on one tentative approval.
"""

from tooluniverse.fda_orange_book_tool import FDAOrangeBookTool, _submission_summary


def _app(number, names, form="TABLET", route="ORAL", status="Prescription", **more):
    product = {
        "brand_name": more.pop("brand", number),
        "active_ingredients": [{"name": n} for n in names],
        "dosage_form": form,
        "route": route,
        "marketing_status": status,
        **more,
    }
    return {"application_number": number, "products": [product], "submissions": []}


def _tool(monkeypatch, *apps):
    tool = FDAOrangeBookTool({"name": "t", "parameter": {}})

    def get(params):
        words = params["search"].split('"')[1::2]
        hits = [a for a in apps if all(w.upper() in str(a).upper() for w in words)]
        page = hits[params["skip"] : params["skip"] + params["limit"]]
        return {"results": page, "meta": {"results": {"total": len(hits)}}}

    monkeypatch.setattr(tool, "_openfda_get", get)
    return tool


def _check(tool, **arguments):
    result = tool.run({"operation": "check_generic_availability", **arguments})
    assert result["status"] == "success", result
    return result["data"]


def _numbers(rows):
    return [row["application_number"] for row in rows]


def test_generics_of_a_combination_brand_hold_all_its_ingredients(monkeypatch):
    tool = _tool(
        monkeypatch,
        _app("NDA1", ["METFORMIN", "SITAGLIPTIN"], brand="JANUMET"),
        _app("ANDA2", ["METFORMIN"]),
        _app("ANDA3", ["METFORMIN", "SITAGLIPTIN"]),
    )
    assert _numbers(_check(tool, brand_name="Janumet")["generic_drugs"]) == ["ANDA3"]


def test_combinations_are_not_generics_of_the_single_drug(monkeypatch):
    tool = _tool(
        monkeypatch,
        _app("NDA1", ["ATORVASTATIN CALCIUM"], brand="LIPITOR"),
        _app("ANDA2", ["AMLODIPINE BESYLATE", "ATORVASTATIN CALCIUM"]),
        _app("ANDA3", ["ATORVASTATIN CALCIUM"]),
    )
    for asked in ({"brand_name": "Lipitor"}, {"generic_name": "atorvastatin"}):
        data = _check(tool, **asked)
        assert _numbers(data["generic_drugs"]) == ["ANDA3"]
        assert data["excluded_other_ingredients"] == 1


def test_another_dosage_form_is_listed_apart(monkeypatch):
    inhaler = {"form": "AEROSOL, METERED", "route": "INHALATION"}
    tool = _tool(
        monkeypatch,
        _app("NDA1", ["ALBUTEROL SULFATE"], brand="VENTOLIN HFA", **inhaler),
        _app("ANDA2", ["ALBUTEROL SULFATE"]),
        _app("ANDA3", ["ALBUTEROL SULFATE"], **inhaler),
    )
    data = _check(tool, brand_name="Ventolin HFA")
    assert _numbers(data["generic_drugs"]) == ["ANDA3"]
    assert _numbers(data["other_dosage_forms"]) == ["ANDA2"]


def test_tentative_and_discontinued_are_not_available(monkeypatch):
    tool = _tool(
        monkeypatch,
        _app("ANDA1", ["X"], status="None (Tentative Approval)"),
        _app("ANDA2", ["X"], status="Discontinued"),
    )
    data = _check(tool, generic_name="X")
    assert data["generics_available"] is False
    assert data["generic_count"] == 2
    assert data["tentative_generic_count"] == 1
    assert data["discontinued_generic_count"] == 1
    assert "No generic is on the market" in data["notes"][0]


def test_te_codes_cover_every_application_and_page(monkeypatch):
    apps = [_app(f"ANDA{i}", ["X"], te_code="AB2") for i in range(130)]
    tool = _tool(monkeypatch, *apps)
    data = tool.run({"operation": "get_te_code", "generic_name": "X"})["data"]
    assert data["applications_scanned"] == 130
    assert data["products_by_code"] == {"AB2": 130}
    assert data["count"] == 50 and data["has_more"] and data["next_offset"] == 50
    assert "also carry AB2" in data["te_codes"][0]["interpretation"]
    assert "extended-release" in data["te_code_guide"]["BC"]


def test_original_approval_is_the_earliest_approved_one():
    summary = _submission_summary(
        [
            {
                "submission_type": "ORIG",
                "submission_status": "TA",
                "submission_status_date": "20100101",
            },
            {
                "submission_type": "ORIG",
                "submission_status": "AP",
                "submission_status_date": "20120101",
            },
        ]
    )
    assert summary["original_approval_date"] == "20120101"
    assert summary["original_approval_status"] == "AP"
