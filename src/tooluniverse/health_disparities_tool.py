"""
Health Disparities Tool

Where to get the two county/tract-level social-determinants datasets that have
no query API:

- CDC/ATSDR Social Vulnerability Index (SVI)
- County Health Rankings & Roadmaps (CHR&R)

Both publish whole-country CSV files rather than a REST endpoint, so these
tools return the file each request is actually about, with its vintage. They
previously answered any year at all with one hard-coded landing page whose
``documentation_url`` had been 404 since CDC reorganised atsdr.cdc.gov, and
whose ``download_url`` 301-redirected; a request for a year with no release
(SVI has none for 2019 or 2021) came back as a data source all the same.
URLs and release years below were each fetched on 2026-12-29.
"""

from typing import Any, Dict
from .base_tool import BaseTool
from .tool_registry import register_tool

#: SVI release years. CDC/ATSDR publishes it for these years only -- not every
#: second year -- and the gap between 2000 and 2010 is real.
SVI_YEARS = (2000, 2010, 2014, 2016, 2018, 2020, 2022)

SVI_DOCS_URL = "https://www.atsdr.cdc.gov/place-health/php/svi/index.html"
SVI_DOWNLOAD_PAGE = (
    "https://www.atsdr.cdc.gov/place-health/php/svi/"
    "svi-data-documentation-download.html"
)

#: Release years of the County Health Rankings analytic data file.
CHR_YEARS = (2019, 2020, 2021, 2022, 2023, 2024, 2025)

CHR_SITE = "https://www.countyhealthrankings.org"
CHR_DOCS_URL = f"{CHR_SITE}/health-data/methodology-and-sources/data-documentation"


def _svi_csv_url(year: int, geography: str) -> str:
    base = f"https://svi.cdc.gov/Documents/Data/{year}/csv"
    if geography == "county":
        return f"{base}/states_counties/SVI_{year}_US_county.csv"
    return f"{base}/states/SVI_{year}_US.csv"


@register_tool("HealthDisparitiesTool")
class HealthDisparitiesTool(BaseTool):
    """Health disparities data access tool."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.endpoint = tool_config["fields"]["endpoint"]

    @staticmethod
    def _year(value: Any, allowed, dataset: str):
        """Return (year, error). A year with no release is refused, not invented."""
        if value is None:
            return None, None
        if isinstance(value, bool) or not isinstance(value, int):
            return None, {
                "status": "error",
                "error": f"'year' must be one of the {dataset} release years: "
                + ", ".join(str(y) for y in allowed),
                "parameter": "year",
            }
        if value not in allowed:
            return None, {
                "status": "error",
                "error": (
                    f"{dataset} has no {value} release, so there is no file for "
                    "that year. Released years: "
                    + ", ".join(str(y) for y in allowed)
                    + ". Omit 'year' to list them all."
                ),
                "parameter": "year",
            }
        return value, None

    def _get_svi_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return the SVI file for each requested release year."""
        year, error = self._year(arguments.get("year"), SVI_YEARS, "CDC/ATSDR SVI")
        if error:
            return error
        geography = arguments.get("geography") or "county"
        if geography not in {"county", "tract", "state"}:
            return {
                "status": "error",
                "error": "'geography' must be 'county', 'tract' or 'state'",
                "parameter": "geography",
            }

        years = [year] if year else list(SVI_YEARS)
        # SVI publishes two row levels: census tract and county. There is no
        # state-level file; the tract and county files carry ST/STATE columns
        # to aggregate on, so say that rather than returning a tract file
        # labelled "state".
        file_level = "county" if geography == "county" else "tract"
        data_sources = [
            {
                "year": y,
                "geography": geography,
                "file_row_level": file_level,
                "download_url": _svi_csv_url(y, geography),
                "download_page_url": SVI_DOWNLOAD_PAGE,
                "documentation_url": SVI_DOCS_URL,
            }
            for y in years
        ]

        note = (
            "Each download_url is the whole-United States SVI CSV for that "
            "release year; SVI has no query API, so the file has to be "
            "downloaded and filtered locally. Rankings and percentiles are "
            "computed within a release year, so values from different years "
            "are not comparable without re-ranking."
        )
        if geography == "state":
            note += (
                " SVI publishes no state-level file: these are the census-tract "
                "files, whose ST_ABBR/STATE columns give the state of each row."
            )
        return {
            "status": "success",
            "data": {
                "data_sources": data_sources,
                "available_years": list(SVI_YEARS),
                "note": note,
            },
            "metadata": {
                "source": "CDC ATSDR Social Vulnerability Index",
                "endpoint": self.endpoint,
                "query": arguments,
                "urls_verified_on": "2026-12-29",
            },
        }

    def _get_county_rankings_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Return the County Health Rankings analytic data file for a release year."""
        year, error = self._year(
            arguments.get("year"), CHR_YEARS, "County Health Rankings"
        )
        if error:
            return error
        state = arguments.get("state")
        years = [year] if year else list(CHR_YEARS)

        data_sources = [
            {
                "year": y,
                "download_url": (
                    f"{CHR_SITE}/sites/default/files/media/document/"
                    f"analytic_data{y}.csv"
                ),
                "access_url": f"{CHR_SITE}/health-data",
                "documentation_url": CHR_DOCS_URL,
            }
            for y in years
        ]

        note = (
            "Each download_url is the national County Health Rankings analytic "
            "data file for that release year: one row per county, with the "
            "measure values, confidence intervals and the release year. A "
            "release year labels the ranking, not the year each measure was "
            "collected -- the documentation names the source year of every "
            "measure, which is usually one to five years earlier."
        )
        if state:
            note += (
                f" 'state' ({state}) is not a server-side filter: the file is "
                "national, and its 'State Abbreviation' column is what to "
                "filter on after downloading."
            )
        return {
            "status": "success",
            "data": {
                "data_sources": data_sources,
                "available_years": list(CHR_YEARS),
                "note": note,
            },
            "metadata": {
                "source": "County Health Rankings & Roadmaps",
                "endpoint": self.endpoint,
                "query": arguments,
                "urls_verified_on": "2026-12-29",
            },
        }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the health disparities tool."""
        if self.endpoint == "svi":
            return self._get_svi_info(arguments)
        elif self.endpoint == "county_rankings":
            return self._get_county_rankings_info(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}
