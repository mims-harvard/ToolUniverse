"""
Rfam Database API Tool

This tool provides access to the Rfam database of RNA families. Rfam provides multiple sequence alignments, consensus secondary
structures, covariance models, and annotations for non-coding RNA families.
"""

import gzip as gzip_module
import requests
import time
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import error_payload

RFAM_BASE_URL = "https://rfam.org"
RFAM_BATCH_URL = "https://batch.rfam.org"
FULL_REGIONS_URL = (
    "https://ftp.ebi.ac.uk/pub/databases/Rfam/CURRENT/Rfam.full_region.gz (122 MB)"
)

# rfam.org ignores the Accept header since its 2026 rewrite; the format is chosen
# with this query parameter.
CONTENT_TYPES = {"json": "application/json", "xml": "text/xml"}

REGION_FIELDS = (
    "accession",
    "bit_score",
    "start",
    "end",
    "description",
    "species",
    "ncbi_taxid",
)
MAX_PAGE_SIZE = 200  # the server returns no more, whatever is asked


def _format_request(format_type: str) -> Dict[str, Any]:
    """The request arguments that select a response format."""
    content_type = CONTENT_TYPES.get(format_type)
    if not content_type:
        return {}
    return {
        "headers": {"Accept": content_type},
        "params": {"content-type": content_type},
    }


class RfamUnavailable(Exception):
    """rfam.org timed out, failed, or served a web page instead of data."""


def _rfam_get(url: str, **kwargs) -> requests.Response:
    """GET from rfam.org, repeated once after a gateway failure.

    Pages of the largest families take about 30 s and sometimes end in HTTP 504.
    """
    for attempt in range(2):
        response = requests.get(url, **kwargs)
        if response.status_code not in (502, 503, 504):
            break
    else:
        raise RfamUnavailable(
            f"Rfam timed out or is unavailable (HTTP {response.status_code}, "
            "asked twice)"
        )
    if response.status_code == 200 and response.content[
        :200
    ].lstrip().lower().startswith((b"<!doctype html", b"<html")):
        raise RfamUnavailable("Rfam answered with a web page instead of data")
    return response


def _parse_regions(text: str) -> list:
    """Rows of the tab-separated regions file, with typed numbers."""
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        row = dict(zip(REGION_FIELDS, line.split("\t")))
        rows.append(_typed_region(row))
    return rows


def _typed_region(row: Dict[str, Any]) -> Dict[str, Any]:
    for key, kind in (("bit_score", float), ("start", int), ("end", int)):
        try:
            row[key] = kind(row[key])
        except (KeyError, TypeError, ValueError):
            pass
    return row


@register_tool("RfamTool")
class RfamTool(BaseTool):
    """
    Rfam Database API tool for RNA family data.

    Provides access to:
    - RNA family information and metadata
    - Secondary structure diagrams
    - Covariance models
    - Sequence alignments (Stockholm, FASTA formats)
    - Phylogenetic trees
    - Sequence searches
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Rfam API tool with given arguments."""
        # Validate required parameters
        for param in self.required:
            if param not in arguments or arguments[param] is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {param}",
                }

        operation = arguments.get("operation")
        if not operation:
            # Fix-R17C-2: every Rfam_* tool config constrains `operation`
            # to a single-value enum (each ToolUniverse tool name maps to
            # exactly one Rfam operation) -- confirmed live this was still
            # required on every call, forcing a caller to look up and pass
            # back a fixed value the tool config itself already pins.
            # Fall back to that sole enum value when omitted.
            enum_values = (
                self.parameter.get("properties", {}).get("operation", {}).get("enum")
                or []
            )
            if len(enum_values) == 1:
                operation = enum_values[0]
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        # Route to appropriate operation handler
        operation_handlers = {
            "get_family": self._get_family,
            "get_family_accession": self._get_family_accession,
            "get_family_id": self._get_family_id,
            "get_covariance_model": self._get_covariance_model,
            "get_alignment": self._get_alignment,
            "get_tree_data": self._get_tree_data,
            "get_sequence_regions": self._get_sequence_regions,
            "get_structure_mapping": self._get_structure_mapping,
            "search_sequence": self._search_sequence,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": list(operation_handlers.keys()),
            }

        try:
            return handler(arguments)
        except RfamUnavailable as e:
            error = f"{e}; try again later."
            if operation == "get_sequence_regions":
                error += f" All regions of all families: {FULL_REGIONS_URL}"
            return {
                "status": "error",
                "error": error,
                "operation": operation,
                "retryable": True,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Operation failed: {str(e)}",
                "operation": operation,
            }

    def _get_family(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get RNA family information."""
        family_id = arguments.get("family_id")
        format_type = arguments.get("format", "json")

        if not family_id:
            return {
                "status": "error",
                "error": "family_id is required (RF accession or family name)",
            }

        # Build URL with content type
        url = f"{RFAM_BASE_URL}/family/{family_id}"

        response = _rfam_get(url, timeout=30, **_format_request(format_type))

        if response.status_code == 200:
            if format_type == "json":
                payload = response.json()
                record = payload.get("rfam") if isinstance(payload, dict) else None
                if not isinstance(record, dict):
                    return {
                        "status": "error",
                        "error": "Rfam returned malformed family metadata",
                    }
                requested = str(family_id).casefold()
                if requested not in {
                    str(record.get("acc", "")).casefold(),
                    str(record.get("id", "")).casefold(),
                }:
                    return {
                        "status": "error",
                        "error": "Rfam returned a different family than requested",
                        "requested_family_id": family_id,
                        "returned_accession": record.get("acc"),
                        "returned_family_id": record.get("id"),
                    }
                return {
                    "status": "success",
                    "data": payload,
                    "family_id": family_id,
                    "metadata": {
                        "returned_identity_verified": True,
                        "source_record_complete": True,
                        "accession": record.get("acc"),
                        "canonical_family_id": record.get("id"),
                    },
                }
            else:
                return {
                    "status": "success",
                    "data": response.text,
                    "format": format_type,
                    "family_id": family_id,
                }
        elif response.status_code == 404:
            return {
                "status": "error",
                "error": f"Family {family_id} not found",
                "message": "Check family ID/accession is correct",
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_family_accession(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Convert family ID to accession."""
        family_id = arguments.get("family_id")

        if not family_id:
            return error_payload("family_id is required")

        url = f"{RFAM_BASE_URL}/family/{family_id}/acc"
        response = _rfam_get(url, timeout=30)

        if response.status_code == 200:
            result = {
                "accession": response.text.strip(),
                "family_id": family_id,
            }
            return {"status": "success", "data": result}
        else:
            return error_payload(
                f"Failed to get accession for {family_id}", detail=response.text[:500]
            )

    def _get_family_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Convert family accession to ID."""
        accession = arguments.get("accession")

        if not accession:
            return error_payload("accession is required (e.g., RF00360)")

        url = f"{RFAM_BASE_URL}/family/{accession}/id"
        response = _rfam_get(url, timeout=30)

        if response.status_code == 200:
            result = {
                "family_id": response.text.strip(),
                "accession": accession,
            }
            return {"status": "success", "data": result}
        else:
            return error_payload(
                f"Failed to get ID for accession {accession}",
                detail=response.text[:500],
            )

    def _get_covariance_model(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get covariance model for RNA family."""
        family_id = arguments.get("family_id")

        if not family_id:
            return error_payload("family_id is required")

        url = f"{RFAM_BASE_URL}/family/{family_id}/cm"
        response = _rfam_get(url, timeout=30)

        if response.status_code == 200:
            result = {
                "covariance_model": response.text,
                "family_id": family_id,
                "format": "Infernal CM format",
            }
            return {"status": "success", "data": result}
        else:
            return error_payload(
                f"Failed to get covariance model for {family_id}",
                detail=response.text[:500],
            )

    def _get_alignment(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get sequence alignment for RNA family."""
        family_id = arguments.get("family_id")
        format_type = arguments.get("format", "stockholm")
        gzip = arguments.get("gzip", False)

        if not family_id:
            return error_payload("family_id is required")

        # Build URL
        if format_type == "stockholm":
            url = f"{RFAM_BASE_URL}/family/{family_id}/alignment"
        else:
            url = f"{RFAM_BASE_URL}/family/{family_id}/alignment/{format_type}"

        if gzip:
            url += "?gzip=1"

        response = _rfam_get(url, timeout=30)

        if response.status_code == 200:
            result = {
                "alignment": response.text,
                "format": format_type,
                "family_id": family_id,
                "compressed": False,
            }
            if gzip:
                # Compressed bytes cannot be carried in a JSON answer.
                result["alignment"] = gzip_module.decompress(response.content).decode(
                    "utf-8"
                )
                result["note"] = "Downloaded compressed; returned as plain text."
            return {"status": "success", "data": result}
        else:
            return error_payload(
                f"Failed to get alignment for {family_id}", detail=response.text[:500]
            )

    def _get_tree_data(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get phylogenetic tree data in NHX format."""
        family_id = arguments.get("family_id")

        if not family_id:
            return error_payload("family_id is required")

        url = f"{RFAM_BASE_URL}/family/{family_id}/tree/"
        response = _rfam_get(url, timeout=30)

        if response.status_code == 200:
            result = {
                "tree_data": response.text,
                "format": "NHX (New Hampshire eXtended)",
                "family_id": family_id,
            }
            return {"status": "success", "data": result}
        else:
            return error_payload(
                f"Failed to get tree data for {family_id}", detail=response.text[:500]
            )

    def _get_sequence_regions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get sequence regions for RNA family."""
        family_id = arguments.get("family_id")
        format_type = arguments.get("format", "text")

        if not family_id:
            return {"status": "error", "error": "family_id is required"}
        if arguments.get("page") or arguments.get("page_size"):
            return self._get_regions_page(arguments)

        response = _rfam_get(
            f"{RFAM_BASE_URL}/family/{family_id}/regions",
            timeout=60,
            # There is no JSON form of this file; the text is parsed instead.
            **_format_request("xml" if format_type == "xml" else "text"),
        )
        if response.status_code == 200:
            result = {"format": format_type, "family_id": family_id}
            if format_type == "json":
                result["regions"] = _parse_regions(response.text)
                result["total_regions"] = len(result["regions"])
            else:
                result["regions"] = response.text
            return {"status": "success", "data": result}
        if response.status_code in (403, 413):
            # tRNA, 5S rRNA and other large families are served in pages only.
            return self._get_regions_page(arguments)
        return error_payload(
            f"Failed to get regions for {family_id} (HTTP {response.status_code})",
            detail=response.text[:500],
        )

    def _get_regions_page(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """One page of a family's regions, from the paginated endpoint."""
        family_id = arguments["family_id"]
        page = arguments.get("page") or 1
        page_size = min(arguments.get("page_size") or 100, MAX_PAGE_SIZE)
        response = _rfam_get(
            f"{RFAM_BASE_URL}/family/{family_id}/sequences",
            params={"page": page, "page_size": page_size},
            timeout=60,
        )
        if response.status_code != 200:
            return error_payload(
                f"Failed to get regions for {family_id} (HTTP {response.status_code})",
                detail=response.text[:500],
            )
        payload = response.json()
        rows = [
            _typed_region(
                {
                    "accession": row.get("rfamseq_acc"),
                    "bit_score": row.get("bit_score"),
                    "start": row.get("seq_start"),
                    "end": row.get("seq_end"),
                    "description": row.get("description"),
                    "species": row.get("species"),
                    "ncbi_taxid": row.get("ncbi_id") or None,
                    "alignment_type": row.get("alignment_type"),
                }
            )
            for row in payload.get("sequences") or []
        ]
        total = payload.get("total")
        has_more = isinstance(total, int) and page * page_size < total
        return {
            "status": "success",
            "data": {
                "regions": rows,
                "format": "json",
                "family_id": family_id,
                "total_regions": total,
                "page": page,
                "page_size": page_size,
                "has_more": has_more,
                "next_page": page + 1 if has_more else None,
                "note": (
                    f"Page {page} of the {total} regions of this family, as records. "
                    "This total includes the seed alignment's rows (see "
                    "alignment_type), which the unpaged list leaves out. Continue "
                    f"with page; Rfam serves at most {MAX_PAGE_SIZE} per page, and "
                    f"all regions of all families at {FULL_REGIONS_URL}."
                ),
            },
        }

    def _get_structure_mapping(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get mapping between RNA family and PDB structures."""
        family_id = arguments.get("family_id")
        format_type = arguments.get("format", "json")

        if not family_id:
            return {"status": "error", "error": "family_id is required"}

        url = f"{RFAM_BASE_URL}/family/{family_id}/structures"

        # Without the format parameter this address answers HTTP 500. It has no
        # text form, so that is written from the JSON rows.
        response = _rfam_get(
            url,
            timeout=30,
            **_format_request("xml" if format_type == "xml" else "json"),
        )

        if response.status_code == 200:
            if format_type == "json":
                payload = response.json()
                return {
                    "status": "success",
                    "data": payload,
                    "family_id": family_id,
                }
            if format_type == "xml":
                text = response.text
            else:
                rows = response.json().get("mapping") or []
                columns = list(rows[0]) if rows else []
                text = "\n".join(
                    "\t".join("" if v is None else str(v) for v in line)
                    for line in [
                        columns,
                        *([row.get(c) for c in columns] for row in rows),
                    ]
                )
            return {
                "status": "success",
                "structures": text,
                "format": format_type,
                "family_id": family_id,
            }
        else:
            return {
                "status": "error",
                "error": f"Failed to get structure mapping for {family_id}",
                "detail": response.text[:500],
            }

    def _search_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search RNA sequence against Rfam families."""
        sequence = arguments.get("sequence")

        if not sequence:
            return {"status": "error", "error": "sequence is required"}

        # Step 1: Submit search
        try:
            files = {"sequence_file": ("sequence.txt", sequence, "text/plain")}
            headers = {"Accept": "application/json"}

            submit_url = f"{RFAM_BATCH_URL}/submit-job"
            submit_response = requests.post(
                submit_url, files=files, headers=headers, timeout=30
            )

            if submit_response.status_code != 200:
                return {
                    "status": "error",
                    "error": f"Failed to submit search: {submit_response.status_code}",
                    "detail": submit_response.text[:500],
                }

            submit_data = submit_response.json()
            job_id = submit_data.get("jobId")
            result_url = submit_data.get("resultURL")

            if not job_id or not result_url:
                return {
                    "status": "error",
                    "error": "Failed to get job ID from server",
                    "response": submit_data,
                }

            # Step 2: Poll for results
            max_wait = arguments.get("max_wait_seconds", 120)
            poll_interval = 5
            elapsed = 0

            while elapsed < max_wait:
                time.sleep(poll_interval)
                elapsed += poll_interval

                result_response = requests.get(result_url, headers=headers, timeout=30)

                if result_response.status_code == 200:
                    # Search complete
                    result = {
                        "job_id": job_id,
                        "results": result_response.json(),
                        "elapsed_seconds": elapsed,
                    }
                    return {"status": "success", "data": result}
                elif result_response.status_code == 202:
                    # Still running
                    continue
                elif result_response.status_code == 410:
                    return {
                        "status": "error",
                        "error": "Job was deleted",
                        "message": "Job may have had a problem. Contact Rfam help desk.",
                    }
                elif result_response.status_code == 503:
                    return {
                        "status": "error",
                        "error": "Job is on hold",
                        "message": "Contact Rfam help desk for assistance.",
                    }
                else:
                    return {
                        "status": "error",
                        "error": f"Unexpected status code: {result_response.status_code}",
                        "detail": result_response.text[:500],
                    }

            # Timeout
            return {
                "status": "pending",
                "message": f"Search is still running after {elapsed} seconds",
                "job_id": job_id,
                "result_url": result_url,
                "instruction": f"Check {result_url} later for results",
            }

        except Exception as e:
            return {"status": "error", "error": f"Search failed: {str(e)}"}
