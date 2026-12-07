"""Allele Frequency Net Database (AFND) tool.

The Allele Frequency Net Database (https://www.allelefrequencies.net) is a
freely available repository of immune-gene frequencies (HLA, KIR, MIC and
cytokine genes) across worldwide populations. AFND recently exposed a public,
documented REST API; this wrapper targets its one officially documented and
reliably live endpoint: HLA classical allele frequency search.

    GET https://www.allelefrequencies.net/api/hla/allele-frequencies/search

The endpoint returns a Spring-style paginated envelope
``{content, totalElements, currentPage, size, totalPages}`` where each record
in ``content`` describes one HLA allele observation in one population (gene and
phenotype frequency, sample size, study type, population standard, etc.). The
wrapper passes the whole record through unchanged -- no field is dropped.

Keyless. A browser User-Agent is sent because the site rejects some default
clients. At least one search filter must be supplied; a filterless query makes
the upstream service return HTTP 500, so the wrapper requires one and says so.
"""

from typing import Any, Dict
import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

AFND_BASE_URL = "https://www.allelefrequencies.net/api"

_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# Filters the documented HLA allele-frequency endpoint accepts. Every one is
# optional; the API requires that at least one of them (or a locus) be present.
_FILTER_PARAMS = (
    "allele",
    "locus",
    "country",
    "geographicalRegion",
    "ethnicity",
    "populationStandard",
    "showFrequencies",
    "dataset",
    "typeStudy",
    "sortBy",
)


@register_tool("AFNDTool")
class AFNDTool(BaseTool):
    """Allele Frequency Net Database HLA allele-frequency search."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.base_url = AFND_BASE_URL
        self.timeout = 30
        self.operation = (tool_config.get("fields") or {}).get(
            "operation", "search_hla_allele_frequencies"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.operation
        if operation == "search_hla_allele_frequencies":
            return self._search_hla_allele_frequencies(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    @staticmethod
    def _clamp_size(value: Any) -> int:
        """Coerce the page size into 1..500 (default 50)."""
        try:
            size = int(value)
        except (TypeError, ValueError):
            return 50
        return max(1, min(size, 500))

    @staticmethod
    def _clamp_page(value: Any) -> int:
        """Coerce the 1-indexed page number into >= 1 (default 1)."""
        try:
            page = int(value)
        except (TypeError, ValueError):
            return 1
        return max(1, page)

    def _search_hla_allele_frequencies(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        for key in _FILTER_PARAMS:
            value = arguments.get(key)
            if value is not None and str(value).strip() != "":
                params[key] = value

        if not params:
            return {
                "status": "error",
                "error": (
                    "At least one search filter is required (e.g. allele, "
                    "locus, country, geographicalRegion, ethnicity). A query "
                    "with no filter is rejected by the AFND API."
                ),
            }

        params["size"] = self._clamp_size(arguments.get("size"))
        params["currentPage"] = self._clamp_page(arguments.get("currentPage"))

        url = f"{self.base_url}/hla/allele-frequencies/search"
        try:
            response = requests.get(
                url,
                params=params,
                headers={"User-Agent": _BROWSER_UA, "Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "AFND request timed out after 30s"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"AFND request failed: {e}"}

        if response.status_code == 500:
            return {
                "status": "error",
                "error": (
                    "AFND API returned HTTP 500. This usually means the filter "
                    "combination is unsupported or empty; try a different or "
                    "more specific filter."
                ),
            }
        if response.status_code != 200:
            return {
                "status": "error",
                "error": f"AFND API returned HTTP {response.status_code}",
            }

        try:
            data = response.json()
        except ValueError as e:
            return {
                "status": "error",
                "error": f"Failed to parse AFND response as JSON: {e}",
            }

        if not isinstance(data, dict):
            return {
                "status": "error",
                "error": "Unexpected AFND response shape (expected an object)",
            }

        return {
            "status": "success",
            "content": data.get("content", []),
            "totalElements": data.get("totalElements"),
            "currentPage": data.get("currentPage"),
            "size": data.get("size"),
            "totalPages": data.get("totalPages"),
        }
