"""The disease.sh descriptions promised a freshness the data does not have.

Measured 2026-12-28:

    /v3/covid-19/all                     updated 2026-12-28T14:27:48Z (today),
                                         cases 704,753,890
    /v3/covid-19/countries/USA           updated today, todayCases 0,
                                         todayDeaths 0
    /v3/covid-19/historical/all?lastdays=all
                                         1,143 days, first 1/22/20, LAST 3/9/23
    /v3/covid-19/historical/all?lastdays=30
                                         30 days, 2/8/23 to 3/9/23

So `updated` refreshes continuously while the counts are frozen: a caller
reading it sees today's date for a series that ended 2023-03-09. The three
descriptions said "Updated multiple times per day", promised "daily" cases and
deaths, and said lastdays=all "returns all available data from the start of the
pandemic" with no end named.

This is a content-currency defect, not an address one: disease.sh v3 is current
and the upstream JHU CSSE feed is what ended, so there is nothing newer to point
at -- only the claim to correct. The companion DiseaseSH_get_covid_historical
reads the same frozen series and carries the same note;
DiseaseSH_get_vaccine_coverage does not, because its timeline was measured
running to 7/21/25.

Offline: the shipped config JSON is read.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

LAST_DAY = "2023-03-09"


def _descriptions(filename):
    return {
        t["name"]: t["description"] for t in json.loads((DATA / filename).read_text())
    }


@pytest.fixture(scope="module")
def described():
    merged = _descriptions("diseasesh_tools.json")
    merged.update(_descriptions("disease_sh_ext_tools.json"))
    return merged


@pytest.mark.parametrize(
    "name",
    [
        "DiseaseSh_get_global_stats",
        "DiseaseSh_get_country_stats",
        "DiseaseSh_get_historical",
        "DiseaseSH_get_covid_historical",
    ],
)
def test_every_covid_count_tool_names_the_day_the_series_ends(described, name):
    text = described[name]
    assert LAST_DAY in text or "3/9/23" in text, name


@pytest.mark.parametrize(
    "name", ["DiseaseSh_get_global_stats", "DiseaseSh_get_country_stats"]
)
def test_the_refresh_timestamp_is_not_passed_off_as_the_data_date(described, name):
    text = described[name]
    assert "refresh timestamp" in text
    assert "not the date of the newest data" in text


def test_the_global_tool_no_longer_promises_a_daily_refresh(described):
    assert (
        "Updated multiple times per day" not in described["DiseaseSh_get_global_stats"]
    )


def test_the_country_tool_no_longer_promises_daily_counts(described):
    text = described["DiseaseSh_get_country_stats"]
    assert "total and daily cases" not in text
    assert "permanently 0" in text


def test_the_historical_tool_bounds_lastdays_all(described):
    text = described["DiseaseSh_get_historical"]
    assert "all available data from the start of the pandemic" not in text
    assert "1,143" in text


def test_the_vaccine_tool_is_left_alone(described):
    """Its timeline runs to 7/21/25, so the 2023 cutoff is not its limit."""
    assert LAST_DAY not in described["DiseaseSH_get_vaccine_coverage"]
