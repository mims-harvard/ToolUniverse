"""US facility greenhouse gas emissions from the EPA GHGRP (Envirofacts).

Wraps the EPA Envirofacts RESTful data service (data.epa.gov/efservice) over
the Greenhouse Gas Reporting Program (GHGRP), which collects annual
greenhouse-gas emissions reported by large US facilities (power plants,
refineries, chemical plants, landfills, universities, etc.). The service is
keyless and returns JSON.

Two operations (``fields.operation``):

* ``search`` queries ``PUB_DIM_FACILITY`` to find facilities by state, name
  substring, reporting year, ZIP or NAICS industry code, returning each
  facility's GHGRP ``facility_id`` and location/industry metadata.
* ``emissions`` queries the ``V_GHG_EMITTER_SUBPART`` view for one
  ``facility_id`` (optionally one year), returning the per-subpart, per-gas
  CO2-equivalent emissions and summing them into per-year facility totals.

Checked live 2026-12-12: data spans reporting years 2010-2023. CO2e values are
in metric tons CO2-equivalent; ``ghg_quantity`` is the raw gas mass.

efservice URL grammar used here:
``/{TABLE}/{COLUMN}/{VALUE}/.../ROWS/{start}:{end}/JSON`` with the ``CONTAINING``
operator for substring matching, e.g. ``/FACILITY_NAME/CONTAINING/UNIVERSITY``.
"""

from collections import defaultdict
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import requests

from .base_tool import BaseTool
from .http_utils import upstream_reason_suffix
from .tool_registry import register_tool

EFSERVICE_URL = "https://data.epa.gov/efservice"
DEFAULT_LIMIT = 50
MAX_LIMIT = 500
MAX_EMISSION_ROWS = 2000


@register_tool("EPAGHGRPTool")
class EPAGHGRPTool(BaseTool):
    """EPA GHGRP facility search / facility emissions via Envirofacts efservice."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "search")
        self.timeout = tool_config.get("timeout", 30)

    def _get(self, path: str) -> Any:
        response = requests.get(
            f"{EFSERVICE_URL}{path}/JSON",
            headers={"Accept": "application/json"},
            timeout=self.timeout,
        )
        if response.status_code != 200:
            raise _UpstreamError(
                f"EPA Envirofacts returned HTTP {response.status_code}"
                f"{upstream_reason_suffix(response)}",
                retryable=response.status_code in (429, 500, 502, 503, 504),
            )
        return response.json()

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if self.operation == "emissions":
                return self._emissions(arguments)
            return self._search(arguments)
        except _UpstreamError as e:
            result = {"status": "error", "error": str(e)}
            if e.retryable:
                result["retryable"] = True
            return result
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"EPA Envirofacts did not answer within {self.timeout}s.",
                "retryable": True,
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"EPA Envirofacts request failed: {e}",
                "retryable": True,
            }
        except ValueError:
            return {
                "status": "error",
                "error": "EPA Envirofacts returned a non-JSON response (the "
                "service sometimes returns an HTML error page under load).",
                "retryable": True,
            }

    # ---- search -----------------------------------------------------------
    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        segments: List[str] = []
        state = arguments.get("state")
        name = arguments.get("facility_name_contains")
        year = arguments.get("year")
        zip_code = arguments.get("zip_code")
        naics = arguments.get("naics_code")

        if state is not None:
            state = str(state).strip().upper()
            if len(state) != 2 or not state.isalpha():
                return {
                    "status": "error",
                    "error": f"state '{state}' must be a 2-letter US code "
                    "(e.g. 'CA', 'TX').",
                }
            segments.append(f"/STATE/{state}")
        if name is not None and str(name).strip():
            segments.append(f"/FACILITY_NAME/CONTAINING/{quote(str(name).strip())}")
        if year is not None:
            yr = self._valid_year(year)
            if yr is None:
                return self._year_error(year)
            segments.append(f"/YEAR/{yr}")
        if zip_code is not None and str(zip_code).strip():
            segments.append(f"/ZIP/{quote(str(zip_code).strip())}")
        if naics is not None and str(naics).strip():
            segments.append(f"/NAICS_CODE/{quote(str(naics).strip())}")

        if not segments:
            return {
                "status": "error",
                "error": "At least one filter is required (state, "
                "facility_name_contains, year, zip_code or naics_code) to avoid "
                "returning the entire facility list.",
            }

        limit = self._valid_limit(arguments.get("limit"))
        path = "/PUB_DIM_FACILITY" + "".join(segments) + f"/ROWS/0:{limit - 1}"
        rows = self._get(path)
        if not isinstance(rows, list):
            rows = []

        facilities = [
            {
                "facility_id": r.get("facility_id"),
                "facility_name": r.get("facility_name"),
                "year": r.get("year"),
                "city": r.get("city"),
                "state": r.get("state"),
                "state_name": r.get("state_name"),
                "zip": r.get("zip"),
                "county": r.get("county"),
                "county_fips": r.get("county_fips"),
                "address1": r.get("address1"),
                "address2": r.get("address2"),
                "latitude": r.get("latitude"),
                "longitude": r.get("longitude"),
                "naics_code": r.get("naics_code"),
                "reported_industry_types": r.get("reported_industry_types"),
                "reported_subparts": r.get("reported_subparts"),
                "facility_types": r.get("facility_types"),
                "parent_company": r.get("parent_company"),
                "frs_id": r.get("frs_id"),
                "eggrt_facility_id": r.get("eggrt_facility_id"),
            }
            for r in rows
        ]
        metadata = {
            "source": "EPA Envirofacts GHGRP (PUB_DIM_FACILITY)",
            "table": "PUB_DIM_FACILITY",
            "result_count": len(facilities),
            "limit": limit,
            "note": (
                "A facility appears once per reporting year it reported; filter "
                "by year to deduplicate. Use facility_id with "
                "EPA_GHGRP_get_facility_emissions for emission amounts."
            ),
        }
        if len(facilities) == limit:
            metadata["truncation_note"] = (
                f"Exactly {limit} rows returned; more may exist. Raise limit "
                f"(up to {MAX_LIMIT}) or narrow the filters."
            )
        return {"status": "success", "data": facilities, "metadata": metadata}

    # ---- emissions --------------------------------------------------------
    def _emissions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        facility_id = arguments.get("facility_id")
        if facility_id is None or not str(facility_id).strip():
            return {
                "status": "error",
                "error": "facility_id is required (the GHGRP facility id, e.g. "
                "1004756). Find it with EPA_GHGRP_search_facilities.",
            }
        facility_id = str(facility_id).strip()
        if not facility_id.isdigit():
            return {
                "status": "error",
                "error": f"facility_id '{facility_id}' must be numeric "
                "(e.g. 1004756).",
            }
        segments = [f"/FACILITY_ID/{facility_id}"]
        year = arguments.get("year")
        if year is not None:
            yr = self._valid_year(year)
            if yr is None:
                return self._year_error(year)
            segments.append(f"/YEAR/{yr}")

        path = (
            "/V_GHG_EMITTER_SUBPART"
            + "".join(segments)
            + f"/ROWS/0:{MAX_EMISSION_ROWS - 1}"
        )
        rows = self._get(path)
        if not isinstance(rows, list):
            rows = []
        if not rows:
            return {
                "status": "success",
                "data": {"facility": None, "subpart_emissions": [], "yearly_totals": []},
                "metadata": {
                    "source": "EPA Envirofacts GHGRP (V_GHG_EMITTER_SUBPART)",
                    "facility_id": facility_id,
                    "note": "No GHGRP subpart emissions found for this facility"
                    + (f" in year {year}." if year is not None else ". The "
                       "facility_id may not exist or may not have reported."),
                },
            }

        first = rows[0]
        facility = {
            "facility_id": first.get("facility_id"),
            "facility_name": first.get("facility_name"),
            "address1": first.get("address1"),
            "address2": first.get("address2"),
            "city": first.get("city"),
            "state": first.get("state"),
            "state_name": first.get("state_name"),
            "zip": first.get("zip"),
            "county": first.get("county"),
            "county_fips": first.get("county_fips"),
            "latitude": first.get("latitude"),
            "longitude": first.get("longitude"),
        }
        subpart_emissions = [
            {
                "year": r.get("year"),
                "subpart_name": r.get("subpart_name"),
                "subpart_category": r.get("subpart_category"),
                "subpart_type": r.get("subpart_type"),
                "gas_code": r.get("gas_code"),
                "gas_name": r.get("gas_name"),
                "co2e_emission": r.get("co2e_emission"),
                "ghg_quantity": r.get("ghg_quantity"),
            }
            for r in rows
        ]
        totals: Dict[Any, float] = defaultdict(float)
        for r in rows:
            val = r.get("co2e_emission")
            if isinstance(val, (int, float)):
                totals[r.get("year")] += val
        yearly_totals = [
            {"year": yr, "total_co2e_emission": round(total, 3)}
            for yr, total in sorted(
                totals.items(), key=lambda kv: (kv[0] is None, kv[0])
            )
        ]
        metadata = {
            "source": "EPA Envirofacts GHGRP (V_GHG_EMITTER_SUBPART)",
            "table": "V_GHG_EMITTER_SUBPART",
            "facility_id": facility_id,
            "units": "metric tons CO2-equivalent (co2e_emission); "
            "gas-specific mass for ghg_quantity",
            "row_count": len(subpart_emissions),
            "note": (
                "total_co2e_emission sums reported subpart/gas CO2e per year. "
                "This can differ from EPA FLIGHT's headline facility total, "
                "which treats biogenic CO2 and some subparts differently."
            ),
        }
        if len(rows) == MAX_EMISSION_ROWS:
            metadata["truncation_note"] = (
                f"Hit the {MAX_EMISSION_ROWS}-row cap; totals may be incomplete. "
                "Filter by year to reduce rows."
            )
        return {
            "status": "success",
            "data": {
                "facility": facility,
                "subpart_emissions": subpart_emissions,
                "yearly_totals": yearly_totals,
            },
            "metadata": metadata,
        }

    # ---- helpers ----------------------------------------------------------
    @staticmethod
    def _valid_year(year: Any) -> Optional[int]:
        try:
            if isinstance(year, bool):
                return None
            yr = int(year)
        except (TypeError, ValueError):
            return None
        if 2000 <= yr <= 2100:
            return yr
        return None

    @staticmethod
    def _year_error(year: Any) -> Dict[str, Any]:
        return {
            "status": "error",
            "error": f"year '{year}' must be a 4-digit reporting year "
            "(GHGRP data spans 2010-2023).",
        }

    @staticmethod
    def _valid_limit(limit: Any) -> int:
        if isinstance(limit, bool) or not isinstance(limit, int):
            return DEFAULT_LIMIT
        return max(1, min(limit, MAX_LIMIT))


class _UpstreamError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable
