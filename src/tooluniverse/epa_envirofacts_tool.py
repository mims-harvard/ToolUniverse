"""
EPA Envirofacts tools for ToolUniverse — US environmental facility data.

The U.S. EPA Envirofacts REST service exposes regulated-facility data, including
the Toxics Release Inventory (TRI) and the Facility Registry Service (FRS). These
tools query the two validated facility tables by state (and optional city).

API: https://data.epa.gov/dmapservice/{table}/{col}/{val}.../rows/{a}:{b}/JSON
     (public, no authentication, US Gov public domain)
"""

from typing import Any, Dict
from urllib.parse import quote

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

# EPA's current Envirofacts Data Service API documentation names this service
# "dmapservice" throughout and never mentions the older "efservice" path. The
# two answered byte-identical bodies for the same path when last compared
# (2026-12-28), and "efservice" carries no deprecation notice, so this is the
# documented name rather than a working one replacing a broken one.
EFSERVICE = "https://data.epa.gov/dmapservice"


def _clean(value: Any) -> Any:
    """Normalise Envirofacts' 'NA'/empty sentinels to None."""
    if value is None:
        return None
    if isinstance(value, str) and value.strip().upper() in ("", "NA"):
        return None
    return value


class _EnvirofactsBase(BaseTool):
    table = ""
    state_col = ""
    city_col = "city_name"

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.fields = tool_config.get("fields", {}) or {}
        self.timeout = self.fields.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        # A config can opt into a single-column lookup mode (e.g. query the
        # tri_reporting_form table by tri_facility_id) by declaring a
        # "lookup_column" in its "fields". When absent, fall back to the
        # original state/city facility-search behavior.
        if self.fields.get("lookup_column"):
            return self._run_lookup(arguments)
        return self._run_state_search(arguments)

    def _run_lookup(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        table = self.fields.get("table") or self.table
        column = self.fields["lookup_column"]
        param = self.fields.get("lookup_param", column)
        value = (arguments.get(param) or "").strip()
        if not value:
            return {
                "status": "error",
                "error": f"'{param}' is required",
            }
        try:
            limit = max(1, min(int(arguments.get("limit") or 10), 100))
        except (TypeError, ValueError):
            limit = 10
        try:
            offset = max(0, int(arguments.get("offset") or 0))
        except (TypeError, ValueError):
            offset = 0

        filter_path = f"{EFSERVICE}/{table}/{column}/{quote(value)}"
        path = f"{filter_path}/rows/{offset}:{offset + limit - 1}/JSON"

        total = self._fetch_count(filter_path)
        rows = self._fetch(path)
        if isinstance(rows, dict) and rows.get("status") == "error":
            return rows
        next_offset = offset + len(rows)
        total_is_exact = total is not None
        if total is None:
            total = next_offset
        has_more = next_offset < total if total_is_exact else len(rows) == limit
        return {
            "status": "success",
            "data": [self._summarize(r) for r in rows if isinstance(r, dict)],
            "metadata": {
                "total_results": total,
                "total_is_exact": total_is_exact,
                "returned": len(rows),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "table": table,
                "query": {param: value},
                "source": "EPA Envirofacts",
            },
        }

    def _run_state_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        state = (arguments.get("state") or "").strip().upper()
        if not state:
            return {
                "status": "error",
                "error": "'state' (2-letter code, e.g. 'CA') is required",
            }
        # Fix-R15C-2: a full state name (e.g. "Louisiana") doesn't match
        # any row in Envirofacts' 2-letter state_code column, so it
        # silently returns an empty result set indistinguishable from "this
        # state genuinely has zero facilities" -- confirmed live the same
        # state has hundreds of real rows under its actual 2-letter code
        # ("LA"). Reject non-2-letter input instead of querying it.
        if len(state) != 2 or not state.isalpha():
            return {
                "status": "error",
                "error": (
                    f"'state' must be a 2-letter US state code (e.g. 'CA', 'TX'), "
                    f"got {arguments.get('state')!r}"
                ),
            }
        city = (arguments.get("city") or "").strip()
        try:
            limit = max(1, min(int(arguments.get("limit") or 10), 100))
        except (TypeError, ValueError):
            limit = 10
        try:
            offset = max(0, int(arguments.get("offset") or 0))
        except (TypeError, ValueError):
            offset = 0

        filter_path = f"{EFSERVICE}/{self.table}/{self.state_col}/{quote(state)}"
        if city:
            filter_path += f"/{self.city_col}/{quote(city.upper())}"
        path = f"{filter_path}/rows/{offset}:{offset + limit - 1}/JSON"

        total = self._fetch_count(filter_path)
        rows = self._fetch(path)
        if isinstance(rows, dict) and rows.get("status") == "error":
            return rows
        next_offset = offset + len(rows)
        total_is_exact = total is not None
        if total is None:
            total = next_offset
        has_more = next_offset < total if total_is_exact else len(rows) == limit
        return {
            "status": "success",
            "data": [self._summarize(r) for r in rows if isinstance(r, dict)],
            "metadata": {
                "total_results": total,
                "total_is_exact": total_is_exact,
                "returned": len(rows),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "table": self.table,
                "query": {"state": state, "city": city or None},
                "source": "EPA Envirofacts",
            },
        }

    def _fetch(self, path: str) -> Any:
        try:
            resp = requests.get(
                path, headers={"Accept": "application/json"}, timeout=self.timeout
            )
            resp.raise_for_status()
            rows = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"EPA Envirofacts request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"EPA Envirofacts request failed: {e}"}
        except ValueError:
            return {
                "status": "error",
                "error": "EPA Envirofacts returned a non-JSON response",
            }

        if not isinstance(rows, list):
            return []
        return rows

    def _fetch_count(self, filter_path: str) -> int | None:
        """Return Envirofacts' exact count without failing an otherwise valid page."""
        count_rows = self._fetch(f"{filter_path}/count/JSON")
        if (
            isinstance(count_rows, list)
            and count_rows
            and isinstance(count_rows[0], dict)
        ):
            raw_count = count_rows[0].get("TOTALQUERYRESULTS")
            try:
                return int(raw_count)
            except (TypeError, ValueError):
                pass
        return None

    @staticmethod
    def _summarize(
        r: Dict[str, Any],
    ) -> Dict[str, Any]:  # pragma: no cover - overridden
        return r


@register_tool("EPATRIFacilitiesTool")
class EPATRIFacilitiesTool(_EnvirofactsBase):
    """EPA Toxics Release Inventory (TRI) data via Envirofacts.

    Default mode searches TRI facilities by state/city. A config can set
    ``fields.row_kind = "reporting_form"`` (with ``fields.lookup_column =
    "tri_facility_id"``) to instead return the per-facility, per-chemical,
    per-year TRI reporting forms for one facility.
    """

    table = "tri_facility"
    state_col = "state_abbr"

    def _summarize(self, r: Dict[str, Any]) -> Dict[str, Any]:
        if self.fields.get("row_kind") == "reporting_form":
            return self._summarize_reporting_form(r)
        return self._summarize_facility(r)

    @staticmethod
    def _summarize_facility(r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "tri_facility_id": r.get("tri_facility_id"),
            "facility_name": r.get("facility_name"),
            "street_address": r.get("street_address"),
            "city": r.get("city_name"),
            "county": r.get("county_name"),
            "state": r.get("state_abbr"),
            "zip_code": r.get("zip_code"),
            "epa_region": r.get("region"),
            "closed": r.get("fac_closed_ind"),
            # Where the facility is, who owns it, and how to find its full FRS
            # record -- all answered by Envirofacts and all previously dropped.
            # pref_latitude/pref_longitude are the preferred decimal-degree
            # coordinates (longitude is reported as degrees West, i.e. a
            # positive value in the Americas); fac_latitude/fac_longitude are a
            # packed DDMMSS integer, so the pref_* pair is surfaced instead.
            "latitude": r.get("pref_latitude"),
            "longitude": r.get("pref_longitude"),
            "parent_company": _clean(r.get("standardized_parent_company"))
            or _clean(r.get("parent_co_name")),
            # epa_registry_id is the FRS Registry ID -- the join key into the
            # Facility Registry Service record that EPA_search_frs_facilities
            # returns as `registry_id`. (frs_id is null on nearly every row.)
            "frs_registry_id": r.get("epa_registry_id"),
        }

    @staticmethod
    def _summarize_reporting_form(r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "tri_facility_id": r.get("tri_facility_id"),
            "tri_chem_id": r.get("tri_chem_id"),
            "chemical_name": r.get("cas_chem_name") or r.get("generic_chem_name"),
            "reporting_year": r.get("reporting_year"),
            "form_type": r.get("form_type_ind"),
            "max_amount_code": r.get("max_amount_of_chem"),
            "one_time_release_qty": r.get("one_time_release_qty"),
            "production_ratio": r.get("production_ratio"),
            "federal_facility": r.get("federal_fac_ind"),
            "trade_secret": r.get("trade_secret_ind"),
            "doc_ctrl_num": r.get("doc_ctrl_num"),
        }


@register_tool("EPAFRSFacilitiesTool")
class EPAFRSFacilitiesTool(_EnvirofactsBase):
    """Search EPA Facility Registry Service (FRS) facility sites by state/city."""

    table = "frs_facility_site"
    state_col = "state_code"
    city_col = "city_name"

    @staticmethod
    def _summarize(r: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "facility_name": r.get("std_name") or r.get("std_base_name"),
            "address": r.get("std_full_address") or r.get("location_address"),
            "city": r.get("std_city_name") or r.get("city_name"),
            # Fix-R3D-002: state_name is a separate, unreliable column that
            # frequently doesn't match the state a row was actually filtered
            # on; state_code is the 2-letter field the query itself filters
            # by (self.state_col), so it's the only field guaranteed to be
            # consistent with the requested state. Likewise registry_id (not
            # parent_registry_id, which is null for nearly every row) is the
            # real FRS identifier confirmed present in live API responses.
            "state": r.get("state_code"),
            # ZIP, county and EPA region are standard address fields that
            # Envirofacts answers and the sibling TRI search already returns;
            # site_type_name says whether the site is stationary, a vessel, etc.
            # All four were dropped here. std_* are the FRS-standardised forms.
            "zip_code": r.get("std_postal_code") or r.get("postal_code"),
            "county": r.get("std_county_name") or r.get("county_name"),
            "epa_region": r.get("epa_region_code"),
            "site_type": r.get("site_type_name"),
            "registry_id": r.get("registry_id"),
            "federal_facility": r.get("federal_facility_code"),
            "tribal_land": r.get("tribal_land_name"),
        }
