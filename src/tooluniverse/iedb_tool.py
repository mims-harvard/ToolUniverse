from __future__ import annotations

from typing import Any, Dict, Mapping

import requests

from .base_tool import BaseTool
from .http_utils import request_with_retry
from .tool_registry import register_tool


@register_tool("IEDBTool")
class IEDBTool(BaseTool):
    """
    Tool for interacting with the IEDB Query API (PostgREST).

    This tool is JSON-config driven: each tool config supplies
    `fields.endpoint` and (optionally) `fields.default_params` +
    `fields.shorthand_filters` to map
    friendly arguments into PostgREST filter expressions (e.g., `eq.123`,
    `ilike.*KVF*`).
    """

    QUERY_API_URL = "https://query-api.iedb.org"

    # PostgREST only counts the full result set when it is asked to. Without
    # this header every response carries ``Content-Range: 0-9/*`` and the
    # wrapper could report nothing but the length of the page it was handed:
    # ten T-cell assays for GILGFVFTL read as ten assays when IEDB holds 671,
    # and ten epitopes read as ten when /epitope_search holds 2,935,378
    # (measured live 2026-12-29). With it the service answers
    # ``Content-Range: 0-9/671`` in about a third of a second.
    _COUNT_HEADER = {"Prefer": "count=exact"}

    @staticmethod
    def _parse_content_range(value: Any):
        """Read PostgREST's ``Content-Range: <first>-<last>/<total>``.

        Returns the total, or None when the service did not count (``/*``) or
        the header is missing or malformed.
        """
        if not isinstance(value, str) or "/" not in value:
            return None
        total = value.rsplit("/", 1)[1].strip()
        try:
            return int(total)
        except ValueError:
            return None

    def _default_limit(self) -> Any:
        """The ``limit`` default this tool's own schema declares.

        An omitted ``limit`` used to send no limit at all, so PostgREST applied
        its own ceiling instead: an unfiltered /epitope_search returned 10,000
        rows (``Content-Range: 0-9999/*``) where the schema promises 10.
        """
        properties = (self.tool_config.get("parameter") or {}).get("properties") or {}
        return (properties.get("limit") or {}).get("default")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        fields = self.tool_config.get("fields") or {}
        endpoint = fields.get("endpoint")
        if not endpoint or not isinstance(endpoint, str):
            return {
                "status": "error",
                "error": "Tool misconfigured: missing fields.endpoint",
                "detail": (
                    "Expected tool_config.fields.endpoint (string) like "
                    "'/epitope_search'."
                ),
            }

        url = f"{self.QUERY_API_URL}{endpoint}"

        params: Dict[str, Any] = {}
        default_params = fields.get("default_params") or {}
        if isinstance(default_params, Mapping):
            params.update(default_params)

        # Common paging / projection knobs (PostgREST)
        if arguments.get("limit") is not None:
            params["limit"] = arguments.get("limit")
        else:
            default_limit = self._default_limit()
            if default_limit is not None:
                params["limit"] = default_limit
        if arguments.get("offset") is not None:
            params["offset"] = arguments.get("offset")
        if arguments.get("order"):
            params["order"] = arguments.get("order")

        select = arguments.get("select")
        if select:
            if isinstance(select, list):
                params["select"] = ",".join(str(x) for x in select if x)
            else:
                params["select"] = str(select)

        # Advanced filters: caller provides PostgREST expressions, e.g.:
        # {"linear_sequence": "ilike.*KVF*", "structure_type": "eq.Linear peptide"}
        raw_filters = arguments.get("filters") or {}
        if isinstance(raw_filters, Mapping):
            for k, v in raw_filters.items():
                if k and v is not None:
                    params[str(k)] = str(v)

        # Shorthand filters: map friendly args into PostgREST expressions.
        # Example in tool config:
        # "shorthand_filters": {"sequence_contains": {"column": "linear_sequence",
        #                                             "op": "ilike_contains"}}
        shorthand = fields.get("shorthand_filters") or {}
        if isinstance(shorthand, Mapping):
            for arg_name, spec in shorthand.items():
                if not arg_name:
                    continue
                val = arguments.get(arg_name)
                if val is None:
                    continue
                if not isinstance(spec, Mapping):
                    continue
                column = spec.get("column") or arg_name
                op = spec.get("op") or "eq"
                if op == "eq":
                    params[str(column)] = f"eq.{val}"
                elif op == "ilike_contains":
                    params[str(column)] = f"ilike.*{val}*"
                elif op == "raw":
                    params[str(column)] = str(val)

        timeout_s = fields.get("timeout", 30)
        try:
            resp = request_with_retry(
                requests,
                "GET",
                url,
                params=params,
                timeout=timeout_s,
                headers=dict(self._COUNT_HEADER),
            )

            if not (200 <= resp.status_code < 300):
                detail: Any
                try:
                    detail = resp.json()
                except Exception:
                    detail = resp.text[:2000]
                return {
                    "status": "error",
                    "url": resp.url,
                    "status_code": resp.status_code,
                    "error": "HTTP request failed",
                    "detail": detail,
                }

            try:
                data: Any = resp.json()
            except Exception:
                data = resp.text

            out: Dict[str, Any] = {
                "status": "success",
                "url": resp.url,
                "data": data,
            }
            if isinstance(data, list):
                offset = params.get("offset") or 0
                try:
                    offset = max(0, int(offset))
                except (TypeError, ValueError):
                    offset = 0
                total = self._parse_content_range(
                    (getattr(resp, "headers", None) or {}).get("Content-Range")
                )
                out["count"] = len(data)
                out["offset"] = offset
                out["limit"] = params.get("limit")
                out["total_matches"] = total
                out["total_matches_is_exact"] = total is not None
                if total is None:
                    out["has_more"] = None
                    out["next_offset"] = None
                    out["result_set_complete"] = None
                else:
                    next_offset = offset + len(data)
                    out["has_more"] = next_offset < total
                    out["next_offset"] = next_offset if next_offset < total else None
                    out["result_set_complete"] = offset == 0 and len(data) == total
            return out

        except Exception as e:
            return {"status": "error", "url": url, "error": str(e)}
