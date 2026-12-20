"""WHO/Europe Data Warehouse tools: data sets, measure search, metadata, values
and countries. HTTP is faked with answers recorded on 2026-12-20 and trimmed
(tests/fixtures/who_europe/README.md)."""

import json
from pathlib import Path

import jsonschema
import pytest
import requests

from tooluniverse import who_europe_tool as W

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "who_europe"
CONFIGS = {
    c["name"]: c
    for c in json.loads(
        (ROOT / "src" / "tooluniverse" / "data" / "who_europe_tools.json").read_text(
            encoding="utf-8"
        )
    )
}
OUTPUT = "data,data_sets,metadata"
DESCRIBE = "metadata,notes,data_sets,dimensions,classifications"


def _load(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class _Response:
    def __init__(self, body, status, url):
        self.body, self.status_code, self.url = body, status, url
        self.headers, self.text = {}, ""

    def json(self):
        if isinstance(self.body, Exception):
            raise self.body
        return self.body


@pytest.fixture
def http(monkeypatch):
    """Serve recorded answers by path, output and filter; 404 for the rest."""
    routes = {
        ("/version", None, None): (_load("version.json"), 200),
        ("/data_sets", None, None): (_load("data_sets.json"), 200),
        ("/data_sets/HFAMDB", None, None): (_load("data_set_HFAMDB.json"), 200),
        ("/measures", None, None): (_load("measures.json"), 200),
        ("/countries", None, None): (_load("countries.json"), 200),
        ("/country_groups", None, None): (_load("country_groups.json"), 200),
        ("/country_groups/CARINFONET", None, None): (
            _load("country_group_CARINFONET.json"),
            200,
        ),
    }
    calls = []

    def fake(method, url, params=None, timeout=None, **_):
        assert method == "GET" and timeout
        params = params or {}
        path = url.replace(W.WHO_EUROPE_BASE_URL, "")
        key = (path, params.get("output"), params.get("filter"))
        calls.append(key)
        answer = routes.get(key, (_load("error_404_measure.json"), 404))
        if isinstance(answer, Exception):
            raise answer
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return _Response(*answer, f"{url}?{query}" if query else url)

    monkeypatch.setattr(W.requests, "request", fake)
    monkeypatch.setattr("tooluniverse.http_utils.time.sleep", lambda _: None)
    monkeypatch.setattr(W, "_CATALOGUE_CACHE", {})

    def route(path, body, status=200, output=None, filter=None):
        routes[(path, output, filter)] = (
            body if isinstance(body, requests.RequestException) else (body, status)
        )

    route.calls = calls
    return route


def _run(name, **arguments):
    """Run a tool, and hold the payload to the return_schema it ships."""
    config = CONFIGS[f"WHOEurope_{name}"]
    result = W.WHOEuropeTool(config).run(arguments)
    payload = (
        result["data"] if result["status"] == "success" else {"error": result["error"]}
    )
    jsonschema.validate(payload, config["return_schema"])
    return result


def _error(name, **arguments):
    result = _run(name, **arguments)
    assert set(result) == {"status", "error"} and result["status"] == "error"
    return result["error"]


def _serve_stroke_deaths(http, filter="COUNTRY:KGZ;YEAR:2023"):
    http(
        "/measures/HFAMDB_136",
        _load("data_HFAMDB_136_KGZ_2023.json"),
        output=OUTPUT,
        filter=filter,
    )


# -- configuration ------------------------------------------------------------


def test_every_tool_names_its_operation():
    assert len(CONFIGS) == 5
    for name, config in CONFIGS.items():
        assert config["type"] == "WHOEuropeTool"
        assert name == f"WHOEurope_{config['fields']['operation']}"
        assert len(name) <= 45
        assert config["test_examples"]
        for example in config["test_examples"]:
            jsonschema.validate(example, config["parameter"])


def test_unknown_operation_is_an_error():
    tool = W.WHOEuropeTool({"name": "x", "fields": {"operation": "nope"}})
    assert tool.run({}) == {"status": "error", "error": "Unknown operation: nope"}


# -- data sets ----------------------------------------------------------------


def test_list_datasets_gives_codes_and_update_dates(http):
    result = _run("list_datasets")
    rows = {r["code"]: r for r in result["data"]}
    assert rows["HFAMDB"]["name"] == "European mortality database"
    assert rows["HFAMDB"]["data_updated_on"].startswith("2026-10-23")
    assert rows["ENHIS"]["data_updated_on"] is None
    source = result["metadata"]["source"]
    assert source["url"] == "https://dw.euro.who.int/api/v5/data_sets"
    assert source["api_version"] == "5.0.0.76"
    assert source["retrieved_at"].endswith("Z")
    assert all(url.startswith("https://www.who.int/") for url in source["terms"])


def test_catalogue_is_fetched_once_and_again_after_an_hour(http, monkeypatch):
    _run("list_datasets")
    _run("list_datasets")
    assert http.calls.count(("/data_sets", None, None)) == 1
    monkeypatch.setattr(W, "CATALOGUE_TTL_S", 0)
    _run("list_datasets")
    assert http.calls.count(("/data_sets", None, None)) == 2


def test_a_failing_version_endpoint_does_not_lose_the_answer(http):
    http("/version", None, 500)
    result = _run("list_datasets")
    assert result["status"] == "success"
    assert result["metadata"]["source"]["api_version"] is None


def test_a_failing_version_endpoint_is_asked_once_per_hour(http, monkeypatch):
    http("/version", None, 500)
    _run("list_datasets")
    asked = http.calls.count(("/version", None, None))  # one lookup, with retries
    _run("list_datasets")
    _run("search_measures", query="deaths")
    assert http.calls.count(("/version", None, None)) == asked
    monkeypatch.setattr(W, "CATALOGUE_TTL_S", 0)
    _run("list_datasets")
    assert http.calls.count(("/version", None, None)) == 2 * asked


# -- search -------------------------------------------------------------------


@pytest.mark.parametrize("spelling", ["ischaemic", "ischemic", "Ischaemic"])
def test_british_and_american_spelling_find_the_same(http, spelling):
    result = _run("search_measures", query=f"{spelling} heart disease")
    assert {r["code"] for r in result["data"]} == {"HFA_107", "HFA_110", "HFAMDB_427"}
    assert result["metadata"]["match_mode"] == "all_words"


def test_spelling_variants_fold_to_one_word():
    for british, american in [
        ("haemorrhage", "hemorrhage"),
        ("oesophagus", "esophagus"),
        ("tumours", "tumors"),
        ("behaviour", "behavior"),
        ("standardised", "standardized"),
        ("hospitalisation", "hospitalization"),
    ]:
        assert W._words(british) == W._words(american)


def test_search_stays_in_one_data_set(http):
    result = _run("search_measures", query="deaths all causes", data_set="hfamdb")
    assert result["data"][0]["code"] == "HFAMDB_98"
    assert result["metadata"]["data_set"] == "HFAMDB"
    assert ("/measures", None, None) not in http.calls


def test_search_by_code_returns_that_measure_only(http):
    result = _run("search_measures", query="hfa_544")
    assert [r["code"] for r in result["data"]] == ["HFA_544"]
    assert result["metadata"]["match_mode"] == "code"


def test_a_code_is_never_matched_to_a_lookalike(http):
    # 'hfa' starts 'hfamdb', so word matching would offer other codes.
    result = _run("search_measures", query="HFA_544", data_set="HFAMDB")
    assert result["data"] == []
    assert "HFA_544 is not a measure of data set HFAMDB" in result["metadata"]["note"]
    result = _run("search_measures", query="HFAMDB_99999")
    assert result["data"] == []
    assert "No measure has the code HFAMDB_99999" in result["metadata"]["note"]


def test_partial_matches_are_labelled(http):
    result = _run("search_measures", query="autopsy zebra")
    assert {r["code"] for r in result["data"]} == {"HFA_544", "HFA_545"}
    assert result["metadata"]["match_mode"] == "some_words"
    assert "every word" in result["metadata"]["note"]


def test_complete_matches_rank_by_short_name_then_length():
    def measure(code, short, full):
        return {"code": code, "short_name": short, "full_name": full}

    measures = [
        measure("A_1", "Hospital beds", "Deaths, hospital"),
        measure("A_2", "Deaths in hospital", "Deaths in hospital, all causes"),
        measure("A_3", "Deaths in hospital", "Deaths in hospital, by sex"),
    ]
    ranked, mode = W._rank_measures("deaths hospital", measures)
    # Both words in the short name first, then the shorter full name.
    assert [m["code"] for m in ranked] == ["A_3", "A_2", "A_1"]
    assert mode == "all_words"


def test_stopwords_do_not_have_to_match():
    stay = {"code": "A_1", "short_name": "Stay", "full_name": "Hospital stay, days"}
    assert W._rank_measures("stay in the hospital", [stay]) == ([stay], "all_words")


def test_search_reports_what_the_limit_left_out(http):
    result = _run("search_measures", query="deaths", limit=2)
    metadata = result["metadata"]
    assert metadata["count"] == len(result["data"]) == 2
    assert metadata["total_available"] > 2
    assert metadata["truncated"] is True
    assert metadata["next_offset"] == 2
    assert f"2 of {metadata['total_available']}" in metadata["truncation_note"]
    rest = _run("search_measures", query="deaths", limit=100, offset=2)
    assert len(rest["data"]) == metadata["total_available"] - 2
    assert not {r["code"] for r in rest["data"]} & {r["code"] for r in result["data"]}


def test_the_last_page_does_not_call_rows_missing(http):
    total = _run("search_measures", query="deaths", limit=2)["metadata"]
    total = total["total_available"]
    last = _run("search_measures", query="deaths", limit=100, offset=2)["metadata"]
    assert last["next_offset"] is None  # present, so a paging loop can stop
    assert f"records 3 to {total} of {total}" in last["truncation_note"]
    assert "last page" in last["truncation_note"]
    assert "missing" not in last["truncation_note"]
    assert "Continue" not in last["truncation_note"]
    past = _run("search_measures", query="deaths", offset=500)["metadata"]
    assert past["count"] == 0 and past["next_offset"] is None
    assert "past the last" in past["truncation_note"]
    assert "Continue" not in past["truncation_note"]


def test_search_without_a_match_is_an_explained_success(http):
    result = _run("search_measures", query="zebra")
    assert result["data"] == []
    assert result["metadata"]["truncated"] is False
    assert "No measure matches" in result["metadata"]["note"]


def test_search_arguments_are_checked(http):
    assert "query is required" in _error("search_measures", query=" ")
    assert "limit must be" in _error("search_measures", query="deaths", limit=0)
    assert "limit must be" in _error("search_measures", query="deaths", limit=True)
    message = _error("search_measures", query="deaths", data_set="NOPE")
    assert "NOPE" in message and "HFAMDB" in message


# -- metadata -----------------------------------------------------------------


def test_metadata_gives_unit_notes_countries_and_years(http):
    body = _load("meta_HFA_541.json")
    http("/measures/HFA_541", body, output=DESCRIBE)
    result = _run("get_measure_metadata", measure_code="HFA_541")
    data = result["data"]
    assert data["unit"] == "number of days"
    assert data["data_sets"][0]["code"] == "HFA"
    codes = [c["code"] for c in data["countries_with_data"]]
    assert "UZB" in codes and "ALB" not in codes  # present: false upstream
    assert (data["first_year"], data["last_year"]) == (1960, 2025)
    assert "fewer years" in data["years_note"]
    assert "WHO_EURO" in data["country_groups_with_averages"]
    assert data["notes"][0].startswith("Average length of stay")
    assert "<br" not in json.dumps(data)
    assert {n["country"] for n in data["country_notes"]} >= {"ARM"}
    assert "caveats" not in result["metadata"]


def test_notes_lose_their_html():
    html = "<p>Rates <b>per 100&nbsp;000</b> &amp; counts</p><p>Second</p>"
    assert W._plain_text(html) == "Rates per 100 000 & counts\nSecond"


def test_metadata_of_a_mortality_measure_carries_the_caveat(http):
    http("/measures/HFAMDB_113", _load("meta_HFAMDB_113.json"), output=DESCRIBE)
    result = _run("get_measure_metadata", measure_code="hfamdb_113")
    caveat = result["metadata"]["caveats"][0]
    assert caveat["added_by"] == "tool"
    # The quotation is WHO/Europe's own sentence, word for word.
    assert caveat["caveat"] in result["data"]["notes"][0]
    sex = next(d for d in result["data"]["dimensions"] if d["code"] == "SEX")
    assert {v["code"] for v in sex["values_with_data"]} == {"FEMALE", "MALE", "ALL"}


# -- values -------------------------------------------------------------------


def test_values_are_tidy_rows_and_filtered_on_the_server(http):
    _serve_stroke_deaths(http)
    result = _run(
        "get_measure_data", measure_code="HFAMDB_136", countries="KGZ", years=2023
    )
    assert [(r["sex"], r["value"]) for r in result["data"]] == [
        ("ALL", 3523.0),
        ("FEMALE", 1580.0),
        ("MALE", 1943.0),
    ]
    row = result["data"][0]
    assert row["country_name"] == "Kyrgyzstan" and row["year"] == 2023
    assert row["display"] == "3523"
    assert row["other_dimensions"] == {"AGE_GRP_LIST": "TOTAL"}
    metadata = result["metadata"]
    assert metadata["measure"]["unit"] == "number of deaths"
    assert metadata["countries_without_data"] == []
    assert metadata["years_with_data"] == {"KGZ": ["2023"]}
    assert metadata["total_available"] == 3 and metadata["truncated"] is False
    assert metadata["caveats"][0]["added_by"] == "tool"
    assert "filter=COUNTRY:KGZ;YEAR:2023" in metadata["source"]["url"]
    assert "name_resolutions" not in metadata


def test_a_requested_country_without_rows_is_listed(http):
    http(
        "/measures/HFA_541",
        _load("data_HFA_541_UZB_USA_2024.json"),
        output=OUTPUT,
        filter="COUNTRY:UZB,USA;YEAR:2024",
    )
    result = _run(
        "get_measure_data",
        measure_code="HFA_541",
        countries=["UZB", "USA"],
        years="2024",
    )
    assert [(r["country"], r["value"]) for r in result["data"]] == [("UZB", 5.4)]
    assert result["metadata"]["countries_without_data"] == [
        {"code": "USA", "name": "USA"}
    ]
    assert "caveats" not in result["metadata"]


def test_a_group_code_stands_for_its_members(http):
    http(
        "/measures/HFAMDB_98",
        _load("data_HFAMDB_98_CARINFONET_2022-2024_ALL.json"),
        output=OUTPUT,
        filter="COUNTRY:KAZ,KGZ,TJK,TKM,UZB;YEAR:2022-2024;SEX:ALL",
    )
    result = _run(
        "get_measure_data",
        measure_code="HFAMDB_98",
        countries="CARINFONET",
        years="2022-2024",
        sex="ALL",
        limit=2,
    )
    metadata = result["metadata"]
    assert metadata["group_members"] == {
        "CARINFONET": ["KAZ", "KGZ", "TJK", "TKM", "UZB"]
    }
    assert [c["code"] for c in metadata["countries_without_data"]] == ["TKM"]
    assert metadata["years_with_data"]["TJK"] == ["2022"]
    # The gap and the years are those of all matching rows, not of this page.
    assert metadata["count"] == 2 and metadata["truncated"] is True
    assert metadata["total_available"] > 2
    assert "miss whole countries" in metadata["truncation_note"]
    total = metadata["total_available"]
    last = _run(
        "get_measure_data",
        measure_code="HFAMDB_98",
        countries="CARINFONET",
        years="2022-2024",
        sex="ALL",
        offset=total - 1,
    )["metadata"]
    assert last["count"] == 1 and last["next_offset"] is None
    assert "last page" in last["truncation_note"]


def _serve_death_rates_2019(http):
    """HFAMDB_113 in 2019: 3 country rows and the averages of 2 groups."""
    body = _load("data_HFAMDB_113_2019_ALL.json")
    http("/measures/HFAMDB_113", body, output=OUTPUT, filter="YEAR:2019;SEX:ALL")
    # A COUNTRY filter leaves the rows for groups out (checked live).
    countries = [f for f in body["data"] if f["dimensions"]["COUNTRY"]]
    http(
        "/measures/HFAMDB_113",
        {**body, "data": countries},
        output=OUTPUT,
        filter="COUNTRY:KAZ,KGZ,TJK,TKM,UZB;YEAR:2019;SEX:ALL",
    )


def test_group_averages_are_left_out_and_counted(http):
    _serve_death_rates_2019(http)
    result = _run(
        "get_measure_data", measure_code="HFAMDB_113", years=[2019], sex="ALL"
    )
    assert [r["country"] for r in result["data"]] == ["KAZ", "KGZ", "UZB"]
    metadata = result["metadata"]
    assert metadata["group_average_rows_omitted"] == 2
    assert "include_group_averages=true" in metadata["note"]
    assert "AVG_PW" in metadata["note"]
    assert "repeat" not in metadata["note"]  # the countries alone do not give them
    assert "countries_without_data" not in metadata


def test_group_averages_on_request(http):
    _serve_death_rates_2019(http)
    asked = {"measure_code": "HFAMDB_113", "years": 2019, "sex": "ALL"}
    result = _run("get_measure_data", include_group_averages=True, **asked)
    rows = [(r["country"], r["country_group"], r["value"]) for r in result["data"]]
    assert rows[:2] == [(None, "CARINFONET", 888.3), (None, "WHO_EURO", 656.18)]
    assert [r[0] for r in rows[2:]] == ["KAZ", "KGZ", "UZB"]
    assert "group_average_rows_omitted" not in result["metadata"]
    assert "AVG_PW" in result["metadata"]["note"]
    # A group named in countries gives its members and, on request, its average.
    result = _run(
        "get_measure_data",
        countries="CARINFONET",
        include_group_averages=True,
        **asked,
    )
    rows = [(r["country"], r["country_group"]) for r in result["data"]]
    assert rows == [(None, "CARINFONET"), ("KAZ", None), ("KGZ", None), ("UZB", None)]
    assert "filter=YEAR:2019;SEX:ALL" in result["metadata"]["group_averages_url"]
    assert "include_group_averages must be" in _error(
        "get_measure_data", include_group_averages="yes", **asked
    )


def test_survey_non_answers_count_as_no_data(http):
    """Albania did not take part; the API still sends a row with the value 1."""
    survey = _load("data_CAHB_SURVEY_30_ALB_KAZ.json")
    dimensions = _load("dimensions_CAHB_SURVEY_30.json")
    http("/measures/CAHB_SURVEY_30", survey, output=OUTPUT, filter="COUNTRY:ALB,KAZ")
    http("/measures/CAHB_SURVEY_30", dimensions, output="dimensions")
    result = _run(
        "get_measure_data", measure_code="CAHB_SURVEY_30", countries=["ALB", "KAZ"]
    )
    rows = [(r["country"], r["value"], r["answer"]) for r in result["data"]]
    assert rows == [
        ("ALB", 1.0, "Did not participate in survey"),
        ("KAZ", 1.0, "Yes"),
    ]
    assert result["data"][0]["other_dimensions"] == {"YES_NO": "DNP"}
    metadata = result["metadata"]
    assert metadata["countries_without_data"] == [
        {"code": "ALB", "name": "Albania", "answer": "Did not participate in survey"}
    ]
    assert metadata["years_with_data"] == {"KAZ": ["2016"]}
    assert "number of responses" in metadata["note"]
    described = {**dimensions, "metadata": survey["metadata"]}
    http("/measures/CAHB_SURVEY_30", described, output=DESCRIBE)
    result = _run("get_measure_metadata", measure_code="CAHB_SURVEY_30")
    assert "Did not participate in survey" in result["metadata"]["note"]


def _serve_group_only_measure(http):
    refused = _load("error_400_country.json")
    for wanted in ("COUNTRY:KAZ", "COUNTRY:KAZ;YEAR:2013"):
        http("/measures/H2020_21", refused, 400, output=OUTPUT, filter=wanted)
    http("/measures/H2020_21", _load("dimensions_H2020_21.json"), output="dimensions")
    http(
        "/measures/H2020_21",
        _load("data_H2020_21_2013.json"),
        output=OUTPUT,
        filter="YEAR:2013",
    )


def test_a_measure_without_a_country_dimension_says_so(http):
    _serve_group_only_measure(http)
    result = _run(
        "get_measure_data", measure_code="H2020_21", countries="KAZ", years=2013
    )
    assert result["data"] == []
    assert [c["code"] for c in result["metadata"]["countries_without_data"]] == ["KAZ"]
    assert "no country dimension" in result["metadata"]["note"]
    everyone = _run("get_measure_data", measure_code="H2020_21", years=2013)
    assert {r["country_group"] for r in everyone["data"]} == {"WHO_EURO"}
    assert all(r["country"] is None for r in everyone["data"])


def test_no_country_dimension_is_named_even_when_no_year_matches(http):
    """The API answers [] for a year without data (ENHIS_11 and 2019, live)."""
    _serve_group_only_measure(http)
    refused = _load("error_400_country.json")
    http(
        "/measures/H2020_21",
        refused,
        400,
        output=OUTPUT,
        filter="COUNTRY:KAZ;YEAR:2030",
    )
    empty = {**_load("data_H2020_21_2013.json"), "data": []}
    http("/measures/H2020_21", empty, output=OUTPUT, filter="YEAR:2030")
    result = _run(
        "get_measure_data", measure_code="H2020_21", countries="KAZ", years=2030
    )
    assert result["data"] == []
    assert "no country dimension" in result["metadata"]["note"]


def test_a_missing_sex_dimension_is_named(http):
    _serve_group_only_measure(http)
    refused = {"message": "Bad Request --- invalid attribute in filter string: SEX"}
    for sex in ("ALL", "MALE"):
        http(
            "/measures/H2020_21",
            refused,
            400,
            output=OUTPUT,
            filter=f"YEAR:2013;SEX:{sex}",
        )
    message = _error(
        "get_measure_data", measure_code="H2020_21", years=2013, sex="MALE"
    )
    assert "no sex dimension" in message
    result = _run("get_measure_data", measure_code="H2020_21", years=2013, sex="ALL")
    assert result["data"] and "sex was ignored" in result["metadata"]["note"]


def test_an_unknown_code_is_not_blamed_on_the_filter(http):
    """The API answers 400 'invalid attribute: COUNTRY' for an unknown code."""
    http(
        "/measures/HFA_99999",
        _load("error_400_country.json"),
        400,
        output=OUTPUT,
        filter="COUNTRY:KAZ",
    )
    message = _error("get_measure_data", measure_code="HFA_99999", countries="KAZ")
    assert "no measure HFA_99999" in message
    assert "WHOEurope_search_measures" in message
    assert "no measure HFA_99999" in _error(
        "get_measure_metadata", measure_code="HFA_99999"
    )


def test_other_bad_requests_keep_the_reason_of_the_api(http):
    body = {"error_code": 400, "message": "Bad Request --- invalid filter format"}
    http("/measures/HFA_541", body, 400, output=OUTPUT, filter="YEAR:2020")
    message = _error("get_measure_data", measure_code="HFA_541", years=2020)
    assert "HTTP 400" in message and "invalid filter format" in message


@pytest.mark.parametrize(
    "years,expected",
    [
        (2019, "2019"),
        ("2019", "2019"),
        ("2000-2019", "2000-2019"),
        ("2000\u20132019", "2000-2019"),
        ([1990, "2000-2005"], "1990,2000-2005"),
        ("1990, 2000-2005, 2003", "1990,2000-2005"),
        ("1900-2100", "1900-1999,2000-2099,2100"),  # the API allows 100 years
        (None, None),
        ([], None),
    ],
)
def test_years_become_the_filter_of_the_api(years, expected):
    assert W._year_filter(years) == expected


@pytest.mark.parametrize("years", ["last year", "2019-2000", [True], 19, "2000-"])
def test_unreadable_years_are_an_error(http, years):
    message = _error("get_measure_data", measure_code="HFA_541", years=years)
    assert "years" in message or "range" in message
    assert http.calls == []


def test_other_arguments_are_checked(http):
    assert "measure_code is required" in _error("get_measure_data")
    assert "sex must be one of" in _error(
        "get_measure_data", measure_code="HFA_541", sex="BOTH"
    )


# -- names --------------------------------------------------------------------


def _place(http, requested, groups_only=False):
    tool = W.WHOEuropeTool(CONFIGS["WHOEurope_get_measure_data"])
    resolutions = []
    place, is_group = tool._resolve_place(requested, resolutions, groups_only)
    return place["code"], is_group, resolutions


@pytest.mark.parametrize(
    "requested,code",
    [
        ("KAZ", "KAZ"),
        ("kaz", "KAZ"),
        ("Kazakhstan", "KAZ"),
        ("republic of uzbekistan", "UZB"),  # full name
        ("Czech Republic", "CZE"),
        ("BE-VLG", "BE-VLG"),
        ("CARINFONET", "CARINFONET"),
        ("Central Asia", "CENTRAL_ASIA"),
    ],
)
def test_exact_codes_and_names_are_silent(http, requested, code):
    assert _place(http, requested)[0] == code
    assert _place(http, requested)[2] == []


@pytest.mark.parametrize(
    "requested,code,how",
    [
        ("KZ", "KAZ", "two- or three-letter code"),
        ("XKX", "RS-XKX", "two- or three-letter code"),
        ("Turkey", "TUR", "alias"),
        ("EU", "EU_MEMBERS", "alias"),
        ("Russia", "RUS", "partial name"),
        ("Moldova", "MDA", "partial name"),
        ("England", "GB-ENG", "partial name"),
        ("Macedonia", "MKD", "partial name"),
    ],
)
def test_other_matches_are_disclosed(http, requested, code, how):
    found, _, resolutions = _place(http, requested)
    assert found == code
    (note,) = resolutions
    assert note["requested"] == requested and note["code"] == code
    assert note["match_type"] == how
    assert code in note["message"] and "Pass the code" in note["message"]


def test_the_two_records_called_serbia_are_disclosed(http):
    code, _, (note,) = _place(http, "Serbia")
    assert code == "SRB"
    assert note["other_candidates"] == ["Serbia (RS-SRB)"]


@pytest.mark.parametrize("requested", ["United", "Belg", "Slov", "Asia"])
def test_an_ambiguous_place_is_never_guessed(http, requested):
    message = _error("get_measure_data", measure_code="HFA_541", countries=requested)
    assert "matches" in message and "Give the code" in message


@pytest.mark.parametrize(
    "requested",
    ["Australia", "Oman", "Luxemburg", "ZZZ", "Kyr"],  # 3 letters
)
def test_an_unknown_place_is_an_error_not_a_lookalike(http, requested):
    message = _error("get_measure_data", measure_code="HFA_541", countries=requested)
    assert f"matches {requested!r}" in message
    assert ("Luxembourg (LUX)" in message) == (requested == "Luxemburg")


def test_a_country_matched_by_part_of_its_name_is_disclosed_with_the_values(http):
    _serve_stroke_deaths(http)
    result = _run(
        "get_measure_data", measure_code="HFAMDB_136", countries="Kyrgyz", years=2023
    )
    (note,) = result["metadata"]["name_resolutions"]
    assert (note["parameter"], note["code"]) == ("countries", "KGZ")


def test_a_measure_name_is_resolved_by_the_same_rules(http):
    _serve_stroke_deaths(http)
    asked = {"countries": "KGZ", "years": 2023}
    name = "Cerebrovascular diseases, number of deaths, by sex"
    exact = _run("get_measure_data", measure_code=name, **asked)
    assert exact["metadata"]["measure"]["code"] == "HFAMDB_136"
    assert "name_resolutions" not in exact["metadata"]
    for text in ("cerebrovascular deaths", "HFAMDB 136"):
        result = _run("get_measure_data", measure_code=text, **asked)
        (note,) = result["metadata"]["name_resolutions"]
        assert note["parameter"] == "measure_code" and note["code"] == "HFAMDB_136"
    message = _error("get_measure_data", measure_code="ischemic heart disease")
    assert "matches 3 measures" in message and "HFA_110" in message
    assert "No measure matches" in _error("get_measure_data", measure_code="zebra")


# -- countries ----------------------------------------------------------------


def test_list_countries_gives_countries_and_groups(http):
    result = _run("list_countries")
    kaz = next(c for c in result["data"]["countries"] if c["code"] == "KAZ")
    assert (kaz["iso3"], kaz["iso2"], kaz["name"]) == ("KAZ", "KZ", "Kazakhstan")
    assert "CARINFONET" in [g["code"] for g in result["data"]["groups"]]
    assert "WHO_EURO" in result["metadata"]["note"]


def test_list_countries_gives_the_members_of_a_group(http):
    result = _run("list_countries", group="carinfonet")
    assert result["data"]["group"]["code"] == "CARINFONET"
    assert [c["code"] for c in result["data"]["countries"]] == [
        "KAZ",
        "KGZ",
        "TJK",
        "TKM",
        "UZB",
    ]
    assert "No country group matches 'KAZ'" in _error("list_countries", group="KAZ")


# -- caveat -------------------------------------------------------------------


@pytest.mark.parametrize(
    "code,expected",
    [
        ("HFAMDB_98", True),  # number of deaths
        ("HFAMDB_113", True),  # death rate
        ("HFA_43", True),  # life expectancy
        ("HFAMDB_771", True),  # suicide
        ("HFAMDB_833", False),  # population, in the mortality database
        ("HFAMDB_851", False),  # version of the ICD used to code deaths
        ("HFA_544", False),  # autopsy rate for hospital deaths
        ("HFA_541", False),  # length of stay
        ("CAHB_SURVEY_30", False),  # legal duty to audit perinatal deaths
    ],
)
def test_the_caveat_goes_with_mortality_measures(code, expected):
    measure = next(m for m in _load("measures.json") if m["code"] == code)
    assert bool(W._caveats(measure)) is expected


def test_the_caveat_says_which_way_unregistered_deaths_push_a_value():
    measure = next(m for m in _load("measures.json") if m["code"] == "HFA_43")
    (caveat,) = W._caveats(measure)
    # Unregistered deaths push death rates down and life expectancy up.
    assert "life expectancy too high" in caveat["explanation"]
    assert "death rates too low" in caveat["explanation"]
    assert "modelled estimate" in caveat["explanation"]


# -- failures -----------------------------------------------------------------


def test_tls_failure_names_both_causes(http):
    http(
        "/data_sets",
        requests.exceptions.SSLError("CERTIFICATE_VERIFY_FAILED: self-signed"),
    )
    message = _error("list_datasets")
    assert "certifi" in message and "intermediate certificate" in message
    assert "does not turn verification off" in message
    assert "CERTIFICATE_VERIFY_FAILED" in message


def test_timeout_and_connection_failures_are_explained(http):
    http("/data_sets", requests.exceptions.ReadTimeout("slow"))
    message = _error("list_datasets")
    assert "did not answer within 30 s" in message
    assert "3 attempts" in message  # the wait was three timeouts, not one
    http("/data_sets", requests.exceptions.ConnectionError("refused"))
    assert "Could not connect" in _error("list_datasets")


def test_http_errors_and_bad_bodies_are_explained(http):
    http("/data_sets", {"message": "try again"}, 503)
    message = _error("list_datasets")
    assert "HTTP 503" in message and "try again" in message
    http("/data_sets", ValueError("no json"), 200)
    assert "other than JSON" in _error("list_datasets")
