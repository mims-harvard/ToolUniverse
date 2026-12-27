"""
NCI Imaging Data Commons (IDC) v3 REST API tool.

IDC (https://imaging.datacommons.cancer.gov/) is a cloud-based repository of
public cancer imaging data, distinct from The Cancer Imaging Archive / NBIA
(covered separately by :class:`TCIATool`).  Where the NBIA tools expose one
collection at a time by exact name, IDC indexes every collection in a single
queryable catalogue with cancer-type / tumour-location / subject-count metadata
and lets a caller count or enumerate a *cohort* that cuts across collections by
DICOM attributes such as ``Modality`` and ``BodyPartExamined``.

This tool wraps three public, key-free v3 endpoints
(https://api.imaging.datacommons.cancer.gov/v3):

* ``GET  /collections``     -> ``list_collections``   (catalogue of every collection)
* ``POST /cohort/counts``   -> ``cohort_counts``      (patient/study/series/instance counts for a filter)
* ``POST /cohort/manifest`` -> ``cohort_manifest``    (paginated series-level metadata for a filter)

It returns imaging **metadata only** (collection descriptions, counts, and
series identifiers / modality / size) -- never pixel data.
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


@register_tool("IDCTool")
class IDCTool(BaseTool):
    """Query the NCI Imaging Data Commons v3 REST API (metadata only, no key)."""

    BASE_URL = "https://api.imaging.datacommons.cancer.gov/v3"
    TIMEOUT = 30

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "list_collections"
        )

    # ------------------------------------------------------------------ helpers
    def _request(self, method: str, path: str, json_body=None):
        """Perform one HTTP request, returning (payload, error_dict)."""
        url = f"{self.BASE_URL}{path}"
        try:
            response = requests.request(
                method,
                url,
                json=json_body,
                headers={"User-Agent": _BROWSER_UA, "Accept": "application/json"},
                timeout=self.TIMEOUT,
            )
        except requests.exceptions.Timeout:
            return None, {
                "status": "error",
                "error": f"IDC request timed out after {self.TIMEOUT}s ({url}).",
            }
        except requests.exceptions.RequestException as exc:
            return None, {"status": "error", "error": f"IDC request failed: {exc}"}

        if not (200 <= response.status_code < 300):
            detail = response.text[:300]
            return None, {
                "status": "error",
                "error": (
                    f"IDC returned HTTP {response.status_code} for {url}: {detail}"
                ),
            }
        try:
            return response.json(), None
        except ValueError:
            return None, {
                "status": "error",
                "error": f"IDC returned a non-JSON body for {url}: {response.text[:200]}",
            }

    @staticmethod
    def _build_terms(arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Translate the friendly filter arguments into IDC ``terms``."""
        terms: Dict[str, Any] = {}
        mapping = {
            "collection_id": "collection_id",
            "modality": "Modality",
            "body_part_examined": "BodyPartExamined",
        }
        for arg_name, term_key in mapping.items():
            value = arguments.get(arg_name)
            if value:
                terms[term_key] = value if isinstance(value, list) else [value]
        extra = arguments.get("extra_terms")
        if isinstance(extra, dict):
            terms.update(extra)
        return terms

    def _build_filters(self, arguments: Dict[str, Any]):
        """Build the IDC ``filters`` block, or an error if no filter was given."""
        terms = self._build_terms(arguments)
        if not terms:
            return None, {
                "status": "error",
                "error": (
                    "At least one filter is required (collection_id, modality, "
                    "body_part_examined, or extra_terms) so the query targets a "
                    "specific cohort rather than the whole archive."
                ),
            }
        filters: Dict[str, Any] = {"terms": terms}
        analysis_results = arguments.get("analysis_results")
        if analysis_results:
            filters["analysis_results"] = analysis_results
        return filters, None

    # --------------------------------------------------------------- operations
    def _list_collections(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        payload, error = self._request("GET", "/collections")
        if error:
            return error
        if not isinstance(payload, list):
            return {
                "status": "error",
                "error": "IDC /collections did not return a list.",
            }
        return {"status": "success", "data": payload, "count": len(payload)}

    def _cohort_counts(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        filters, error = self._build_filters(arguments)
        if error:
            return error
        payload, error = self._request(
            "POST", "/cohort/counts", json_body={"filters": filters}
        )
        if error:
            return error
        return {"status": "success", "data": payload}

    def _cohort_manifest(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        filters, error = self._build_filters(arguments)
        if error:
            return error
        page = arguments.get("page")
        page_size = arguments.get("page_size")
        body: Dict[str, Any] = {
            "filters": filters,
            "include_rows": True,
            "page": page if isinstance(page, int) else 0,
            "page_size": page_size if isinstance(page_size, int) else 50,
        }
        payload, error = self._request("POST", "/cohort/manifest", json_body=body)
        if error:
            return error
        return {"status": "success", "data": payload}

    # ---------------------------------------------------------------------- run
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}
        op = self.operation
        if op == "list_collections":
            return self._list_collections(arguments)
        if op == "cohort_counts":
            return self._cohort_counts(arguments)
        if op == "cohort_manifest":
            return self._cohort_manifest(arguments)
        return {"status": "error", "error": f"Unknown operation: {op}"}
