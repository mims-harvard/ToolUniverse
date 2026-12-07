"""UNICEF Data Warehouse (SDMX) tools.

Wraps the public UNICEF SDMX REST API (https://sdmx.data.unicef.org), the
authoritative source for UNICEF global child and maternal health statistics:
child mortality (UN IGME estimates with uncertainty bounds), immunization,
nutrition (stunting/wasting), early childhood development, water and
sanitation, child protection and demography. No authentication required.

One class, three operations selected by ``fields.operation`` in the JSON
config (ToolUniverse injects ``operation`` into ``arguments``):

* ``list_dataflows``  -- browse the ~46 UNICEF datasets (dataflows).
* ``get_dimensions``  -- the ordered key dimensions of a dataflow and the
  codes actually used in it (so a correct data key can be built).
* ``get_data``        -- the observation rows for a dataflow, as clean
  labelled records (code + human label for every dimension), with the
  confidence bounds and metadata UNICEF publishes.
"""

import csv
import io
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

UNICEF_SDMX_BASE = "https://sdmx.data.unicef.org/ws/public/sdmxapi/rest"
_UA = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}
_TIMEOUT = 30


@register_tool("UNICEFSDMXTool")
class UNICEFSDMXTool(BaseTool):
    """Access UNICEF Data Warehouse (SDMX) global child-health statistics."""

    def __init__(self, tool_config):
        super().__init__(tool_config)

    # -- HTTP helpers ---------------------------------------------------
    def _get(self, url: str, params: Optional[Dict[str, Any]] = None):
        """GET a URL. Returns (response, None) or (None, error_envelope)."""
        try:
            resp = requests.get(url, params=params or {}, headers=_UA, timeout=_TIMEOUT)
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"Request to UNICEF SDMX timed out after {_TIMEOUT}s: {url}",
            }
        except requests.exceptions.RequestException as exc:
            return None, {
                "status": "error",
                "error": f"Request to UNICEF SDMX failed: {exc}",
            }
        if resp.status_code == 404:
            return None, {
                "status": "error",
                "error": (
                    "UNICEF SDMX returned 404 (no matching data or unknown "
                    f"dataflow/key). URL: {resp.url}"
                ),
            }
        if resp.status_code >= 400:
            return None, {
                "status": "error",
                "error": (
                    f"UNICEF SDMX returned HTTP {resp.status_code}. URL: {resp.url}"
                ),
            }
        return resp, None

    # -- dispatch -------------------------------------------------------
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation",
            }
        if operation == "list_dataflows":
            return self._list_dataflows(arguments)
        if operation == "get_dimensions":
            return self._get_dimensions(arguments)
        if operation == "get_data":
            return self._get_data(arguments)
        return {
            "status": "error",
            "error": (
                f"Unknown operation '{operation}'. Valid: list_dataflows, "
                "get_dimensions, get_data"
            ),
        }

    # -- operations -----------------------------------------------------
    def _list_dataflows(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        url = f"{UNICEF_SDMX_BASE}/dataflow/UNICEF/"
        resp, err = self._get(url, {"format": "sdmx-json"})
        if err:
            return err
        try:
            payload = resp.json()
            dataflows = payload.get("data", {}).get("dataflows", [])
        except ValueError:
            return {
                "status": "error",
                "error": "UNICEF SDMX returned an unparseable dataflow list.",
            }

        keyword = arguments.get("keyword")
        rows: List[Dict[str, Any]] = []
        for flow in dataflows:
            name = flow.get("name")
            if isinstance(name, dict):  # defensive: localized name map
                name = name.get("en") or next(iter(name.values()), None)
            row = {
                "dataflow_id": flow.get("id"),
                "name": name,
                "version": flow.get("version"),
                "agency_id": flow.get("agencyID"),
                "description": flow.get("description"),
            }
            rows.append(row)

        if keyword:
            kw = str(keyword).lower()
            rows = [
                r
                for r in rows
                if kw in (r.get("name") or "").lower()
                or kw in (r.get("dataflow_id") or "").lower()
            ]

        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "source": "UNICEF Data Warehouse (SDMX)",
                "total_returned": len(rows),
                "keyword": keyword,
                "note": (
                    "Use dataflow_id with get_dimensions and get_data. "
                    "Most dataflows are version '1.0'."
                ),
            },
        }

    def _get_dimensions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        dataflow_id = arguments.get("dataflow_id")
        if not dataflow_id:
            return {
                "status": "error",
                "error": "Missing required parameter: dataflow_id",
            }
        version = arguments.get("version") or "1.0"

        # 1. ordered dimensions from the data structure definition
        dsd_url = f"{UNICEF_SDMX_BASE}/dataflow/UNICEF/{dataflow_id}/{version}"
        resp, err = self._get(
            dsd_url, {"references": "datastructure", "format": "sdmx-json"}
        )
        if err:
            return err
        try:
            payload = resp.json()
            structures = payload.get("data", {}).get("dataStructures", [])
        except ValueError:
            return {
                "status": "error",
                "error": "UNICEF SDMX returned an unparseable data structure.",
            }
        if not structures:
            return {
                "status": "error",
                "error": (
                    f"No data structure found for dataflow '{dataflow_id}' "
                    f"version '{version}'."
                ),
            }
        dim_list = (
            structures[0].get("dataStructureComponents", {}).get("dimensionList", {})
        )
        ordered_dims = sorted(
            dim_list.get("dimensions", []),
            key=lambda d: d.get("position", 0),
        )
        time_dims = dim_list.get("timeDimensions", [])

        # 2. codes actually used in this dataflow (small, dataflow-scoped)
        used_codes: Dict[str, List[str]] = {}
        constraint_url = (
            f"{UNICEF_SDMX_BASE}/availableconstraint/"
            f"UNICEF,{dataflow_id},{version}/all/all/all"
        )
        c_resp, c_err = self._get(
            constraint_url,
            {"references": "none", "mode": "exact", "format": "sdmx-json"},
        )
        if c_resp is not None:  # best effort; absence is not fatal
            try:
                c_payload = c_resp.json()
                constraints = c_payload.get("data", {}).get("contentConstraints", [])
                if constraints:
                    for region in constraints[0].get("cubeRegions", []):
                        for kv in region.get("keyValues", []):
                            used_codes[kv.get("id")] = kv.get("values", [])
            except ValueError:
                pass

        max_codes = 500
        dimensions = []
        for dim in ordered_dims:
            dim_id = dim.get("id")
            values = used_codes.get(dim_id, [])
            truncated = len(values) > max_codes
            dimensions.append(
                {
                    "position": dim.get("position"),
                    "id": dim_id,
                    "codelist": (dim.get("localRepresentation", {}) or {}).get(
                        "enumeration"
                    ),
                    "n_values_in_dataflow": len(values),
                    "values_in_dataflow": values[:max_codes],
                    "values_truncated": truncated,
                }
            )

        key_template = ".".join(d["id"] for d in dimensions)
        return {
            "status": "success",
            "data": {
                "dataflow_id": dataflow_id,
                "version": version,
                "dimensions": dimensions,
                "time_dimension": [t.get("id") for t in time_dims],
                "key_template": key_template,
                "key_hint": (
                    "Build the get_data `key` as dot-separated dimension values "
                    f"in this exact order: {key_template}. Leave a position "
                    "empty to match all (e.g. 'AFG...' = REF_AREA=AFG, rest all). "
                    "Dimension codes (e.g. indicator codes) are resolved to "
                    "human labels in get_data output when labels=both."
                ),
            },
            "metadata": {
                "source": "UNICEF Data Warehouse (SDMX)",
                "codes_capped_at": max_codes,
                "note": (
                    "values_in_dataflow lists only the codes actually present "
                    "in this dataflow. If values_truncated is true, more codes "
                    "exist than shown."
                ),
            },
        }

    def _get_data(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        dataflow_id = arguments.get("dataflow_id")
        if not dataflow_id:
            return {
                "status": "error",
                "error": "Missing required parameter: dataflow_id",
            }
        version = arguments.get("version") or "1.0"
        key = arguments.get("key")
        if not key:
            key = "all"

        top = arguments.get("top")
        if top is None:
            top = 1000
        try:
            top = int(top)
        except (TypeError, ValueError):
            return {"status": "error", "error": "top must be an integer."}
        top = max(1, min(top, 10000))

        params = {"format": "csv", "labels": "both"}
        start_year = arguments.get("start_year")
        end_year = arguments.get("end_year")
        if start_year is not None:
            params["startPeriod"] = str(start_year)
        if end_year is not None:
            params["endPeriod"] = str(end_year)

        url = f"{UNICEF_SDMX_BASE}/data/UNICEF,{dataflow_id},{version}/{key}"
        resp, err = self._get(url, params)
        if err:
            return err

        text = resp.text
        if not text.strip():
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "UNICEF Data Warehouse (SDMX)",
                    "count": 0,
                    "total_available": 0,
                    "truncated": False,
                    "request_url": resp.url,
                    "note": "No observations matched the query.",
                },
            }

        try:
            reader = csv.DictReader(io.StringIO(text))
            all_rows = [dict(r) for r in reader]
        except csv.Error as exc:
            return {
                "status": "error",
                "error": f"Failed to parse UNICEF SDMX CSV response: {exc}",
            }

        total = len(all_rows)
        rows = all_rows[:top]
        truncated = total > top
        metadata = {
            "source": "UNICEF Data Warehouse (SDMX)",
            "dataflow_id": dataflow_id,
            "version": version,
            "key": key,
            "count": len(rows),
            "total_available": total,
            "truncated": truncated,
            "request_url": resp.url,
        }
        if truncated:
            metadata["truncation_note"] = (
                f"Returned the first {top} of {total} observation rows. Narrow "
                "the result with a more specific `key` (e.g. a single REF_AREA "
                "country or INDICATOR code), a start_year/end_year range, or a "
                "larger `top` (max 10000)."
            )
        return {"status": "success", "data": rows, "metadata": metadata}
