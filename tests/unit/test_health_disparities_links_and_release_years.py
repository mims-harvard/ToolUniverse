"""The SVI and County Health Rankings tools must hand back live links and real years.

Both tools returned one hard-coded landing page for every request. Measured on
2026-12-29:

* ``documentation_url`` was
  ``https://www.atsdr.cdc.gov/placeandhealth/svi/index.html`` -- **HTTP 404**
  since CDC reorganised atsdr.cdc.gov, so the only documentation pointer the
  tool gave was dead.
* ``download_url`` was ``.../placeandhealth/svi/data_documentation_download.html``,
  an HTTP 301 to the ``/place-health/php/svi/`` path.
* ``year`` was declared as a filter and only relabelled the same canned row:
  ``year=2019`` and ``year=1`` each came back as a data source, though
  CDC/ATSDR has published SVI for 2000, 2010, 2014, 2016, 2018, 2020 and 2022
  only. The shipped test example was ``{"year": 1, "geography": "county"}``.
* County Health Rankings' ``access_url`` ``/explore-health-rankings`` is an
  HTTP 301 to ``/health-data``, and its analytic data file exists for 2019 to
  2025 (an unknown year is answered with an HTML page, not a 404).
"""

import json
from pathlib import Path

import pytest

from tooluniverse.health_disparities_tool import HealthDisparitiesTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parent.parent.parent
    / "src/tooluniverse/data/health_disparities_tools.json"
)


def _tool(name):
    configs = json.loads(CONFIG_PATH.read_text())
    return HealthDisparitiesTool(next(c for c in configs if c["name"] == name))


def _svi(arguments):
    return _tool("health_disparities_get_svi_info").run(arguments)


def _chr(arguments):
    return _tool("health_disparities_get_county_rankings_info").run(arguments)


DEAD_SVI_PAGES = (
    "placeandhealth/svi/index.html",
    "placeandhealth/svi/data_documentation_download.html",
)


def test_no_svi_answer_points_at_a_page_cdc_has_removed():
    """No SVI answer points at a page CDC has removed."""
    text = json.dumps(_svi({}))
    for dead in DEAD_SVI_PAGES:
        assert dead not in text, f"{dead} answers 404/301"


def test_svi_names_a_file_for_the_requested_release_year_and_level():
    """The answer names the file for the year and row level asked for."""
    county = _svi({"year": 2022, "geography": "county"})["data"]["data_sources"]
    assert len(county) == 1
    assert county[0]["year"] == 2022
    assert county[0]["download_url"] == (
        "https://svi.cdc.gov/Documents/Data/2022/csv/states_counties/"
        "SVI_2022_US_county.csv"
    )

    tract = _svi({"year": 2018, "geography": "tract"})["data"]["data_sources"]
    assert tract[0]["download_url"] == (
        "https://svi.cdc.gov/Documents/Data/2018/csv/states/SVI_2018_US.csv"
    )


@pytest.mark.parametrize("year", [2019, 2021, 2024, 1])
def test_a_year_svi_never_released_is_refused(year):
    """A year SVI never released is an error, not a download link."""
    result = _svi({"year": year, "geography": "county"})
    assert result["status"] == "error"
    assert result["parameter"] == "year"
    assert "2022" in result["error"], "the error names the years that do exist"


def test_every_svi_release_year_is_listed_when_no_year_is_given():
    """Omitting the year lists every release, not an arbitrary three."""
    data = _svi({"geography": "county"})["data"]
    assert data["available_years"] == [2000, 2010, 2014, 2016, 2018, 2020, 2022]
    assert [row["year"] for row in data["data_sources"]] == data["available_years"]


def test_svi_says_there_is_no_state_level_file():
    """'state' does not silently hand back a tract file labelled state."""
    result = _svi({"year": 2022, "geography": "state"})
    assert result["data"]["data_sources"][0]["file_row_level"] == "tract"
    assert "no state-level file" in result["data"]["note"]


def test_county_rankings_access_url_is_the_live_one():
    """County Health Rankings' access URL is the page that answers 200."""
    text = json.dumps(_chr({}))
    assert "explore-health-rankings" not in text, "that path is an HTTP 301"
    assert "https://www.countyhealthrankings.org/health-data" in text


def test_county_rankings_names_the_analytic_data_file():
    """The answer carries the per-year data file, not only a landing page."""
    source = _chr({"year": 2025})["data"]["data_sources"][0]
    assert source["download_url"] == (
        "https://www.countyhealthrankings.org/sites/default/files/media/document/"
        "analytic_data2025.csv"
    )


@pytest.mark.parametrize("year", [2018, 2026])
def test_a_year_county_rankings_never_released_is_refused(year):
    """A year outside the published range is an error."""
    result = _chr({"year": year})
    assert result["status"] == "error"
    assert result["parameter"] == "year"


def test_state_is_not_presented_as_a_server_side_filter():
    """'state' is documented and reported as a local filter, not a query."""
    note = _chr({"year": 2023, "state": "CA"})["data"]["note"]
    assert "not a server-side filter" in note
    configs = json.loads(CONFIG_PATH.read_text())
    chr_config = next(
        c for c in configs if c["name"] == "health_disparities_get_county_rankings_info"
    )
    assert (
        "NOT a server-side filter"
        in chr_config["parameter"]["properties"]["state"]["description"]
    )


def test_the_shipped_test_examples_are_real_release_years():
    """No shipped example asks for a year the source never released."""
    for config in json.loads(CONFIG_PATH.read_text()):
        tool = HealthDisparitiesTool(config)
        for example in config.get("test_examples", []):
            assert tool.run(dict(example)).get("status") == "success", example
