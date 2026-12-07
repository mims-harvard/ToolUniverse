"""ModelArchive tools.

ModelArchive (https://www.modelarchive.org) is a public archive for
theoretical/computed macromolecular structure models that are not derived
from experiment and therefore fall outside the PDB. Each deposition receives
a stable accession (e.g. ``ma-bak-cepc-0001``) and a DOI, and carries curated
metadata describing the modelling method, the modelled molecules, the
associated publication, and model quality/validation.

This wrapper exposes three read operations over ModelArchive's public REST
API: fetch a single model's metadata, download a model's mmCIF coordinates,
and page through the catalogue of released models.

Deposition-private bookkeeping fields returned by the upstream API (access
passwords, depositor and editor contact records, internal timestamps) are
intentionally removed before results are returned; only public scientific
metadata is passed through.
"""

from typing import Any, Dict

import requests

from tooluniverse.base_tool import BaseTool
from tooluniverse.tool_registry import register_tool

_UA = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}

# Deposition-private / internal bookkeeping fields stripped from every record.
_PRIVATE_FIELDS = frozenset(
    {
        "private_access_pwd",
        "private_access_date",
        "created_by",
        "modified_by",
        "created_at",
        "modified_at",
        "doi_requested_date",
        "parent_doi_requested_date",
        "deposition_submitted",
        "group_status",
    }
)

_TIMEOUT = 30


@register_tool("ModelArchiveTool")
class ModelArchiveTool(BaseTool):
    """Multi-operation client for the ModelArchive REST API."""

    API_BASE = "https://modelarchive.org/api"
    # ModelArchive mints DOIs under the RCSB 10.5452 prefix; the coordinate
    # file for an accession is served at <FILE_BASE>/<accession>.cif.
    FILE_BASE = "https://modelarchive.org/doi/10.5452"

    def __init__(self, tool_config):
        super().__init__(tool_config)

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def _public(record: Any) -> Any:
        """Drop deposition-private top-level fields from a record dict."""
        if isinstance(record, dict):
            return {k: v for k, v in record.items() if k not in _PRIVATE_FIELDS}
        return record

    # -- dispatch --------------------------------------------------------
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required field: operation"}
        if operation == "get_model":
            return self._get_model(arguments)
        if operation == "get_model_file":
            return self._get_model_file(arguments)
        if operation == "list_models":
            return self._list_models(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    # -- operations ------------------------------------------------------
    def _get_model(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        accession = arguments.get("accession")
        if not accession:
            return {"status": "error", "error": "Missing required field: accession"}
        try:
            resp = requests.get(
                f"{self.API_BASE}/projects/{accession}",
                headers=_UA,
                timeout=_TIMEOUT,
            )
            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"No ModelArchive model found for accession '{accession}'",
                }
            resp.raise_for_status()
            return {"status": "success", "data": self._public(resp.json())}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            return {"status": "error", "error": f"HTTP {exc.response.status_code}"}
        except ValueError:
            return {"status": "error", "error": "Response was not valid JSON"}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}

    def _get_model_file(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        accession = arguments.get("accession")
        if not accession:
            return {"status": "error", "error": "Missing required field: accession"}
        try:
            resp = requests.get(
                f"{self.FILE_BASE}/{accession}.cif",
                headers=_UA,
                timeout=_TIMEOUT,
            )
            if resp.status_code == 404:
                return {
                    "status": "error",
                    "error": f"No coordinate file found for accession '{accession}'",
                }
            resp.raise_for_status()
            text = resp.text
            return {
                "status": "success",
                "data": {
                    "accession": accession,
                    "format": "mmCIF",
                    "size_bytes": len(text.encode("utf-8")),
                    "content": text,
                },
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            return {"status": "error", "error": f"HTTP {exc.response.status_code}"}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}

    def _list_models(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        limit = arguments.get("limit")
        offset = arguments.get("offset")
        if limit is None:
            limit = 25
        if offset is None:
            offset = 0
        try:
            limit = int(limit)
            offset = int(offset)
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit and offset must be integers"}
        # ModelArchive caps page size at 250.
        limit = max(1, min(limit, 250))
        offset = max(0, offset)
        try:
            resp = requests.get(
                f"{self.API_BASE}/projects",
                headers=_UA,
                params={"limit": limit, "offset": offset},
                timeout=_TIMEOUT,
            )
            resp.raise_for_status()
            payload = resp.json()
            results = [self._public(r) for r in payload.get("results", [])]
            total = payload.get("count", 0)
            return {
                "status": "success",
                "data": {
                    "total_count": total,
                    "limit": limit,
                    "offset": offset,
                    "has_more": offset + len(results) < total,
                    "next_offset": offset + len(results),
                    "results": results,
                },
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            return {"status": "error", "error": f"HTTP {exc.response.status_code}"}
        except ValueError:
            return {"status": "error", "error": "Response was not valid JSON"}
        except Exception as exc:  # noqa: BLE001
            return {"status": "error", "error": str(exc)}
