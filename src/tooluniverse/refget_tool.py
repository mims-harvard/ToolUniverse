"""GA4GH refget reference sequence retrieval tools.

Wraps the public GA4GH refget v2 service hosted by the European Nucleotide
Archive (ENA) at https://www.ebi.ac.uk/ena/cram. Sequences are retrieved by
checksum (MD5) rather than by name or coordinate, which is how CRAM files and
GA4GH VRS records reference the sequences they align against.

refget returns the raw sequence as text, so a full-chromosome request would
dump hundreds of megabytes. ``Refget_get_sequence`` therefore refuses an
unbounded request for a sequence longer than ``MAX_FULL_LENGTH`` and tells the
caller to pass ``start``/``end`` for a window instead.
"""

from typing import Any, Dict

import requests

from tooluniverse.base_tool import BaseTool
from tooluniverse.tool_registry import register_tool

_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
# refget media types (the ENA server negotiates on the v1.0.0 types even
# though it advertises the refget 2.0.0 artifact in service-info).
_ACCEPT_JSON = "application/vnd.ga4gh.refget.v1.0.0+json, application/json"
_ACCEPT_PLAIN = "text/vnd.ga4gh.refget.v1.0.0+plain, text/plain"


@register_tool("RefgetTool")
class RefgetTool(BaseTool):
    """Retrieve reference sequences and metadata from a GA4GH refget server."""

    BASE_URL = "https://www.ebi.ac.uk/ena/cram"
    # Largest span (in bases) returned for an unbounded sequence request.
    MAX_FULL_LENGTH = 100_000

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.max_full_length = tool_config.get("max_full_length", self.MAX_FULL_LENGTH)

    # ------------------------------------------------------------------ utils
    def _get(self, path: str, accept: str, params=None, headers=None):
        hdr = {"User-Agent": _UA, "Accept": accept}
        if headers:
            hdr.update(headers)
        return requests.get(
            f"{self.BASE_URL}{path}",
            headers=hdr,
            params=params,
            timeout=self.timeout,
        )

    @staticmethod
    def _checksum(arguments: Dict[str, Any]):
        cid = arguments.get("checksum")
        if not cid or not str(cid).strip():
            return None, {
                "status": "error",
                "error": "Missing required parameter: checksum",
            }
        return str(cid).strip(), None

    # ------------------------------------------------------------- dispatch
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation")
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation",
            }
        handlers = {
            "get_sequence": self._get_sequence,
            "get_metadata": self._get_metadata,
            "service_info": self._service_info,
        }
        handler = handlers.get(operation)
        if handler is None:
            return {
                "status": "error",
                "error": "Unknown operation: {}. Available: {}".format(
                    operation, ", ".join(handlers.keys())
                ),
            }
        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Request timed out after {self.timeout}s",
            }
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}
        except Exception as exc:  # noqa: BLE001 - never raise from run()
            return {"status": "error", "error": str(exc)}

    # ------------------------------------------------------------ operations
    def _fetch_metadata(self, checksum: str):
        """Return (metadata_dict, error_dict). One is always None."""
        resp = self._get(f"/sequence/{checksum}/metadata", _ACCEPT_JSON)
        if resp.status_code == 404:
            return None, {
                "status": "error",
                "error": f"No sequence found for checksum: {checksum}",
            }
        resp.raise_for_status()
        body = resp.json()
        meta = body.get("metadata", body)
        # The ENA server answers an unknown checksum with 404, but also with a
        # 200 whose fields are all null; treat that as not-found too.
        if meta.get("id") is None and meta.get("length") is None:
            return None, {
                "status": "error",
                "error": f"No sequence found for checksum: {checksum}",
            }
        return meta, None

    def _get_metadata(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        checksum, err = self._checksum(arguments)
        if err:
            return err
        meta, err = self._fetch_metadata(checksum)
        if err:
            return err
        return {"status": "success", "data": meta}

    def _get_sequence(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        checksum, err = self._checksum(arguments)
        if err:
            return err

        start = arguments.get("start")
        end = arguments.get("end")
        if start is not None and end is not None and end <= start:
            return {
                "status": "error",
                "error": "end must be greater than start (0-based, end-exclusive)",
            }

        # Determine the total length and the span that would be returned so we
        # never silently dump an entire chromosome.
        meta, err = self._fetch_metadata(checksum)
        if err:
            return err
        total_length = meta.get("length")

        if start is not None or end is not None:
            lo = start if start is not None else 0
            hi = end if end is not None else total_length
            span = (hi - lo) if (hi is not None and lo is not None) else None
        else:
            span = total_length

        if span is not None and span > self.max_full_length:
            return {
                "status": "error",
                "error": (
                    f"Requested span ({span} bp) exceeds the {self.max_full_length} bp "
                    f"cap for a single call (sequence total length {total_length} bp). "
                    "Pass start and end (0-based, end-exclusive) to retrieve a "
                    "subsequence window within the cap."
                ),
            }

        params = {}
        if start is not None:
            params["start"] = start
        if end is not None:
            params["end"] = end

        resp = self._get(f"/sequence/{checksum}", _ACCEPT_PLAIN, params=params or None)
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"No sequence found for checksum: {checksum}",
            }
        if resp.status_code == 416:
            return {
                "status": "error",
                "error": (
                    "Requested range is not satisfiable; start/end exceed the "
                    f"sequence length ({total_length} bp)."
                ),
            }
        resp.raise_for_status()
        sequence = resp.text
        return {
            "status": "success",
            "data": {
                "checksum": checksum,
                "sequence": sequence,
                "length_returned": len(sequence),
                "total_length": total_length,
                "start": start,
                "end": end,
            },
        }

    def _service_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        resp = self._get("/sequence/service-info", _ACCEPT_JSON)
        resp.raise_for_status()
        return {"status": "success", "data": resp.json()}
