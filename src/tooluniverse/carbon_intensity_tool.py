"""UK (Great Britain) electricity grid carbon intensity and generation mix.

Wraps the National Grid ESO Carbon Intensity API (api.carbonintensity.org.uk),
the official source for the carbon intensity (gCO2/kWh) of the GB electricity
grid and the half-hourly generation fuel mix. The API is keyless, returns JSON
and reports all datetimes in UTC (ISO 8601, e.g. ``2024-06-01T12:00Z``).

Checked live 2026-12-12:

* ``/intensity/date/{date}`` returns the 48 half-hour settlement periods of a
  day, each with ``forecast`` and ``actual`` intensity (gCO2/kWh) and an
  ``index`` band (very low / low / moderate / high / very high). ``actual`` is
  null for periods in the future.
* ``/intensity/{from}/{to}`` returns the same records for a datetime range
  (upstream caps the range at 14 days).
* ``/generation/{from}/{to}`` returns the generation mix per half hour as a
  list of ``{fuel, perc}`` across biomass, coal, imports, gas, nuclear, other,
  hydro, solar and wind (upstream caps the range at ~30 days).
* With no date/range the current half hour is returned.
"""

import re
from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .http_utils import upstream_reason_suffix
from .tool_registry import register_tool

BASE_URL = "https://api.carbonintensity.org.uk"
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DATETIME = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$")


@register_tool("CarbonIntensityTool")
class CarbonIntensityTool(BaseTool):
    """GB grid carbon intensity or generation mix from the ESO API.

    ``fields.resource`` selects ``"intensity"`` or ``"generation"``.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        self.resource = fields.get("resource", "intensity")
        self.timeout = tool_config.get("timeout", 30)

    def _get(self, path: str) -> Any:
        response = requests.get(
            f"{BASE_URL}{path}",
            headers={"Accept": "application/json"},
            timeout=self.timeout,
        )
        if response.status_code != 200:
            raise _UpstreamError(
                f"Carbon Intensity API returned HTTP {response.status_code}"
                f"{upstream_reason_suffix(response)}",
                retryable=response.status_code in (429, 500, 502, 503, 504),
            )
        return response.json()

    @staticmethod
    def _norm_datetime(value: str) -> str:
        """Accept 'YYYY-MM-DDTHH:MMZ' or 'YYYY-MM-DD'; normalise to the API form."""
        value = value.strip()
        if _DATE.match(value):
            return f"{value}T00:00Z"
        return value

    def _build_path(self, arguments: Dict[str, Any]) -> Any:
        date = arguments.get("date")
        start = arguments.get("start")
        end = arguments.get("end")

        if date is not None:
            date = str(date).strip()
            if not _DATE.match(date):
                return {
                    "status": "error",
                    "error": f"date '{date}' is not YYYY-MM-DD (e.g. '2024-06-01').",
                }
            if self.resource == "intensity":
                return f"/intensity/date/{date}"
            # generation has no /date endpoint; expand to the full UTC day.
            return f"/generation/{date}T00:00Z/{date}T23:59Z"

        if start is not None:
            start = self._norm_datetime(str(start))
            if not _DATETIME.match(start):
                return {
                    "status": "error",
                    "error": f"start '{start}' is not ISO 8601 UTC "
                    "(e.g. '2024-06-01T12:00Z').",
                }
            if end is None:
                return {
                    "status": "error",
                    "error": "end is required when start is given "
                    "(e.g. start='2024-06-01T00:00Z', end='2024-06-02T00:00Z').",
                }
            end = self._norm_datetime(str(end))
            if not _DATETIME.match(end):
                return {
                    "status": "error",
                    "error": f"end '{end}' is not ISO 8601 UTC "
                    "(e.g. '2024-06-02T00:00Z').",
                }
            return f"/{self.resource}/{start}/{end}"

        if end is not None:
            return {
                "status": "error",
                "error": "start is required when end is given.",
            }
        # No date or range: current half hour.
        return f"/{self.resource}"

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        path = self._build_path(arguments)
        if isinstance(path, dict):  # validation error
            return path
        try:
            payload = self._get(path)
        except _UpstreamError as e:
            result = {"status": "error", "error": str(e)}
            if e.retryable:
                result["retryable"] = True
            return result
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Carbon Intensity API did not answer within {self.timeout}s.",
                "retryable": True,
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Carbon Intensity API request failed: {e}",
                "retryable": True,
            }
        except ValueError:
            return {
                "status": "error",
                "error": "Carbon Intensity API returned a non-JSON response.",
                "retryable": True,
            }

        if isinstance(payload, dict) and payload.get("error"):
            err = payload["error"]
            return {
                "status": "error",
                "error": err.get("message", str(err))
                if isinstance(err, dict)
                else str(err),
            }

        data = payload.get("data") if isinstance(payload, dict) else None
        if data is None:
            return {
                "status": "error",
                "error": "Carbon Intensity API returned no data field.",
            }
        # /generation current returns a single object, not a list.
        if isinstance(data, dict):
            data = [data]

        metadata: Dict[str, Any] = {
            "source": "National Grid ESO Carbon Intensity API "
            "(api.carbonintensity.org.uk)",
            "region": "Great Britain (national)",
            "timezone": "UTC",
            "period_count": len(data),
            "resolution": "half-hourly settlement periods",
        }
        if self.resource == "intensity":
            metadata["units"] = "gCO2/kWh"
            metadata["note"] = (
                "Each period has forecast and actual intensity; actual is null "
                "for periods in the future. index is the ESO band "
                "(very low / low / moderate / high / very high)."
            )
        else:
            metadata["units"] = "percent of generation per fuel"
            metadata["fuels"] = [
                "biomass",
                "coal",
                "imports",
                "gas",
                "nuclear",
                "other",
                "hydro",
                "solar",
                "wind",
            ]
        return {"status": "success", "data": data, "metadata": metadata}


class _UpstreamError(Exception):
    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable
