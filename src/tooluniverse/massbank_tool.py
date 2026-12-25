"""MassBank Europe record searches."""

from typing import Any, Dict

import requests

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool


@register_tool("MassBankTool")
class MassBankTool(BaseRESTTool):
    """A BaseRESTTool that puts the matches in a fixed order before they are paged.

    MassBank sends the same matches in another order from one call to the next, so
    two pages cut from two answers would repeat some records and lose others.
    """

    def _process_response(
        self, response: requests.Response, url: str
    ) -> Dict[str, Any]:
        result = super()._process_response(response, url)
        rows = result.get("data")
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            rows.sort(
                key=lambda row: (-(row.get("score") or 0), str(row.get("accession")))
            )
        return result
