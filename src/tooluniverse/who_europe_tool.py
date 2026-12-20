# who_europe_tool.py
"""
WHO/Europe Data Warehouse tools for ToolUniverse.

The Data Warehouse of the WHO Regional Office for Europe is the public API
behind the European Health for All database (HFA) and the European mortality
database (HFA-MDB). It holds about 2,700 measures in 22 data sets for the 53
countries of the WHO European Region, which includes Central Asia and the
South Caucasus. Most series are data that the countries report themselves.

ToolUniverse reaches the WHO Global Health Observatory (WHOGHO_* tools), which
is stronger on modelled estimates, and had no source for this warehouse.

API: https://dw.euro.who.int/api/v5 (public, no key, JSON). Habits of the API
that the tools handle:

* There is no search endpoint. The tools search the list of measure names,
  which is kept in memory for an hour.
* A filter on a dimension that the measure lacks answers HTTP 400 ("invalid
  attribute in filter string: COUNTRY"). An unknown measure code gets the same
  answer, so the tool asks for the measure's dimensions to tell them apart.
* A range in the YEAR filter may span at most 100 years.
* An unfiltered answer mixes country rows with averages of country groups.
"""

import difflib
import re
import threading
import time
import unicodedata
from datetime import datetime, timezone
from html import unescape
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests

from .base_tool import BaseTool, request_url
from .http_utils import request_with_retry, upstream_reason_suffix
from .tool_registry import register_tool

WHO_EUROPE_BASE_URL = "https://dw.euro.who.int/api/v5"
WHO_EUROPE_HOST = "dw.euro.who.int"
SOURCE_NAME = "WHO/Europe Data Warehouse"
# The data portal links the first page as its data sharing licence; the second
# holds WHO's terms for data sets.
TERMS_URLS = [
    "https://www.who.int/about/policies/publishing/copyright",
    "https://www.who.int/about/policies/publishing/data-policy/terms-and-conditions",
]
CATALOGUE_TTL_S = 3600
SEARCH_DEFAULT_LIMIT = 20
SEARCH_MAX_LIMIT = 100
DATA_DEFAULT_LIMIT = 100
DATA_MAX_LIMIT = 1000
MAX_YEAR_RANGE = 100  # the API refuses a longer range
SEXES = ("MALE", "FEMALE", "ALL")

# Quoted word for word from the note on HFAMDB_113.
UNDER_REGISTRATION_CAVEAT = (
    "Mortality rates for some countries may be biased due to the "
    "under-registration of death cases, particularly in the central Asian "
    "republics, the Caucasus countries and some countries in the Balkans region"
)
_MORTALITY = re.compile(r"\b(deaths?|mortality|dying|life expectancy|suicides?)\b")
# Measures that name deaths and count something else.
_NOT_MORTALITY = re.compile(r"autopsy rate|classification version|death audits")

# Survey measures store the answer as a coded dimension and count responses.
# These codes mean that the country gave no answer (labels from the API, such
# as "Did not participate in survey", "No response", "Unknown").
SURVEY_UNIT = "number of responses"
_NO_ANSWER = set("DNP NORESP NO_INF_AVAIL UNK NA NODATA NO_DATA NOT_AVAILABLE".split())

# Common names that share no word with the names the API uses.
_PLACE_ALIASES = {
    "turkey": "TUR",
    "uk": "GBR",
    "great britain": "GBR",
    "kyrgyz republic": "KGZ",
    "slovak republic": "SVK",
    "eu": "EU_MEMBERS",
}
_STOPWORDS = {"a", "an", "and", "by", "for", "from", "in", "of", "on", "the", "to"}
_CODE = re.compile(r"^[A-Za-z0-9]+(_[A-Za-z0-9]+)+$")
_YEARS = re.compile(r"^(\d{4})(?:\s*[-\u2013]\s*(\d{4}))?$")
_BAD_ATTRIBUTE = re.compile(r"invalid attribute in filter string: (\w+)")

# path -> (answer, time it was fetched from WHO, monotonic time of the fetch)
_CATALOGUE_CACHE: Dict[str, Tuple[Any, str, float]] = {}
_CATALOGUE_LOCK = threading.Lock()


class _WHOEuropeError(Exception):
    """A problem that the tool reports as an error."""


class _BadRequest(_WHOEuropeError):
    """The API answered 400; ``reason`` is its own message."""

    def __init__(self, message: str, reason: str):
        super().__init__(message)
        self.reason = reason


class _NotFound(_WHOEuropeError):
    """The API answered 404."""


# -- text helpers -----------------------------------------------------------


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _plain_text(value: Any) -> str:
    """The HTML fragments of WHO/Europe notes as plain text."""
    text = re.sub(r"(?i)<br\s*/?>|</p>", "\n", str(value or ""))
    text = unescape(re.sub(r"<[^>]+>", "", text))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _fold(text: Any) -> str:
    """Lower case without accents: 'Türkiye' -> 'turkiye'."""
    decomposed = unicodedata.normalize("NFKD", str(text or ""))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def _words(text: Any) -> List[str]:
    """Words with British and American spellings folded into one."""
    folded = _fold(text).replace("ae", "e").replace("oe", "e")
    folded = folded.replace("tumour", "tumor").replace("behaviour", "behavior")
    folded = re.sub(r"is(ed|ing|ation)", r"iz\1", folded)
    return re.findall(r"[a-z0-9]+", folded)


def _hits(query: List[str], words: List[str], prefix: int = 3) -> int:
    """How many query words equal a word or start one (from ``prefix`` letters)."""
    return sum(
        any(w == q or (len(q) >= prefix and w.startswith(q)) for w in words)
        for q in query
    )


def _year_ranges(years: Iterable[int], longest: Optional[int] = None) -> List[str]:
    """[1981, 1982, 1985] -> ['1981-1982', '1985']."""
    ranges: List[List[int]] = []
    for year in sorted(set(years)):
        if (
            ranges
            and year == ranges[-1][1] + 1
            and (longest is None or year - ranges[-1][0] < longest)
        ):
            ranges[-1][1] = year
        else:
            ranges.append([year, year])
    return [str(a) if a == b else f"{a}-{b}" for a, b in ranges]


# -- arguments --------------------------------------------------------------


def _as_list(value: Any) -> List[Any]:
    """A list, a comma-separated string or a single value as a list."""
    if value is None:
        return []
    if isinstance(value, str):
        value = value.split(",")
    elif not isinstance(value, (list, tuple)):
        value = [value]
    items = [v.strip() if isinstance(v, str) else v for v in value]
    return [v for v in items if v not in (None, "")]


def _year_filter(value: Any) -> Optional[str]:
    """Years as the API's filter value, or None for every year."""
    years: set = set()
    for part in _as_list(value):
        match = _YEARS.match(str(part))  # str(True) is 'True', so no year
        if not match:
            raise _WHOEuropeError(
                f"Cannot read {part!r} in years. Give a year (2019), a range "
                "('2000-2019') or a list of both ([1990, '2000-2005'])."
            )
        first, last = int(match.group(1)), int(match.group(2) or match.group(1))
        if last < first:
            raise _WHOEuropeError(f"The year range {part!r} ends before it starts.")
        years.update(range(first, last + 1))
    return ",".join(_year_ranges(years, MAX_YEAR_RANGE)) or None


def _whole(arguments: Dict[str, Any], key: str, default: int, minimum: int) -> int:
    value = arguments.get(key)
    if value is None or value == "":
        return default
    try:
        number = int(value)
    except (TypeError, ValueError):
        number = minimum - 1
    if isinstance(value, bool) or number < minimum:
        raise _WHOEuropeError(f"{key} must be an integer of at least {minimum}")
    return number


# -- records ----------------------------------------------------------------


def _measure_row(measure: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "code": measure.get("code"),
        "name": measure.get("short_name"),
        "full_name": measure.get("full_name"),
        "data_updated_on": measure.get("data_updated_on"),
    }


def _country_row(country: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "code": country.get("code"),
        "iso3": country.get("iso3") or None,
        "iso2": country.get("iso2") or None,
        "name": country.get("short_name"),
        "full_name": country.get("full_name"),
    }


def _group_row(group: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "code": group.get("code"),
        "name": group.get("short_name"),
        "type": group.get("type"),
    }


def _label(record: Dict[str, Any]) -> str:
    name, code = str(record.get("short_name")), f"({record.get('code')})"
    return name if name.endswith(code) else f"{name} {code}"


def _unit(answer: Dict[str, Any]) -> Optional[str]:
    for item in answer.get("metadata") or []:
        if item.get("code") == "UNIT_TYPE":
            return (item.get("value") or {}).get("label")
    return None


def _is_mortality(measure: Dict[str, Any]) -> bool:
    name = f"{measure.get('short_name')} {measure.get('full_name')}".lower()
    return bool(_MORTALITY.search(name)) and not _NOT_MORTALITY.search(name)


def _caveats(measure: Dict[str, Any]) -> Optional[List[Dict[str, str]]]:
    """WHO/Europe's caveat for a mortality measure, or None."""
    if not _is_mortality(measure):
        return None
    return [
        {
            "caveat": UNDER_REGISTRATION_CAVEAT,
            "added_by": "tool",
            "origin": "WHO/Europe's note on measure HFAMDB_113",
            "explanation": (
                "The API attaches this note to some of its death rates only. "
                "The tool returns it with every mortality measure. Deaths that "
                "were not registered make death counts and death rates too low "
                "and life expectancy too high. A modelled estimate, such as a "
                "measure whose name starts with 'Estimated', may already correct "
                "for them."
            ),
        }
    ]


def _group_types(answer: Dict[str, Any]) -> str:
    """How the API marks its rows for country groups: 'MEASURE_TYPE AVG_PW'."""
    kinds = {
        str((fact.get("attributes") or {}).get("MEASURE_TYPE"))
        for fact in answer.get("data") or []
        if (fact.get("dimensions") or {}).get("COUNTRY_GRP")
    }
    return "MEASURE_TYPE " + ", ".join(sorted(kinds))


def _rows(answer: Dict[str, Any], names: Dict[str, str]) -> List[Dict[str, Any]]:
    """The facts of a data answer as flat rows in a stable order."""
    rows = []
    for fact in answer.get("data") or []:
        dims = {k: v for k, v in (fact.get("dimensions") or {}).items() if v}
        value = fact.get("value") or {}
        country = dims.pop("COUNTRY", None)
        year = dims.pop("YEAR", None)
        rows.append(
            {
                "country": country,
                "country_name": names.get(country) if country else None,
                "country_group": dims.pop("COUNTRY_GRP", None),
                "year": int(year) if str(year).isdigit() else None,
                "sex": dims.pop("SEX", None),
                "value": value.get("numeric"),
                "display": value.get("display"),
                "other_dimensions": dims,
            }
        )
    rows.sort(
        key=lambda r: (
            r["country"] or "",
            r["country_group"] or "",
            r["sex"] or "",
            sorted(r["other_dimensions"].items()),
            r["year"] or 0,
        )
    )
    return rows


def _rank_measures(
    query: str, measures: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], str]:
    """Measures that match a query, best first, and how they matched.

    The mode is ``code`` (the query is a measure code), ``all_words`` or
    ``some_words`` (no measure holds every word; these hold some).
    """
    exact = [m for m in measures if str(m.get("code")).upper() == query.strip().upper()]
    if exact:
        return exact, "code"
    words = _words(query)
    words = [w for w in words if w not in _STOPWORDS] or words
    scored = []
    for measure in measures:
        names = f"{measure.get('code')} {measure.get('short_name')} "
        hits = _hits(words, _words(names + str(measure.get("full_name"))))
        if hits:
            in_name = _hits(words, _words(measure.get("short_name")))
            length = len(str(measure.get("full_name")))
            scored.append((-hits, -in_name, length, measure))
    complete = [s for s in scored if -s[0] == len(words)]
    ranked = sorted(complete or scored, key=lambda s: s[:3])
    return [s[3] for s in ranked], "all_words" if complete else "some_words"


def _page_metadata(total: int, offset: int, returned: int, hint: str) -> Dict[str, Any]:
    """Row counts in the terms of the GHO tools, with the note worded for a page.

    As in the GHO tools, ``truncated`` says that fewer rows came back than
    match. ``next_offset`` is always present and None on the last page.
    """
    end = offset + returned
    metadata: Dict[str, Any] = {
        "count": returned,
        "total_available": total,
        "offset": offset,
        "next_offset": end if end < total else None,
        "truncated": returned < total,
    }
    if returned < total:
        if not returned:
            note = (
                f"Offset {offset} is past the last of the {total} matching records, "
                "so none were returned. Start again with a lower offset."
            )
        else:
            note = (
                f"Partial result: records {offset + 1} to {end} of {total} matching "
                "records were returned."
            )
            if end < total:
                note += f" {total - end} more follow. {hint}"
            else:
                note += " This is the last page; lower offsets give the others."
        metadata["truncation_note"] = note
    return metadata


@register_tool("WHOEuropeTool")
class WHOEuropeTool(BaseTool):
    """
    Query the WHO/Europe Data Warehouse.

    Operations (``fields.operation`` in the tool config):

    - ``list_datasets``: the data sets with their update dates.
    - ``search_measures``: search over measure names and codes.
    - ``get_measure_metadata``: unit, notes, dimensions, countries with data.
    - ``get_measure_data``: values by country, year and sex.
    - ``list_countries``: countries and country groups, or one group's members.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Run the configured operation."""
        operations = {
            "list_datasets": self._list_datasets,
            "search_measures": self._search_measures,
            "get_measure_metadata": self._get_measure_metadata,
            "get_measure_data": self._get_measure_data,
            "list_countries": self._list_countries,
        }
        handler = operations.get(self.operation)
        if handler is None:
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        try:
            return handler(arguments or {})
        except _WHOEuropeError as e:
            return {"status": "error", "error": str(e)}
        except Exception as e:  # never raise out of run()
            return {"status": "error", "error": f"Error querying {SOURCE_NAME}: {e}"}

    # -- HTTP -------------------------------------------------------------

    def _get(
        self, path: str, params: Optional[Dict[str, str]] = None
    ) -> Tuple[Any, str]:
        """The decoded answer and the URL that was requested."""
        url = f"{WHO_EUROPE_BASE_URL}{path}"
        try:
            response = request_with_retry(
                requests, "GET", url, params=params, timeout=self.timeout
            )
        except requests.exceptions.SSLError as e:
            raise _WHOEuropeError(
                f"The TLS certificate of {WHO_EUROPE_HOST} could not be verified, so "
                "no data were read. Two causes are known: the root certificates on "
                "this machine are too old to know the server's root (update them "
                "with `pip install -U certifi`, or update the file that "
                "REQUESTS_CA_BUNDLE names), or the server left out an intermediate "
                "certificate, which only WHO can fix (retry later). This tool does "
                f"not turn verification off. Detail: {e}"
            )
        except requests.exceptions.Timeout as e:
            raise _WHOEuropeError(
                f"The {SOURCE_NAME} did not answer within {self.timeout} s per "
                "attempt. Retry later, or narrow the request with countries and "
                f"years. Detail: {e}"
            )
        except requests.exceptions.RequestException as e:
            raise _WHOEuropeError(f"Could not connect to the {SOURCE_NAME}: {e}")
        status = response.status_code
        if status >= 400:
            reason = upstream_reason_suffix(response)
            message = f"The {SOURCE_NAME} answered HTTP {status} for {path}{reason}"
            if status == 400:
                raise _BadRequest(message, reason)
            raise _NotFound(message) if status == 404 else _WHOEuropeError(message)
        try:
            return response.json(), request_url(response, url)
        except ValueError:
            raise _WHOEuropeError(
                f"The {SOURCE_NAME} answered {path} with something other than JSON."
            )

    def _catalogue(self, path: str) -> Tuple[Any, str]:
        """A catalogue answer and the time it was fetched; kept for an hour."""
        with _CATALOGUE_LOCK:
            entry = _CATALOGUE_CACHE.get(path)
        if entry and time.monotonic() - entry[2] < CATALOGUE_TTL_S:
            return entry[0], entry[1]
        answer, _ = self._get(path)
        fetched = _now()
        with _CATALOGUE_LOCK:
            _CATALOGUE_CACHE[path] = (answer, fetched, time.monotonic())
        return answer, fetched

    def _metadata(
        self, url: str, retrieved_at: str, updated_on: Any = None, **extra: Any
    ) -> Dict[str, Any]:
        """The metadata block: the source first, then what is not None."""
        try:
            api_version = self._catalogue("/version")[0].get("version")
        except (_WHOEuropeError, AttributeError):
            api_version = None
            # Remember the failure too, or every call would wait for the retries.
            with _CATALOGUE_LOCK:
                _CATALOGUE_CACHE["/version"] = ({}, _now(), time.monotonic())
        metadata: Dict[str, Any] = {
            "source": {
                "name": SOURCE_NAME,
                "publisher": "WHO Regional Office for Europe",
                "url": url,
                "api_version": api_version,
                "data_updated_on": updated_on,
                "retrieved_at": retrieved_at,
                "terms": TERMS_URLS,
            }
        }
        # next_offset stays when None: it tells a paging loop to stop.
        metadata.update(
            {k: v for k, v in extra.items() if v is not None or k == "next_offset"}
        )
        return metadata

    # -- names ------------------------------------------------------------

    def _resolve_place(
        self, requested: Any, resolutions: List[Dict[str, Any]], groups_only: bool
    ) -> Tuple[Dict[str, Any], bool]:
        """The country or group for a code or name, and whether it is a group.

        An exact code or name is used silently. Any other match is added to
        ``resolutions``, and a request that fits several records is an error.
        """
        groups = self._catalogue("/country_groups")[0]
        countries = [] if groups_only else self._catalogue("/countries")[0]
        places = [(c, False) for c in countries] + [(g, True) for g in groups]
        kind = "country group" if groups_only else "country or country group"
        text = str(requested).strip()
        code, name = text.upper(), _fold(text)

        def names(place: Dict[str, Any]) -> List[str]:
            return [_fold(place.get("short_name")), _fold(place.get("full_name"))]

        for place in places:
            if place[0].get("code") == code:
                return place
        # Two records are called "Serbia"; one of them has it as its full name.
        same_name = [p for p in places if name in names(p[0])]
        full_name = [p for p in same_name if names(p[0])[1] == name]
        found, how = full_name if len(full_name) == 1 else same_name, "name"
        others = [p for p in same_name if p not in found]
        if len(found) == 1 and not others:
            return found[0]
        if not found:
            how = "two- or three-letter code"
            found = [p for p in places if code in (p[0].get("iso2"), p[0].get("iso3"))]
        if not found and name in _PLACE_ALIASES:
            how = "alias"
            found = [p for p in places if p[0].get("code") == _PLACE_ALIASES[name]]
        if not found:
            how = "partial name"
            words = re.findall(r"[a-z0-9]+", name)
            found = [
                p
                for p in places
                if words
                and any(
                    _hits(words, re.findall(r"[a-z0-9]+", n), prefix=4) == len(words)
                    for n in names(p[0])
                )
            ]
        if not found:
            known = {_fold(p[0].get("short_name")): p[0] for p in places}
            close = difflib.get_close_matches(name, known, n=3, cutoff=0.6)
            hint = ", ".join(_label(known[c]) for c in close)
            raise _WHOEuropeError(
                f"No {kind} matches {text!r} in the {SOURCE_NAME}."
                + (f" Similar names: {hint}." if hint else "")
                + " WHOEurope_list_countries lists the names and codes."
            )
        if len(found) > 1:
            raise _WHOEuropeError(
                f"{text!r} matches {len(found)} records: "
                + ", ".join(_label(p[0]) for p in found)
                + ". Give the code of the one you mean."
            )
        chosen = found[0][0]
        message = f"{text!r} was matched by {how} to {_label(chosen)}."
        if others:
            message += (
                " Other records with this name: "
                + ", ".join(_label(p[0]) for p in others)
                + "."
            )
        resolutions.append(
            {
                "parameter": "group" if groups_only else "countries",
                "requested": text,
                "resolved_to": chosen.get("short_name"),
                "code": chosen.get("code"),
                "match_type": how,
                "other_candidates": [_label(p[0]) for p in others],
                "message": f"{message} Pass the code to select a record exactly.",
            }
        )
        return found[0]

    def _resolve_measure(
        self, arguments: Dict[str, Any], resolutions: List[Dict[str, Any]]
    ) -> str:
        """The measure code for a code or a name; the same rules as for places."""
        text = str(arguments.get("measure_code") or "").strip()
        if not text:
            raise _WHOEuropeError(
                "measure_code is required, e.g. 'HFAMDB_98'. "
                "WHOEurope_search_measures finds the code of a measure."
            )
        if _CODE.match(text):
            return text.upper()
        measures = self._catalogue("/measures")[0]
        found = [
            m
            for m in measures
            if _fold(text) in (_fold(m.get("short_name")), _fold(m.get("full_name")))
        ]
        if len(found) == 1:
            return found[0]["code"]
        how = "name"
        if not found:
            how = "code with another separator"
            spelled = re.sub(r"[\s_-]+", "_", text).upper()
            found = [m for m in measures if m.get("code") == spelled]
        if not found:
            how = "words of the name"
            ranked, mode = _rank_measures(text, measures)
            found = ranked if mode == "all_words" else []
        if not found:
            raise _WHOEuropeError(
                f"No measure matches {text!r}. Use WHOEurope_search_measures to find "
                "the code (codes look like HFAMDB_98 or HFA_43)."
            )
        if len(found) > 1:
            more = f" and {len(found) - 5} more" if len(found) > 5 else ""
            raise _WHOEuropeError(
                f"{text!r} matches {len(found)} measures: "
                + ", ".join(f"{m['code']} ({m.get('full_name')})" for m in found[:5])
                + f"{more}. Give the code of the one you mean; "
                "WHOEurope_search_measures lists them."
            )
        chosen = found[0]
        resolutions.append(
            {
                "parameter": "measure_code",
                "requested": text,
                "resolved_to": chosen.get("full_name"),
                "code": chosen["code"],
                "match_type": how,
                "other_candidates": [],
                "message": (
                    f"{text!r} is not an exact measure code or name. It was matched "
                    f"by {how} to {chosen['code']}, the only candidate. Pass the code "
                    "to select a measure exactly."
                ),
            }
        )
        return chosen["code"]

    def _measure(
        self, code: str, output: str, filters: Optional[Dict[str, str]] = None
    ) -> Tuple[Dict[str, Any], str]:
        """One measure from the API; an unknown code is a plain error."""
        params = {"output": output}
        if filters:
            params["filter"] = ";".join(f"{k}:{v}" for k, v in filters.items())
        try:
            return self._get(f"/measures/{code}", params)
        except _NotFound:
            raise _WHOEuropeError(
                f"The {SOURCE_NAME} has no measure {code}. Use "
                "WHOEurope_search_measures to find the code (codes look like "
                "HFAMDB_98 or HFA_43)."
            )

    # -- operations -------------------------------------------------------

    def _list_datasets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Every data set with its update dates."""
        data_sets, retrieved_at = self._catalogue("/data_sets")
        rows = [
            {
                "code": d.get("code"),
                "name": d.get("short_name"),
                "full_name": d.get("full_name"),
                "updated_on": d.get("updated_on"),
                "data_updated_on": d.get("data_updated_on"),
            }
            for d in data_sets
        ]
        return {
            "status": "success",
            "data": rows,
            "metadata": self._metadata(
                f"{WHO_EUROPE_BASE_URL}/data_sets", retrieved_at, count=len(rows)
            ),
        }

    def _search_measures(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Measures by words of their name or by code."""
        query = str(arguments.get("query") or "").strip()
        if not query:
            raise _WHOEuropeError(
                "query is required: words from a measure name, e.g. 'ischaemic heart "
                "disease deaths', or a code such as 'HFAMDB_98'"
            )
        limit = min(
            _whole(arguments, "limit", SEARCH_DEFAULT_LIMIT, 1), SEARCH_MAX_LIMIT
        )
        offset = _whole(arguments, "offset", 0, 0)
        data_set = str(arguments.get("data_set") or "").strip().upper()
        path, updated_on = "/measures", None
        measures: Any
        if data_set:
            known = {d.get("code"): d for d in self._catalogue("/data_sets")[0]}
            if data_set not in known:
                raise _WHOEuropeError(
                    f"The {SOURCE_NAME} has no data set {data_set}. Data sets: "
                    f"{', '.join(sorted(known))}."
                )
            path = f"/data_sets/{data_set}"
            answer, retrieved_at = self._catalogue(path)
            measures = answer.get("measures") or []
            updated_on = known[data_set].get("data_updated_on")
        else:
            measures, retrieved_at = self._catalogue(path)
        ranked, mode = _rank_measures(query, measures)
        note = None
        if mode != "code" and _CODE.match(query) and query[-1].isdigit():
            # Every code ends in digits. A code is looked up, never word-matched.
            code, ranked = query.upper(), []
            catalogue = self._catalogue("/measures")[0] if data_set else []
            if any(m.get("code") == code for m in catalogue):
                note = (
                    f"{code} is not a measure of data set {data_set}. Search without "
                    "data_set, or read its data sets with "
                    "WHOEurope_get_measure_metadata."
                )
            else:
                note = f"No measure has the code {code}. Search with words instead."
        elif not ranked:
            note = (
                "No measure matches. Names use medical terms: try 'cerebrovascular' "
                "for stroke or 'neoplasm' for cancer, or use fewer words."
            )
        elif mode == "some_words":
            note = (
                "No measure name holds every word of the query. These hold some of "
                "them, so check the names before you use one."
            )
        page = ranked[offset : offset + limit]
        return {
            "status": "success",
            "data": [_measure_row(m) for m in page],
            "metadata": self._metadata(
                f"{WHO_EUROPE_BASE_URL}{path}",
                retrieved_at,
                updated_on,
                query=query,
                data_set=data_set or None,
                match_mode=mode if ranked else None,
                note=note,
                **_page_metadata(
                    len(ranked),
                    offset,
                    len(page),
                    "Rows are ranked, best match first. Continue with offset = "
                    f"metadata.next_offset, raise limit (at most {SEARCH_MAX_LIMIT}), "
                    "or add words or a data_set.",
                ),
            ),
        }

    def _get_measure_metadata(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """What one measure means and which countries and years it covers."""
        resolutions: List[Dict[str, Any]] = []
        code = self._resolve_measure(arguments, resolutions)
        answer, url = self._measure(
            code, "metadata,notes,data_sets,dimensions,classifications"
        )
        retrieved_at = _now()
        dimensions = {
            d.get("code"): d
            for d in answer.get("dimensions") or []
            if not d.get("is_obsolete")
        }

        def with_data(dimension: str) -> List[Dict[str, Any]]:
            values = dimensions.get(dimension, {}).get("values") or []
            return [v for v in values if v.get("present")]

        notes: Dict[str, List[Dict[str, Any]]] = {"MEASURE": [], "COUNTRY": []}
        for block in answer.get("notes") or []:
            kind = notes.setdefault(str(block.get("note_type")), [])
            for value in block.get("values") or []:
                text = _plain_text(value.get("value"))
                if text:
                    kind.append({"code": value.get("code"), "note": text})
        year = dimensions.get("YEAR", {})
        data = {
            "code": answer.get("code"),
            "name": answer.get("short_name"),
            "full_name": answer.get("full_name"),
            "unit": _unit(answer),
            "data_sets": [
                {"code": d.get("code"), "name": d.get("full_name")}
                for d in answer.get("data_sets") or []
            ],
            "classification": sorted(
                {
                    v["label"]
                    for c in answer.get("classifications") or []
                    for v in c.get("values") or []
                    if v.get("label")
                }
            ),
            "first_year": year.get("lower_bound"),
            "last_year": year.get("upper_bound"),
            "years_note": (
                "First and last year over all countries. A single country may have "
                "fewer years; WHOEurope_get_measure_data gives the years of each "
                "country in metadata.years_with_data."
                if year
                else "This measure has no year dimension."
            ),
            "countries_with_data": [
                {"code": c.get("code"), "name": c.get("short_name")}
                for c in with_data("COUNTRY")
            ],
            "country_groups_with_averages": [
                g.get("code") for g in with_data("COUNTRY_GRP")
            ],
            "dimensions": [
                {
                    "code": key,
                    "label": d.get("label"),
                    "values_with_data": [
                        {
                            "code": v.get("code"),
                            "label": v.get("label") or v.get("short_name"),
                        }
                        for v in with_data(key)
                    ],
                }
                for key, d in dimensions.items()
                if key not in ("COUNTRY", "COUNTRY_GRP", "YEAR")
            ],
            "notes": [n["note"] for n in notes.pop("MEASURE")],
            "country_notes": [
                {"country": n["code"], "note": n["note"]} for n in notes.pop("COUNTRY")
            ],
            "other_notes": [
                {"type": kind, **n} for kind, items in notes.items() for n in items
            ],
        }
        return {
            "status": "success",
            "data": data,
            "metadata": self._metadata(
                url,
                retrieved_at,
                answer.get("data_updated_on"),
                name_resolutions=resolutions or None,
                caveats=_caveats(answer),
                note=(
                    "This measure counts survey responses. countries_with_data also "
                    "holds countries whose only answer is a non-answer, such as "
                    "'Did not participate in survey'; WHOEurope_get_measure_data "
                    "lists them in countries_without_data."
                    if data["unit"] == SURVEY_UNIT
                    else None
                ),
            ),
        }

    def _get_measure_data(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Values of one measure by country, year and sex."""
        limit = min(_whole(arguments, "limit", DATA_DEFAULT_LIMIT, 1), DATA_MAX_LIMIT)
        offset = _whole(arguments, "offset", 0, 0)
        years = _year_filter(arguments.get("years"))
        sex = str(arguments.get("sex") or "").strip().upper()
        if sex and sex not in SEXES:
            raise _WHOEuropeError(f"sex must be one of {', '.join(SEXES)}, not {sex!r}")
        averages = arguments.get("include_group_averages")
        if averages is not None and not isinstance(averages, bool):
            raise _WHOEuropeError("include_group_averages must be true or false")
        resolutions: List[Dict[str, Any]] = []
        code = self._resolve_measure(arguments, resolutions)

        requested: Dict[str, str] = {}  # code -> name, in the order asked for
        groups: Dict[str, List[str]] = {}
        for item in _as_list(arguments.get("countries")):
            place, is_group = self._resolve_place(item, resolutions, False)
            members = [place]
            if is_group:
                path = f"/country_groups/{place['code']}"
                members = self._catalogue(path)[0].get("countries") or []
                groups[place["code"]] = [m["code"] for m in members]
            requested.update({m["code"]: m.get("short_name") for m in members})

        filters = {"COUNTRY": ",".join(requested), "YEAR": years, "SEX": sex}
        filters = {k: v for k, v in filters.items() if v}
        output = "data,data_sets,metadata"
        notes = []
        try:
            answer, url = self._measure(code, output, filters)
        except _BadRequest as e:
            if not _BAD_ATTRIBUTE.search(e.reason):
                raise
            # Either the code is unknown (this raises) or a dimension is missing.
            described = self._measure(code, "dimensions")[0]
            known = {d.get("code") for d in described.get("dimensions") or []}
            missing = [k for k in filters if k not in known]
            if not missing:
                raise e
            name = f"{code} ({described.get('full_name')})"
            if "YEAR" in missing:
                raise _WHOEuropeError(f"{name} has no year dimension. Leave years out.")
            if "SEX" in missing:
                if sex != "ALL":
                    raise _WHOEuropeError(
                        f"{name} has no sex dimension. Leave sex out; the name says "
                        "if the measure covers one sex."
                    )
                notes.append("This measure has no sex dimension; sex was ignored.")
            filters = {k: v for k, v in filters.items() if k in known}
            answer, url = self._measure(code, output, filters)
        retrieved_at = _now()

        names = {
            c.get("code"): c.get("short_name")
            for c in self._catalogue("/countries")[0]
            + self._catalogue("/country_groups")[0]
        }
        rows = _rows(answer, names)
        country_rows = [r for r in rows if r["country"]]
        group_rows, group_facts = [r for r in rows if not r["country"]], answer
        omitted: Optional[int] = None
        groups_url: Optional[str] = None
        if requested:
            if "COUNTRY" not in filters:
                matched = f"{len(rows)} match" if rows else "none match"
                notes.append(
                    "This measure has no country dimension, so it has no value for "
                    "a single country. Leave countries out to get its rows, which "
                    f"are for country groups or the whole Region ({matched} the "
                    "other filters)."
                )
            elif averages and groups:
                # A COUNTRY filter drops the averages and the API has no filter
                # that keeps one group's, so they come from the wider answer.
                wider = {k: v for k, v in filters.items() if k != "COUNTRY"}
                group_facts, groups_url = self._measure(code, output, wider)
                group_rows = _rows(group_facts, names)
            group_rows = [r for r in group_rows if r["country_group"] in groups]
            rows = (group_rows if averages else []) + country_rows
        elif country_rows and group_rows and not averages:
            omitted = len(group_rows)
            notes.append(
                f"{omitted} rows with WHO/Europe's averages for country groups "
                f"({_group_types(answer)}) were left out. Set "
                "include_group_averages=true to get them."
            )
            rows = country_rows
        if averages and any(r["country_group"] for r in rows):
            notes.append(
                "Rows with a country_group hold WHO/Europe's average for that group "
                f"({_group_types(group_facts)}), not the value of a country."
            )
        if averages and requested:
            unmatched = [
                g for g in groups if g not in {r["country_group"] for r in rows}
            ]
            if not groups:
                notes.append(
                    "include_group_averages adds the averages of the groups named in "
                    "countries (such as 'WHO_EURO'); none was named."
                )
            elif unmatched:
                notes.append(
                    f"WHO/Europe has no average for {', '.join(unmatched)} among the "
                    "rows asked for."
                )

        survey = _unit(answer) == SURVEY_UNIT
        if survey:
            dimensions = self._measure(code, "dimensions")[0].get("dimensions")
            labels = {
                (d.get("code"), v.get("code")): v.get("label")
                for d in dimensions or []
                for v in d.get("values") or []
            }
            for row in rows:
                answered = sorted(row["other_dimensions"].items())
                row["answer"] = "; ".join(str(labels.get(a) or a[1]) for a in answered)
            notes.append(
                f"This measure counts survey responses: value is the {SURVEY_UNIT} "
                "and answer gives the response (its code is in other_dimensions). "
                "A row whose answer is a non-answer, such as 'Did not participate "
                "in survey', counts as no data in countries_without_data and "
                "years_with_data."
            )
        with_data: Dict[str, set] = {}
        no_answer: Dict[str, str] = {}
        for row in rows:
            place = row["country"] or row["country_group"]
            if survey and _NO_ANSWER & set(row["other_dimensions"].values()):
                no_answer.setdefault(place, row["answer"])
            elif place and (row["value"] is not None or row["display"]):
                found = with_data.setdefault(place, set())
                if row["year"]:
                    found.add(row["year"])
        without = [c for c in requested if c not in with_data]
        if not rows and not notes:
            notes.append(
                "No rows match. WHOEurope_get_measure_metadata lists the countries, "
                "years and sexes for which the measure has data."
            )
        page = rows[offset : offset + limit]
        data_sets = answer.get("data_sets") or []
        return {
            "status": "success",
            "data": page,
            "metadata": self._metadata(
                url,
                retrieved_at,
                answer.get("data_updated_on"),
                measure={
                    "code": answer.get("code"),
                    "name": answer.get("short_name"),
                    "full_name": answer.get("full_name"),
                    "unit": _unit(answer),
                    "data_sets": [d.get("full_name") for d in data_sets],
                },
                countries_requested=list(requested) or None,
                countries_without_data=(
                    [
                        {"code": c, "name": requested[c]}
                        | ({"answer": no_answer[c]} if c in no_answer else {})
                        for c in without
                    ]
                    if requested
                    else None
                ),
                group_members=groups or None,
                years_with_data={
                    c: _year_ranges(with_data[c]) for c in sorted(with_data)
                },
                group_average_rows_omitted=omitted,
                group_averages_url=groups_url,
                name_resolutions=resolutions or None,
                caveats=_caveats(answer),
                note=" ".join(notes) or None,
                **_page_metadata(
                    len(rows),
                    offset,
                    len(page),
                    "Rows are ordered by country, sex, other dimensions and year, so "
                    "a partial result can miss whole countries. Continue with offset "
                    f"= metadata.next_offset, raise limit (at most {DATA_MAX_LIMIT}), "
                    "or narrow countries, years or sex.",
                ),
            ),
        }

    def _list_countries(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """All countries and groups, or the members of one group."""
        group = str(arguments.get("group") or "").strip()
        if not group:
            countries, retrieved_at = self._catalogue("/countries")
            groups, groups_at = self._catalogue("/country_groups")
            return {
                "status": "success",
                "data": {
                    "countries": [_country_row(c) for c in countries],
                    "groups": [_group_row(g) for g in groups],
                },
                "metadata": self._metadata(
                    f"{WHO_EUROPE_BASE_URL}/countries",
                    min(retrieved_at, groups_at),
                    groups_url=f"{WHO_EUROPE_BASE_URL}/country_groups",
                    count=len(countries),
                    note=(
                        "The list also holds parts of countries (such as England) "
                        "and places outside the Region. group='WHO_EURO' gives the "
                        "Member States of the WHO European Region."
                    ),
                ),
            }
        resolutions: List[Dict[str, Any]] = []
        record, _ = self._resolve_place(group, resolutions, True)
        path = f"/country_groups/{record['code']}"
        answer, retrieved_at = self._catalogue(path)
        members = answer.get("countries") or []
        return {
            "status": "success",
            "data": {
                "group": _group_row(answer),
                "countries": [_country_row(c) for c in members],
            },
            "metadata": self._metadata(
                f"{WHO_EUROPE_BASE_URL}{path}",
                retrieved_at,
                count=len(members),
                name_resolutions=resolutions or None,
            ),
        }
