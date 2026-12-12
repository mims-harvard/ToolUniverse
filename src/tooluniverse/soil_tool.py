"""Soil / pedology data at a geographic point.

Two keyless public resources, previously uncovered by ToolUniverse:

* ISRIC SoilGrids v2.0 (``rest.isric.org/soilgrids/v2.0``) -- global, machine
  -learning predicted soil properties and WRB soil-type probabilities on a
  250 m grid. de Sousa et al., SOIL 7:217-240 (2021). CC-BY 4.0.
* USDA Soil Data Access / SSURGO (``sdmdataaccess.sc.egov.usda.gov``) --
  survey-grade, field-mapped US soil map units with named soil series and
  USDA Soil Taxonomy classification. Public domain, US only.

SoilGrids returns each property as an integer scaled by a ``d_factor`` with a
``mapped_units`` and a ``target_units`` label; this wrapper keeps the raw
integer and also reports ``value = raw / d_factor`` in the target units so the
number is directly interpretable (e.g. phh2o mapped 65 -> pH 6.5, clay mapped
291 g/kg -> 29.1 %). Nothing from the upstream ``unit_measure`` block is
dropped. Checked live 2026-12-12.
"""

from typing import Any, Dict, List, Tuple

import requests

from .base_tool import BaseTool
from .http_utils import upstream_reason_suffix
from .tool_registry import register_tool

SOILGRIDS_URL = "https://rest.isric.org/soilgrids/v2.0"
SDA_URL = "https://sdmdataaccess.sc.egov.usda.gov/Tabular/post.rest"
TIMEOUT = 30

# Standard SoilGrids properties requested when the caller names none.
# ocd/ocs (carbon density/stock) and wv0010/wv0033/wv1500 (water content) are
# valid but omitted from the default because ocs uses a single 0-30cm depth;
# request them explicitly via the `properties` argument.
DEFAULT_PROPERTIES = [
    "bdod",
    "cec",
    "cfvo",
    "clay",
    "nitrogen",
    "phh2o",
    "sand",
    "silt",
    "soc",
]
ALL_PROPERTIES = DEFAULT_PROPERTIES + [
    "ocd",
    "ocs",
    "wv0010",
    "wv0033",
    "wv1500",
]
DEFAULT_DEPTHS = [
    "0-5cm",
    "5-15cm",
    "15-30cm",
    "30-60cm",
    "60-100cm",
    "100-200cm",
]
VALUE_OPTIONS = ["mean", "Q0.05", "Q0.5", "Q0.95", "uncertainty"]
# Human-friendly units where SoilGrids reports a dimensionless target ("-"/"").
UNIT_HINT = {"phh2o": "pH"}


def _as_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [v.strip() for v in value.replace("|", ",").split(",") if v.strip()]
    if isinstance(value, (list, tuple)):
        return [str(v).strip() for v in value if str(v).strip()]
    return [str(value).strip()]


def _valid_lonlat(arguments: Dict[str, Any]) -> Tuple[Any, Any, str]:
    try:
        lon = float(arguments.get("lon"))
        lat = float(arguments.get("lat"))
    except (TypeError, ValueError):
        return (
            None,
            None,
            "lon and lat are required decimal degrees, e.g. lon=-93.6, lat=42.0.",
        )
    if not -180 <= lon <= 180:
        return None, None, f"lon {lon} is out of range (-180 to 180)."
    if not -90 <= lat <= 90:
        return None, None, f"lat {lat} is out of range (-90 to 90)."
    return lon, lat, ""


@register_tool("SoilGridsTool")
class SoilGridsTool(BaseTool):
    """ISRIC SoilGrids v2.0 point queries (properties and WRB classification)."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", TIMEOUT)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = (arguments.get("operation") or "").strip()
        if operation == "properties":
            return self._properties(arguments)
        if operation == "classification":
            return self._classification(arguments)
        return {
            "status": "error",
            "error": "operation must be 'properties' or 'classification'.",
        }

    def _get(self, path: str, params: List[Tuple[str, Any]]) -> Dict[str, Any]:
        response = requests.get(
            f"{SOILGRIDS_URL}/{path}",
            params=params,
            headers={"accept": "application/json"},
            timeout=self.timeout,
        )
        if response.status_code != 200:
            raise _UpstreamError(
                f"SoilGrids returned HTTP {response.status_code}"
                f"{upstream_reason_suffix(response)}",
                retryable=response.status_code in (429, 500, 502, 503, 504),
            )
        return response.json()

    def _properties(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        lon, lat, err = _valid_lonlat(arguments)
        if err:
            return {"status": "error", "error": err}

        props = _as_list(arguments.get("properties")) or list(DEFAULT_PROPERTIES)
        bad = [p for p in props if p not in ALL_PROPERTIES]
        if bad:
            return {
                "status": "error",
                "error": f"Unknown propert(y/ies) {bad}. Valid: {ALL_PROPERTIES}.",
            }
        depths = _as_list(arguments.get("depths")) or list(DEFAULT_DEPTHS)
        values = _as_list(arguments.get("values")) or ["mean"]
        bad_v = [v for v in values if v not in VALUE_OPTIONS]
        if bad_v:
            return {
                "status": "error",
                "error": f"Unknown value(s) {bad_v}. Valid: {VALUE_OPTIONS}.",
            }

        params: List[Tuple[str, Any]] = [("lon", lon), ("lat", lat)]
        params += [("property", p) for p in props]
        params += [("depth", d) for d in depths]
        params += [("value", v) for v in values]

        try:
            payload = self._get("properties/query", params)
        except _UpstreamError as e:
            return _err(e)
        except requests.exceptions.Timeout:
            return _timeout("SoilGrids")
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"SoilGrids request failed: {e}",
                "retryable": True,
            }
        except ValueError:
            return {
                "status": "error",
                "error": "SoilGrids returned a non-JSON response.",
                "retryable": True,
            }

        layers = (payload.get("properties") or {}).get("layers") or []
        records: List[Dict[str, Any]] = []
        unit_blocks: Dict[str, Any] = {}
        for layer in layers:
            name = layer.get("name")
            um = layer.get("unit_measure") or {}
            unit_blocks[name] = um
            d_factor = um.get("d_factor") or 1
            target = um.get("target_units") or ""
            mapped = um.get("mapped_units") or ""
            unit = UNIT_HINT.get(name) or (
                target if target not in ("", "-") else mapped
            )
            for depth in layer.get("depths") or []:
                rng = depth.get("range") or {}
                for stat, raw in (depth.get("values") or {}).items():
                    converted = None
                    if isinstance(raw, (int, float)):
                        converted = raw / d_factor if d_factor else raw
                    records.append(
                        {
                            "property": name,
                            "depth": depth.get("label"),
                            "top_depth_cm": rng.get("top_depth"),
                            "bottom_depth_cm": rng.get("bottom_depth"),
                            "statistic": stat,
                            "value": converted,
                            "unit": unit,
                            "raw_value": raw,
                            "mapped_unit": mapped,
                            "d_factor": d_factor,
                        }
                    )

        if not records:
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "ISRIC SoilGrids v2.0 (properties/query)",
                    "longitude": lon,
                    "latitude": lat,
                    "note": "SoilGrids returned no predicted values for this point "
                    "(it may be over water, ice, or outside the modelled land mask).",
                },
            }
        return {
            "status": "success",
            "data": records,
            "metadata": {
                "source": "ISRIC SoilGrids v2.0 (properties/query), CC-BY 4.0",
                "longitude": lon,
                "latitude": lat,
                "properties_requested": props,
                "depths_requested": depths,
                "statistics_requested": values,
                "unit_measure": unit_blocks,
                "value_note": "value = raw_value / d_factor, expressed in the "
                "property's target units (e.g. phh2o 65 -> pH 6.5, clay 291 g/kg "
                "-> 29.1 %).",
            },
        }

    def _classification(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        lon, lat, err = _valid_lonlat(arguments)
        if err:
            return {"status": "error", "error": err}
        number_classes = arguments.get("number_classes")
        if isinstance(number_classes, bool) or not isinstance(number_classes, int):
            number_classes = 5
        number_classes = max(0, min(number_classes, 30))

        params: List[Tuple[str, Any]] = [
            ("lon", lon),
            ("lat", lat),
            ("number_classes", number_classes),
        ]
        try:
            payload = self._get("classification/query", params)
        except _UpstreamError as e:
            return _err(e)
        except requests.exceptions.Timeout:
            return _timeout("SoilGrids")
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"SoilGrids request failed: {e}",
                "retryable": True,
            }
        except ValueError:
            return {
                "status": "error",
                "error": "SoilGrids returned a non-JSON response.",
                "retryable": True,
            }

        most_probable = payload.get("wrb_class_name")
        probs = payload.get("wrb_class_probability") or []
        distribution = [
            {"wrb_class": entry[0], "probability_pct": entry[1]}
            for entry in probs
            if isinstance(entry, (list, tuple)) and len(entry) == 2
        ]
        if most_probable is None and not distribution:
            return {
                "status": "success",
                "data": {"most_probable_class": None, "probability_distribution": []},
                "metadata": {
                    "source": "ISRIC SoilGrids v2.0 (classification/query)",
                    "longitude": lon,
                    "latitude": lat,
                    "note": "No WRB soil-type prediction for this point "
                    "(it may be over water, ice, or outside the modelled land mask).",
                },
            }
        return {
            "status": "success",
            "data": {
                "most_probable_class": most_probable,
                "most_probable_value": payload.get("wrb_class_value"),
                "probability_distribution": distribution,
            },
            "metadata": {
                "source": "ISRIC SoilGrids v2.0 (classification/query), CC-BY 4.0",
                "longitude": lon,
                "latitude": lat,
                "classification_system": "IUSS WRB (World Reference Base) Reference Soil Groups",
                "number_classes_requested": number_classes,
                "probability_note": "Probabilities are percentages (0-100) over "
                "the WRB Reference Soil Groups; they need not sum to 100 because "
                "only the top classes are returned.",
            },
        }


@register_tool("USDASoilDataAccessTool")
class USDASoilDataAccessTool(BaseTool):
    """USDA Soil Data Access (SSURGO) point query -- named US soil series + taxonomy."""

    COLUMNS = [
        "mukey",
        "muname",
        "cokey",
        "compname",
        "comppct_r",
        "majcompflag",
        "taxclname",
        "taxorder",
        "taxsuborder",
        "taxgrtgroup",
        "taxsubgrp",
        "drainagecl",
        "hydgrp",
    ]

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", TIMEOUT)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        lon, lat, err = _valid_lonlat(arguments)
        if err:
            return {"status": "error", "error": err}
        top_n = arguments.get("max_components")
        if isinstance(top_n, bool) or not isinstance(top_n, int):
            top_n = 10
        top_n = max(1, min(top_n, 50))

        cols = ", ".join(
            f"c.{c}" if c not in ("mukey", "muname") else f"mu.{c}"
            for c in self.COLUMNS
        )
        query = (
            f"SELECT TOP {top_n} {cols} "
            f"FROM SDA_Get_Mukey_from_intersection_with_WktWgs84('point({lon} {lat})') AS p "
            "INNER JOIN mapunit mu ON mu.mukey = p.mukey "
            "INNER JOIN component c ON c.mukey = mu.mukey "
            "ORDER BY c.comppct_r DESC"
        )
        try:
            response = requests.post(
                SDA_URL,
                json={"format": "JSON+COLUMNNAME", "query": query},
                headers={
                    "Content-Type": "application/json",
                    "accept": "application/json",
                },
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return _timeout("USDA Soil Data Access")
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"USDA Soil Data Access request failed: {e}",
                "retryable": True,
            }

        if response.status_code != 200:
            return {
                "status": "error",
                "error": f"USDA Soil Data Access returned HTTP {response.status_code}"
                f"{upstream_reason_suffix(response)}",
                "retryable": response.status_code in (429, 500, 502, 503, 504),
            }
        try:
            payload = response.json()
        except ValueError:
            return {
                "status": "error",
                "error": "USDA Soil Data Access returned a non-JSON response "
                "(the query may have been rejected).",
                "retryable": True,
            }

        table = payload.get("Table") if isinstance(payload, dict) else None
        no_data = {
            "status": "success",
            "data": [],
            "metadata": {
                "source": "USDA Soil Data Access / SSURGO",
                "longitude": lon,
                "latitude": lat,
                "note": "No SSURGO map unit intersects this point. SSURGO covers "
                "the United States and its territories only; the point may be "
                "outside the US or in an unmapped area.",
            },
        }
        if not table or len(table) < 2:
            return no_data
        header = table[0]
        components = [dict(zip(header, row)) for row in table[1:]]
        # Normalise the dominant-component percentage to a number.
        for comp in components:
            pct = comp.get("comppct_r")
            if isinstance(pct, str) and pct.isdigit():
                comp["comppct_r"] = int(pct)

        return {
            "status": "success",
            "data": components,
            "metadata": {
                "source": "USDA Soil Data Access / SSURGO (public domain)",
                "longitude": lon,
                "latitude": lat,
                "map_unit": components[0].get("muname"),
                "dominant_component": components[0].get("compname"),
                "field_note": "comppct_r is the representative percent of the map "
                "unit occupied by the component; taxclname is the full USDA Soil "
                "Taxonomy family, taxorder..taxsubgrp the classification hierarchy, "
                "drainagecl the natural drainage class and hydgrp the hydrologic group.",
            },
        }


def _err(e: "_UpstreamError") -> Dict[str, Any]:
    result = {"status": "error", "error": str(e)}
    if e.retryable:
        result["retryable"] = True
    return result


def _timeout(name: str) -> Dict[str, Any]:
    return {
        "status": "error",
        "error": f"{name} did not answer within {TIMEOUT}s.",
        "retryable": True,
    }


class _UpstreamError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable
