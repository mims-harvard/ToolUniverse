"""Live smoke test for the WHO/Europe Data Warehouse tools (needs network)."""

import pytest

from tooluniverse import ToolUniverse

pytestmark = [pytest.mark.integration, pytest.mark.network]


@pytest.fixture(scope="module")
def tu():
    universe = ToolUniverse()
    universe.load_tools(
        include_tools=[
            "WHOEurope_list_datasets",
            "WHOEurope_search_measures",
            "WHOEurope_get_measure_metadata",
            "WHOEurope_get_measure_data",
            "WHOEurope_list_countries",
        ]
    )
    return universe


def _run(tu, name, **arguments):
    result = tu.run({"name": f"WHOEurope_{name}", "arguments": arguments})
    assert result["status"] == "success", result
    return result


def test_from_a_question_to_a_value(tu):
    """How many deaths from stroke did Kyrgyzstan register in 2023?"""
    assert "HFAMDB" in [d["code"] for d in _run(tu, "list_datasets")["data"]]
    found = _run(
        tu,
        "search_measures",
        query="cerebrovascular diseases number of deaths",
        data_set="HFAMDB",
    )
    assert "HFAMDB_136" in [m["code"] for m in found["data"]]

    described = _run(tu, "get_measure_metadata", measure_code="HFAMDB_136")
    assert described["data"]["unit"] == "number of deaths"
    assert "KGZ" in [c["code"] for c in described["data"]["countries_with_data"]]

    values = _run(
        tu,
        "get_measure_data",
        measure_code="HFAMDB_136",
        countries="KGZ",
        years=2023,
    )
    by_sex = {row["sex"]: row["value"] for row in values["data"]}
    assert by_sex["ALL"] == by_sex["MALE"] + by_sex["FEMALE"]
    assert 2500 < by_sex["ALL"] < 4500  # 3,523 on 2026-12-20; WHO may revise it
    assert values["metadata"]["caveats"][0]["added_by"] == "tool"
    assert values["metadata"]["source"]["api_version"]


def test_a_group_and_a_gap(tu):
    """Turkmenistan has reported no deaths since 2015."""
    members = _run(tu, "list_countries", group="CARINFONET")["data"]["countries"]
    assert [c["code"] for c in members] == ["KAZ", "KGZ", "TJK", "TKM", "UZB"]
    result = _run(
        tu,
        "get_measure_data",
        measure_code="HFAMDB_98",
        countries=["CARINFONET"],
        years="2016-2019",
        sex="ALL",
        limit=3,
    )
    metadata = result["metadata"]
    assert len(result["data"]) == 3 < metadata["total_available"]
    assert metadata["truncated"] is True
    assert "TKM" in [c["code"] for c in metadata["countries_without_data"]]


def test_measures_that_the_filter_does_not_fit(tu):
    """A measure with no country dimension, and a code that does not exist."""
    result = _run(tu, "get_measure_data", measure_code="H2020_21", countries="KAZ")
    assert result["data"] == []
    assert "no country dimension" in result["metadata"]["note"]
    unknown = tu.run(
        {
            "name": "WHOEurope_get_measure_data",
            "arguments": {"measure_code": "HFA_99999", "countries": "KAZ"},
        }
    )
    assert unknown["status"] == "error"
    assert "no measure HFA_99999" in unknown["error"]


def test_a_regional_average_and_a_survey_non_answer(tu):
    """The Region's own average on request, and Albania outside a survey."""
    result = _run(
        tu,
        "get_measure_data",
        measure_code="HFAMDB_113",
        countries="WHO_EURO",
        years=2019,
        sex="ALL",
        include_group_averages=True,
    )
    first = result["data"][0]
    assert (first["country"], first["country_group"]) == (None, "WHO_EURO")
    assert 500 < first["value"] < 800  # 656.18 on 2026-12-21; WHO may revise it
    survey = _run(
        tu, "get_measure_data", measure_code="CAHB_SURVEY_30", countries="ALB"
    )
    assert survey["data"][0]["answer"] == "Did not participate in survey"
    assert [c["code"] for c in survey["metadata"]["countries_without_data"]] == ["ALB"]
