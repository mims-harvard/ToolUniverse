"""A DHS country filter must not answer with a different country's survey.

The DHS Program has its own two-letter country codes, and 16 of its 92 survey
countries have a DHS code that is not their ISO alpha-2 code. Two of those
collide with another DHS country:

    DHS 'NI' = Niger        ISO-2 'NI' = Nicaragua  (DHS code 'NC')
    DHS 'MD' = Madagascar   ISO-2 'MD' = Moldova    (DHS code 'MB')

The parameter was described as an "ISO2-like DHS country code" with examples
('EG', 'KE') where the two happen to coincide. Measured live on 2026-12-29:

    country_code='NI' -> status success, [Niger 1992 7, Niger 1998 7.2, ...]
    country_code='MD' -> status success, [Madagascar 1992 6.1, ...]
    country_code='IN' -> "No DHS data for indicator ... in country 'IN'."

so asking for Nicaragua or Moldova with the ISO code returned another
country's fertility series as a success, and asking for India with 'IN'
(DHS codes it 'IA') looked like an absence of data.
"""

import json
from pathlib import Path

import pytest

from tooluniverse import dhs_program_tool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parent.parent.parent / "src/tooluniverse/data/dhs_program_tools.json"
)

COUNTRIES = [
    {
        "DHS_CountryCode": "NI",
        "CountryName": "Niger",
        "ISO2_CountryCode": "NE",
        "ISO3_CountryCode": "NER",
    },
    {
        "DHS_CountryCode": "NC",
        "CountryName": "Nicaragua",
        "ISO2_CountryCode": "NI",
        "ISO3_CountryCode": "NIC",
    },
    {
        "DHS_CountryCode": "MD",
        "CountryName": "Madagascar",
        "ISO2_CountryCode": "MG",
        "ISO3_CountryCode": "MDG",
    },
    {
        "DHS_CountryCode": "MB",
        "CountryName": "Moldova",
        "ISO2_CountryCode": "MD",
        "ISO3_CountryCode": "MDA",
    },
    {
        "DHS_CountryCode": "IA",
        "CountryName": "India",
        "ISO2_CountryCode": "IN",
        "ISO3_CountryCode": "IND",
    },
    {
        "DHS_CountryCode": "EG",
        "CountryName": "Egypt",
        "ISO2_CountryCode": "EG",
        "ISO3_CountryCode": "EGY",
    },
]


class _Response:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise AssertionError(f"unexpected status {self.status_code}")


def _reset_catalogue():
    """A fresh country catalogue per test: it is cached on the class.

    getattr so the assertions, not this helper, are what fails on a tree where
    the wrapper does not resolve country codes at all.
    """
    catalogue = getattr(dhs_program_tool, "_CountryCatalogue", None)
    if catalogue is not None:
        dhs_program_tool.DHSProgramTool._countries = catalogue()


def _tool(monkeypatch, rows=COUNTRIES, data_rows=None):
    """Answer /countries from `rows` and record the countryIds actually sent."""
    seen = {}

    def fake_get(url, params=None, timeout=None):
        if url.endswith("/countries"):
            return _Response({"Data": list(rows), "RecordCount": len(rows)})
        seen["params"] = params
        rows_out = (
            data_rows
            if data_rows is not None
            else [
                {
                    "CountryName": "Recorded",
                    "SurveyYearLabel": "2000",
                    "Value": 1.0,
                }
            ]
        )
        return _Response({"Data": rows_out, "RecordCount": len(rows_out)})

    monkeypatch.setattr(dhs_program_tool.requests, "get", fake_get)
    _reset_catalogue()
    configs = json.loads(CONFIG_PATH.read_text())
    config = next(c for c in configs if c["name"] == "DHSProgram_get_data")
    return dhs_program_tool.DHSProgramTool(config), seen


def _run(monkeypatch, country, **kwargs):
    tool, seen = _tool(monkeypatch, **kwargs)
    result = tool.run(
        {
            "operation": "get_data",
            "indicator_id": "FE_FRTR_W_TFR",
            "country_code": country,
        }
    )
    return result, seen


@pytest.mark.parametrize("code", ["NI", "MD"])
def test_a_code_that_means_two_countries_is_refused(monkeypatch, code):
    """A value that is one country's DHS code and another's ISO code is refused."""
    result, seen = _run(monkeypatch, code)
    assert result["status"] == "error"
    assert result["parameter"] == "country_code"
    assert "ambiguous" in result["error"]
    assert "params" not in seen, "no country's data should be returned for either"


def test_both_countries_behind_an_ambiguous_code_are_named(monkeypatch):
    """The error names both countries and the unambiguous way to ask for each."""
    result, _ = _run(monkeypatch, "NI")
    assert "Niger" in result["error"] and "Nicaragua" in result["error"]
    assert "NER" in result["error"] and "NIC" in result["error"]


@pytest.mark.parametrize(
    "given,expected",
    [
        ("NC", "NC"),
        ("MB", "MB"),
        ("EG", "EG"),
        ("IN", "IA"),
        ("IND", "IA"),
        ("India", "IA"),
        ("Nicaragua", "NC"),
        ("NIC", "NC"),
        ("Moldova", "MB"),
        ("MDA", "MB"),
    ],
)
def test_an_iso_code_or_a_name_reaches_the_right_dhs_country(
    monkeypatch, given, expected
):
    """An ISO alpha-2/alpha-3 code or a country name reaches the DHS code for it."""
    result, seen = _run(monkeypatch, given)
    assert result["status"] == "success"
    assert seen["params"]["countryIds"] == expected
    assert result["metadata"]["country_code"] == expected


def test_the_answer_says_which_country_the_rows_are_for(monkeypatch):
    """The answer names the resolved country and what the caller typed."""
    result, _ = _run(monkeypatch, "IND")
    assert result["metadata"]["country"] == "India"
    assert result["metadata"]["country_code_as_given"] == "IND"


def test_a_value_that_is_no_dhs_country_is_not_an_absence_of_data(monkeypatch):
    """A value DHS has never surveyed is distinguishable from "no data"."""
    result, seen = _run(monkeypatch, "Zzzland")
    assert result["status"] == "error"
    assert result["parameter"] == "country_code"
    assert "not one of the" in result["error"]
    assert "params" not in seen


def test_a_surveyed_country_without_this_indicator_says_so(monkeypatch):
    """A real DHS country with no rows for the indicator says that, by name."""
    result, _ = _run(monkeypatch, "EG", data_rows=[])
    assert result["status"] == "error"
    assert "Egypt" in result["error"]
    assert "country is one DHS has surveyed" in result["error"]


def test_an_unreachable_country_list_does_not_refuse_the_request(monkeypatch):
    """If the country list cannot be fetched the value is sent unchanged."""
    seen = {}

    def fake_get(url, params=None, timeout=None):
        if url.endswith("/countries"):
            raise dhs_program_tool.requests.exceptions.ConnectionError("down")
        seen["params"] = params
        return _Response({"Data": [{"CountryName": "Egypt"}], "RecordCount": 1})

    monkeypatch.setattr(dhs_program_tool.requests, "get", fake_get)
    _reset_catalogue()
    configs = json.loads(CONFIG_PATH.read_text())
    config = next(c for c in configs if c["name"] == "DHSProgram_get_data")
    tool = dhs_program_tool.DHSProgramTool(config)
    result = tool.run(
        {"operation": "get_data", "indicator_id": "FE_FRTR_W_TFR", "country_code": "eg"}
    )
    assert result["status"] == "success"
    assert seen["params"]["countryIds"] == "EG"
