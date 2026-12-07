"""mSigPortal mutational-signature API tool for ToolUniverse.

mSigPortal is an NCI/DCEG portal for mutational-signature analysis and
reference data (https://analysistools.cancer.gov/mutational-signatures/).
It exposes a public, keyless REST API that serves reference signature
profiles (including every COSMIC SBS/DBS/ID/CN/SV release), the catalog of
available signature sets, and curated proposed etiologies for each signature.

API base: https://analysistools.cancer.gov/mutational-signatures/api
No authentication required.

Operations (one per wrapper, selected via fields.operation):
  - list_signature_sets   : enumerate available signature sets/signatures
  - get_signature_profile : per-mutation-type contributions of a signature
  - get_signature_etiology: curated proposed etiology/description per signature
"""

from typing import Any, Dict, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

MSIGPORTAL_BASE_URL = "https://analysistools.cancer.gov/mutational-signatures/api"
USER_AGENT = "ToolUniverse/1.0 (mSigPortal tool)"

_OPERATION_ENDPOINTS = {
    "list_signature_sets": "/mutational_signature_options",
    "get_signature_profile": "/mutational_signature",
    "get_signature_etiology": "/signature_etiology_options",
}


@register_tool("MSigPortalTool")
class MSigPortalTool(BaseTool):
    """Generic wrapper over the mSigPortal mutational-signature REST API.

    One class serves several operations; each JSON wrapper fixes its operation
    through ``fields.operation``. ``run`` never raises: every failure is
    returned as ``{"status": "error", "error": ...}``.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.fields = tool_config.get("fields", {})
        self.timeout = tool_config.get("timeout", 30)
        self.session = requests.Session()
        self.session.headers.update(
            {"Accept": "application/json", "User-Agent": USER_AGENT}
        )

    # ------------------------------------------------------------------ helpers
    def _resolve_operation(self, arguments: Dict[str, Any]) -> Optional[str]:
        operation = arguments.get("operation")
        if operation:
            return operation
        # Fall back to the operation fixed by the tool config.
        operation = self.fields.get("operation")
        if operation:
            return operation
        schema_enum = (
            self.parameter.get("properties", {})
            .get("operation", {})
            .get("enum", [None])
        )
        return schema_enum[0] if schema_enum else None

    def _get(self, endpoint: str, params: Dict[str, Any]) -> Any:
        clean = {k: v for k, v in params.items() if v is not None}
        resp = self.session.get(
            f"{MSIGPORTAL_BASE_URL}{endpoint}", params=clean, timeout=self.timeout
        )
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _coerce_limit(value: Any) -> tuple[Optional[int], Optional[Dict[str, Any]]]:
        if value is None:
            return None, None
        try:
            limit = int(value)
        except (TypeError, ValueError):
            return None, {
                "status": "error",
                "error": "limit must be an integer",
            }
        if limit < 1:
            return None, {"status": "error", "error": "limit must be >= 1"}
        return limit, None

    # --------------------------------------------------------------- dispatch
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}
        operation = self._resolve_operation(arguments)
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation. Use one of: "
                + ", ".join(sorted(_OPERATION_ENDPOINTS)),
            }
        handlers = {
            "list_signature_sets": self._list_signature_sets,
            "get_signature_profile": self._get_signature_profile,
            "get_signature_etiology": self._get_signature_etiology,
        }
        handler = handlers.get(operation)
        if handler is None:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": sorted(handlers),
            }
        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"mSigPortal API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to the mSigPortal API",
            }
        except requests.exceptions.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "unknown"
            return {"status": "error", "error": f"mSigPortal API HTTP {code}"}
        except ValueError as exc:
            return {
                "status": "error",
                "error": f"mSigPortal API returned invalid JSON: {exc}",
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {"status": "error", "error": f"mSigPortal error: {exc}"}

    # --------------------------------------------------------------- operations
    def _list_signature_sets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        limit, err = self._coerce_limit(arguments.get("limit", 500))
        if err:
            return err
        offset = arguments.get("offset", 0)
        params = {
            "source": arguments.get("source"),
            "study": arguments.get("study"),
            "strategy": arguments.get("strategy"),
            "profile": arguments.get("profile"),
            "matrix": arguments.get("matrix"),
            "signatureSetName": arguments.get("signatureSetName"),
            "signatureName": arguments.get("signatureName"),
            "limit": limit,
            "offset": offset,
        }
        rows = self._get(_OPERATION_ENDPOINTS["list_signature_sets"], params)
        if not isinstance(rows, list):
            return {
                "status": "error",
                "error": "Unexpected response from mSigPortal API",
            }
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "count": len(rows),
                "limit": limit,
                "offset": offset,
                "has_more": limit is not None and len(rows) == limit,
                "signature_set_names": sorted(
                    {
                        r.get("signatureSetName")
                        for r in rows
                        if r.get("signatureSetName")
                    }
                ),
                "filters": {k: v for k, v in params.items() if v is not None},
            },
        }

    def _get_signature_profile(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        signature_set = arguments.get("signatureSetName")
        if not isinstance(signature_set, str) or not signature_set.strip():
            return {
                "status": "error",
                "error": "signatureSetName is required (e.g. "
                "'COSMIC_v3.4_Signatures_GRCh37_SBS96'). Use list_signature_sets "
                "to discover valid names.",
            }
        limit, err = self._coerce_limit(arguments.get("limit"))
        if err:
            return err
        params = {
            "source": arguments.get("source"),
            "study": arguments.get("study"),
            "strategy": arguments.get("strategy"),
            "profile": arguments.get("profile"),
            "matrix": arguments.get("matrix"),
            "signatureSetName": signature_set.strip(),
            "signatureName": arguments.get("signatureName"),
            "limit": limit,
            "offset": arguments.get("offset"),
        }
        rows = self._get(_OPERATION_ENDPOINTS["get_signature_profile"], params)
        if not isinstance(rows, list):
            return {
                "status": "error",
                "error": "Unexpected response from mSigPortal API",
            }
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "count": len(rows),
                "signature_names": sorted(
                    {r.get("signatureName") for r in rows if r.get("signatureName")}
                ),
                "signatureSetName": signature_set.strip(),
                "filters": {k: v for k, v in params.items() if v is not None},
            },
        }

    def _get_signature_etiology(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        limit, err = self._coerce_limit(arguments.get("limit", 100))
        if err:
            return err
        offset = arguments.get("offset", 0)
        params = {
            "category": arguments.get("category"),
            "etiology": arguments.get("etiology"),
            "signature": arguments.get("signature"),
            "limit": limit,
            "offset": offset,
        }
        rows = self._get(_OPERATION_ENDPOINTS["get_signature_etiology"], params)
        if not isinstance(rows, list):
            return {
                "status": "error",
                "error": "Unexpected response from mSigPortal API",
            }
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "count": len(rows),
                "limit": limit,
                "offset": offset,
                "has_more": len(rows) == limit,
                "categories": sorted(
                    {r.get("category") for r in rows if r.get("category")}
                ),
                "filters": {k: v for k, v in params.items() if v is not None},
            },
        }
