# dhs_program_tool.py
"""
DHS Program (Demographic and Health Surveys) tool for ToolUniverse.

The DHS Program has run nationally representative household health surveys
across ~90 low- and middle-income countries since 1984: fertility,
maternal and child mortality, nutrition, immunization, and HIV indicators,
each broken down by subnational region, wealth quintile, education, and
urban/rural residence. ToolUniverse's existing WHO GHO tools cover
country-level aggregates; DHS is the underlying subnational survey data
that GHO's own figures are often built from, and corrects a known
LMIC skew in what ToolUniverse otherwise covers.

The indicator catalog's own `search` parameter is silently ignored: a
query and no query at all return the identical RecordCount (4,655),
confirmed by direct comparison. The full catalog fetches in under a
second, so this tool caches it once per process and filters client-side
instead, the same workaround used for MediaDive and M-CSA.

API: https://api.dhsprogram.com/rest/dhs
No authentication required for standard indicator queries.
"""

import difflib
import threading
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

DHS_BASE_URL = "https://api.dhsprogram.com/rest/dhs"
_INDICATOR_CATALOG_PAGE_SIZE = 5000
_COUNTRY_CATALOG_PAGE_SIZE = 1000


def _fold(value: str) -> str:
    """Case- and accent-insensitive key for a code or country name."""
    stripped = unicodedata.normalize("NFKD", value)
    return "".join(c for c in stripped if not unicodedata.combining(c)).strip().upper()


class _IndicatorCatalogue:
    """Lazily fetches and caches the full DHS indicator catalog."""

    def __init__(self):
        self._rows: Optional[List[Dict[str, Any]]] = None
        self._lock = threading.Lock()

    def rows(self, timeout: int) -> List[Dict[str, Any]]:
        if self._rows is None:
            with self._lock:
                if self._rows is None:
                    response = requests.get(
                        f"{DHS_BASE_URL}/indicators",
                        params={"perPage": _INDICATOR_CATALOG_PAGE_SIZE},
                        timeout=timeout,
                    )
                    response.raise_for_status()
                    self._rows = response.json().get("Data") or []
        return self._rows


class _CountryCatalogue:
    """The 92 DHS survey countries, with their DHS, ISO2 and ISO3 codes.

    DHS has its own two-letter country codes, and 16 of the 92 differ from the
    ISO alpha-2 code of the same country. Two of those differences collide with
    another DHS country: ``NI`` is Niger to DHS but Nicaragua in ISO alpha-2
    (Nicaragua is ``NC``), and ``MD`` is Madagascar to DHS but Moldova in ISO
    alpha-2 (Moldova is ``MB``). Measured live on 2026-12-29: asking for
    ``country_code='NI'`` returned Niger's fertility series and ``'MD'``
    returned Madagascar's, both as a success, so a caller using the ISO code
    the parameter's own description invited got another country's numbers.
    """

    def __init__(self):
        self._rows: Optional[List[Dict[str, Any]]] = None
        self._lock = threading.Lock()

    def rows(self, timeout: int) -> List[Dict[str, Any]]:
        if self._rows is None:
            with self._lock:
                if self._rows is None:
                    response = requests.get(
                        f"{DHS_BASE_URL}/countries",
                        params={"perPage": _COUNTRY_CATALOG_PAGE_SIZE},
                        timeout=timeout,
                    )
                    response.raise_for_status()
                    self._rows = response.json().get("Data") or []
        return self._rows


@register_tool("DHSProgramTool")
class DHSProgramTool(BaseTool):
    """
    Tool for querying the DHS Program's household health survey data.

    Supports searching the indicator catalog by keyword, and querying
    survey results by country, indicator, and year range.

    No authentication required.
    """

    _indicators = _IndicatorCatalogue()
    _countries = _CountryCatalogue()

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 45)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_indicators"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the DHS Program lookup."""
        try:
            if self.operation == "search_indicators":
                return self._search_indicators(arguments)
            if self.operation == "get_data":
                return self._get_data(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DHS Program request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to the DHS Program API. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {
                "status": "error",
                "error": f"DHS Program API returned HTTP {code}",
            }
        except ValueError:
            return {
                "status": "error",
                "error": "DHS Program API returned a non-JSON response",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error querying DHS Program API: {str(e)}",
            }

    def _resolve_country(
        self, given: str
    ) -> Tuple[Optional[str], Optional[str], Optional[Dict[str, Any]]]:
        """Return (DHS country code, country name, error) for what the caller typed.

        A DHS code is used as given; an ISO alpha-2/alpha-3 code or a country
        name is translated to the DHS code. A value that is a DHS code for one
        country and the ISO code of a different DHS country is refused rather
        than answered for either, because there is no way to tell which was
        meant.
        """
        try:
            rows = [
                r for r in self._countries.rows(self.timeout) if isinstance(r, dict)
            ]
        except Exception:
            # The catalogue could not be fetched: send the value unchanged
            # rather than refusing a request that may well be correct.
            return given.upper(), None, None
        if not rows:
            return given.upper(), None, None

        wanted = _fold(given)
        dhs_match = next(
            (r for r in rows if _fold(str(r.get("DHS_CountryCode") or "")) == wanted),
            None,
        )
        alias_matches = [
            r
            for r in rows
            if r is not dhs_match
            and wanted
            in {
                _fold(str(r.get("ISO2_CountryCode") or "")),
                _fold(str(r.get("ISO3_CountryCode") or "")),
                _fold(str(r.get("CountryName") or "")),
            }
            - {""}
        ]

        def name(row):
            return str(row.get("CountryName") or "")

        if dhs_match is not None and alias_matches:
            other = alias_matches[0]
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": (
                        f"'{given}' is ambiguous: it is the DHS country code for "
                        f"{name(dhs_match)} and the ISO code for "
                        f"{name(other)}, which DHS codes "
                        f"'{other.get('DHS_CountryCode')}'. Pass the country "
                        f"name, or its ISO alpha-3 code "
                        f"('{dhs_match.get('ISO3_CountryCode')}' for "
                        f"{name(dhs_match)}, "
                        f"'{other.get('ISO3_CountryCode')}' for {name(other)}), "
                        "so the country is unambiguous."
                    ),
                    "parameter": "country_code",
                },
            )
        if dhs_match is not None:
            return str(dhs_match.get("DHS_CountryCode")), name(dhs_match), None
        if len(alias_matches) == 1:
            row = alias_matches[0]
            return str(row.get("DHS_CountryCode")), name(row), None
        if len(alias_matches) > 1:
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": f"'{given}' matches several DHS countries: "
                    + ", ".join(sorted(name(r) for r in alias_matches)),
                    "parameter": "country_code",
                },
            )

        names = sorted(name(r) for r in rows if name(r))
        close = difflib.get_close_matches(given, names, n=5, cutoff=0.6)
        suggestion = f" Did you mean: {', '.join(close)}?" if close else ""
        return (
            None,
            None,
            {
                "status": "error",
                "error": (
                    f"'{given}' is not one of the {len(rows)} countries The DHS "
                    "Program has surveyed, and is not an ISO alpha-2/alpha-3 code "
                    "or name of one, so it is not an absence of data for a "
                    f"surveyed country.{suggestion}"
                ),
                "parameter": "country_code",
            },
        )

    def _search_indicators(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search the DHS indicator catalog by keyword."""
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query is required, e.g. 'total fertility rate' or "
                "'child immunization'.",
            }

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        wanted = query.lower()
        catalog = self._indicators.rows(self.timeout)
        matches = [
            i
            for i in catalog
            if wanted in (i.get("Label") or "").lower()
            or wanted in (i.get("Definition") or "").lower()
        ]

        if not matches:
            return {
                "status": "error",
                "error": f"No DHS indicators matching '{query}' in the "
                f"{len(catalog)}-indicator catalog.",
            }

        rows = [
            {
                "indicator_id": i.get("IndicatorId"),
                "label": i.get("Label"),
                "definition": i.get("Definition"),
                "category": i.get("Level1"),
                "subcategory": i.get("Level2"),
                "measurement_type": i.get("MeasurementType"),
                "denominator": i.get("Denominator"),
            }
            for i in matches[:limit]
        ]

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "query": query,
                "matches_found": len(matches),
                "returned": len(rows),
                "note": "indicator_id is what get_data expects.",
                "source": "The DHS Program",
            },
        }

    def _get_data(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Query survey results for an indicator, optionally by country/year."""
        indicator_id = (arguments.get("indicator_id") or "").strip()
        if not indicator_id:
            return {
                "status": "error",
                "error": "indicator_id is required, e.g. 'FE_FRTR_W_TFR' "
                "(total fertility rate). Use search_indicators to find one.",
            }

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        params: Dict[str, Any] = {"indicatorIds": indicator_id, "perpage": limit}
        given_country = (arguments.get("country_code") or "").strip()
        country_code, country_name = None, None
        if given_country:
            country_code, country_name, country_error = self._resolve_country(
                given_country
            )
            if country_error is not None:
                return country_error
            params["countryIds"] = country_code

        year_start = arguments.get("survey_year_start")
        if isinstance(year_start, int):
            params["surveyYearStart"] = year_start
        year_end = arguments.get("survey_year_end")
        if isinstance(year_end, int):
            params["surveyYearEnd"] = year_end

        response = requests.get(
            f"{DHS_BASE_URL}/data", params=params, timeout=self.timeout
        )
        response.raise_for_status()
        payload = response.json()
        results = payload.get("Data") or []

        if not results:
            where = ""
            if country_code:
                where = f" in {country_name or country_code} (DHS '{country_code}')"
            return {
                "status": "error",
                "error": (
                    f"The DHS Program has no data for indicator '{indicator_id}'"
                    f"{where}. The country is one DHS has surveyed; this "
                    "indicator is not among its published results."
                    if country_code
                    else f"The DHS Program has no data for indicator '{indicator_id}'."
                ),
            }

        rows = [
            {
                "country": r.get("CountryName"),
                "survey_id": r.get("SurveyId"),
                "survey_year": r.get("SurveyYearLabel"),
                "indicator": r.get("Indicator"),
                "value": r.get("Value"),
                "characteristic": r.get("CharacteristicLabel"),
                # Which subgroup dimension the characteristic belongs to
                # ('Total', 'Sex', 'Wealth quintile', 'Region', 'Age in months',
                # ...). Without it a label such as '<6' or 'Highest' is
                # ambiguous about what it breaks the indicator down by.
                "characteristic_category": r.get("CharacteristicCategory") or None,
                "denominator_weighted": r.get("DenominatorWeighted") or None,
                # Unweighted sample size (number of cases): the N a reader needs
                # to judge an estimate's reliability. The API sends it beside
                # the weighted denominator; returning only the weighted one left
                # the actual sample size out.
                "denominator_unweighted": r.get("DenominatorUnweighted") or None,
                # 95% confidence-interval bounds, sent as numeric strings for
                # the indicators that carry them (e.g. mortality rates); empty
                # on indicators without a published CI.
                "ci_low": r.get("CILow") or None,
                "ci_high": r.get("CIHigh") or None,
                # Number of decimal places the value is reported to.
                "precision": r.get("Precision"),
            }
            for r in results
        ]

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "indicator_id": indicator_id,
                "country_code": country_code or None,
                "country": country_name,
                "country_code_as_given": (
                    given_country
                    if given_country and given_country.upper() != (country_code or "")
                    else None
                ),
                "total_matching": payload.get("RecordCount"),
                "returned": len(rows),
                "note": "characteristic breaks results down by subgroup "
                "(e.g. wealth quintile, region, education); 'Total' is the "
                "national aggregate.",
                "source": "The DHS Program",
            },
        }
