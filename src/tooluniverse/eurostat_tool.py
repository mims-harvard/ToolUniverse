"""Eurostat dissemination API tool.

Two things the generic REST wrapper got wrong against this service, both
confirmed live on 2026-12-29:

* ``time`` was documented as taking a range (``'2015:2022'``) and a plain
  ``time=2015:2022`` is answered with HTTP 400 ``"Invalid value for 'time'
  parameter."``. The service expresses a range with ``sinceTimePeriod`` /
  ``untilTimePeriod``, and several periods as a repeated ``time`` parameter.
* A ``geo`` code the dataset does not hold -- ``'DEU'`` instead of ``'DE'``,
  or anything misspelt -- is answered with HTTP 200, a full set of dimension
  labels and ``"value": {}``. Read as a success that is what an absence of
  data looks like, so a wrong country code and a country with no observations
  were the same answer.
"""

from typing import Any, Dict, List

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool

#: Dimension filters that take several values as a repeated query parameter.
_LIST_PARAMS = ("geo", "unit", "na_item")


def _values(raw: Any) -> List[str]:
    if isinstance(raw, (list, tuple)):
        items = [str(item).strip() for item in raw]
    else:
        items = [item.strip() for item in str(raw).split(",")]
    return [item for item in items if item]


@register_tool("EurostatTool")
class EurostatTool(BaseRESTTool):
    """Eurostat JSON-stat data, with working time ranges and visible empty results."""

    def _build_params(self, args: Dict[str, Any]) -> Dict[str, Any]:
        params = super()._build_params(args)

        time = params.pop("time", None)
        if time is not None:
            text = str(time).strip()
            if ":" in text:
                start, _, end = text.partition(":")
                start, end = start.strip(), end.strip()
                if start:
                    params["sinceTimePeriod"] = start
                if end:
                    params["untilTimePeriod"] = end
            else:
                periods = _values(text)
                if periods:
                    params["time"] = periods if len(periods) > 1 else periods[0]

        for name in _LIST_PARAMS:
            if name in params:
                selected = _values(params[name])
                if selected:
                    params[name] = selected if len(selected) > 1 else selected[0]
                else:
                    params.pop(name)

        return params

    def _process_response(self, response, url):
        result = super()._process_response(response, url)
        if result.get("status") != "success":
            return result
        data = result.get("data")
        if not isinstance(data, dict) or "dimension" not in data:
            return result

        observations = data.get("value")
        count = len(observations) if isinstance(observations, (dict, list)) else 0
        result["count"] = count
        if count:
            return result

        # Eurostat drops every category of a dimension whose filter value the
        # dataset does not hold, so an empty category list names the filter
        # that matched nothing -- the only place the distinction appears.
        empty_dimensions = []
        for name, spec in (data.get("dimension") or {}).items():
            if not isinstance(spec, dict):
                continue
            index = (spec.get("category") or {}).get("index")
            if isinstance(index, (dict, list)) and len(index) == 0:
                empty_dimensions.append(name)

        if empty_dimensions:
            named = ", ".join(sorted(empty_dimensions))
            reason = (
                f"Eurostat holds no category of {named} matching the filter, so "
                "the request selected nothing. Check the code's namespace: `geo` "
                "takes Eurostat geo codes (two-letter for countries, 'DE' not "
                "'DEU', plus NUTS and aggregates such as 'EU27_2020'), and "
                "`unit`/`na_item` codes are dataset-specific."
            )
        else:
            reason = (
                "Every filter matched a category but the dataset holds no "
                "observation for that combination (a different period, unit or "
                "breakdown may have one)."
            )
        return {
            "status": "error",
            "error": f"{self.api_name}: the query returned no observations. {reason}",
            "url": url,
            "data": data,
            "count": 0,
        }
