"""Paleobiology Database (PBDB) occurrence records.

The endpoint is a template with ``{placeholder}`` names filled from the
caller's arguments. A placeholder for an optional parameter used to be left in
the URL verbatim when the caller omitted it, so the declared default did
nothing and PBDB answered HTTP 400 for ``limit=%7Blimit%7D``.

PBDB also reports how many occurrences match, but only when the request asks
for it with ``rowcount``; without it a short page looks like the whole answer.
"""

import re
from typing import Any, Dict
from urllib.parse import quote

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


@register_tool("PaleobiologyRESTTool")
class PaleobiologyRESTTool(BaseTool):
    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.base_url = "https://paleobiodb.org/data1.2"
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self.timeout = 30

    def _properties(self) -> Dict[str, Any]:
        return (self.tool_config.get("parameter") or {}).get("properties") or {}

    def _build_url(self, args: Dict[str, Any]) -> str:
        """The request URL, with every placeholder resolved.

        A placeholder the caller did not supply takes the default declared for
        it in the tool's own parameter schema. One with neither is an error:
        sending the brace text asks PBDB about a parameter value of "{limit}".
        """
        url = self.tool_config["fields"]["endpoint"]
        props = self._properties()
        for key in _PLACEHOLDER.findall(url):
            if key in args and args[key] is not None:
                value = args[key]
            elif props.get(key, {}).get("default") is not None:
                value = props[key]["default"]
            else:
                raise ValueError(
                    f"'{key}' is needed to build the request and was not given, "
                    "and the tool declares no default for it"
                )
            url = url.replace(f"{{{key}}}", quote(str(value), safe=""))
        return url

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}
        try:
            url = self._build_url(arguments)
        except ValueError as e:
            return {"status": "error", "error": f"Paleobiology request: {e}"}
        try:
            response = self.session.get(url, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
        except Exception as e:
            return {"status": "error", "error": f"Paleobiology API error: {str(e)}"}

        result: Dict[str, Any] = {"status": "success", "data": data, "url": url}
        if not isinstance(data, dict):
            return result

        records = data.get("records")
        returned = len(records) if isinstance(records, list) else 0
        # records_found arrives only because the endpoint asks for `rowcount`.
        total = data.get("records_found")
        total_is_exact = isinstance(total, int)
        offset = data.get("record_offset")
        if not isinstance(offset, int):
            offset = _as_int(arguments.get("offset"), 0)
        limit = _as_int(
            arguments.get("limit"), self._properties().get("limit", {}).get("default")
        )
        has_more = bool(total_is_exact and offset + returned < total and returned)
        metadata: Dict[str, Any] = {
            "source": "Paleobiology Database",
            "returned": returned,
            "total_results": total if total_is_exact else None,
            "total_results_is_exact": total_is_exact,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + returned if has_more else None,
            "truncated": has_more,
            "result_set_complete": bool(total_is_exact) and not has_more and not offset,
        }
        # PBDB answers an unknown taxon name with HTTP 200, an empty record
        # list and a warning saying so. Reported as a plain empty page, that
        # reads as "this taxon has no fossil record".
        warnings = data.get("warnings")
        if warnings:
            metadata["upstream_warnings"] = (
                warnings if isinstance(warnings, list) else [warnings]
            )
        result["metadata"] = metadata
        return result


def _as_int(value: Any, fallback: Any) -> Any:
    if isinstance(value, bool):
        return fallback
    if isinstance(value, int):
        return value
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return fallback
