"""MassBank Europe record searches."""

import urllib.parse
from typing import Any, Dict, Optional

import requests

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool


@register_tool("MassBankTool")
class MassBankTool(BaseRESTTool):
    """A BaseRESTTool that puts the matches in a fixed order before they are paged.

    MassBank sends the same matches in another order from one call to the next, so
    two pages cut from two answers would repeat some records and lose others.

    It also reads what MassBank's own body says. MassBank answers an accession it
    holds no record for with HTTP 200, ``content-type: application/json`` and the
    bare JSON string ``"sql: no rows in result set"``; a wrapper that reads only
    the status hands that back as a successful record.
    """

    def _process_response(
        self, response: requests.Response, url: str
    ) -> Dict[str, Any]:
        result = super()._process_response(response, url)
        if result.get("status") != "success":
            return result
        rows = result.get("data")
        if isinstance(rows, str):
            # Every MassBank endpoint this class serves answers with JSON
            # objects or arrays, so a bare string in a 2xx body is the backend
            # reporting a failure, not data. Name what was asked for and quote
            # what MassBank said, rather than passing the string off as a record.
            subject = self._requested_accession(url)
            return {
                "status": "error",
                "error": (
                    f"MassBank returned no record for "
                    f"{repr(subject) if subject else 'this request'}: it answered "
                    f"HTTP {response.status_code} with {rows!r} in place of a record. "
                    "The accession may not exist, or MassBank's own lookup failed."
                ),
                "url": url,
            }
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            rows.sort(
                key=lambda row: (-(row.get("score") or 0), str(row.get("accession")))
            )
        return result

    def _requested_accession(self, url: str) -> Optional[str]:
        """The accession this call asked for, for a tool whose endpoint takes one.

        The search endpoints put no accession in the path, so for those there is
        nothing to name and the caller is told about the request instead.
        """
        endpoint = self.tool_config.get("fields", {}).get("endpoint", "")
        if "{accession}" not in endpoint:
            return None
        path = urllib.parse.urlsplit(url).path.rstrip("/")
        return urllib.parse.unquote(path.rsplit("/", 1)[-1]) or None
