"""European Medicines Agency (EMA) EPAR Medicines tool for ToolUniverse.

Queries the official EMA open JSON medicines dataset
(https://www.ema.europa.eu/en/documents/report/medicines-output-medicines_json-report_en.json)
containing all centrally authorised EU human and veterinary medicines,
therapeutic indications, pharmacotherapeutic groups, ATC codes, regulatory
status, orphan/conditional/additional-monitoring flags, and official EPAR URLs.

No API key required. Uses a process-local 15-minute TTL cache to avoid
re-downloading the ~5 MB catalog on repeated lookups within a session.
"""

from __future__ import annotations

import html
import threading
import time
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

EMA_MEDICINES_JSON_URL = (
    "https://www.ema.europa.eu/en/documents/report/"
    "medicines-output-medicines_json-report_en.json"
)
_CACHE_TTL_SECONDS = 900
_CACHE_LOCK = threading.Lock()
_CACHE_DATA: Optional[List[Dict[str, Any]]] = None
_CACHE_META: Dict[str, Any] = {}
_CACHE_TIME: float = 0.0


def _norm(value: Any) -> str:
    return " ".join(str(value or "").strip().lower().split())


def _unescape_entities(value: Any) -> Any:
    """Recursively decode HTML entities (e.g. &nbsp;, &amp;) in string values.

    The EMA source catalog embeds HTML entities in free-text fields such as
    therapeutic_indication; decode them once at load so downstream consumers
    receive plain text.
    """
    if isinstance(value, str):
        return html.unescape(value).replace("\xa0", " ")
    if isinstance(value, list):
        return [_unescape_entities(v) for v in value]
    if isinstance(value, dict):
        return {k: _unescape_entities(v) for k, v in value.items()}
    return value


def _is_yes(value: Any) -> bool:
    return _norm(value) in ("yes", "true", "1")


def _load_ema_catalog(timeout: int = 30) -> tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Fetch and cache the official EMA medicines JSON catalog."""
    global _CACHE_DATA, _CACHE_META, _CACHE_TIME
    now = time.monotonic()
    with _CACHE_LOCK:
        if _CACHE_DATA is not None and (now - _CACHE_TIME) < _CACHE_TTL_SECONDS:
            return _CACHE_DATA, _CACHE_META

    resp = requests.get(
        EMA_MEDICINES_JSON_URL,
        timeout=timeout,
        headers={
            "User-Agent": "ToolUniverse/1.6 (https://github.com/mims-harvard/ToolUniverse)"
        },
    )
    resp.raise_for_status()
    payload = resp.json()
    if isinstance(payload, dict) and isinstance(payload.get("data"), list):
        rows = payload["data"]
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    elif isinstance(payload, list):
        rows = payload
        meta = {"total_records": len(rows)}
    else:
        raise ValueError("Unexpected EMA JSON payload structure")

    rows = [_unescape_entities(r) for r in rows]

    with _CACHE_LOCK:
        _CACHE_DATA = rows
        _CACHE_META = meta
        _CACHE_TIME = time.monotonic()
    return rows, meta


def _summarize_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Return a concise, faithful summary of an EMA medicine record.

    Every field below is already in the catalog row this tool downloads. The
    summary used to stop after ``medicine_status`` and four of the nine
    regulatory flags, so a search answer could not say who holds the
    authorisation, when the Commission decided, or that an authorisation had
    been refused, suspended or revoked. Measured 2026-12-29 on the live
    catalog (2,778 records): 89 records carry a refusal date, 352 a
    withdrawal/expiry/revocation/lapse date and 1 a suspension date, and
    ``medicine_status`` does not always show it -- Menveo
    (EMEA/H/C/001095) and Zavesca both read "Authorised" while carrying a
    refusal date, because the refusal was of a later application on the same
    product. ``marketing_authorisation_developer_applicant_holder`` is
    populated on every record and was never surfaced.
    """
    return {
        "name_of_medicine": row.get("name_of_medicine"),
        "ema_product_number": row.get("ema_product_number"),
        "category": row.get("category"),
        "medicine_status": row.get("medicine_status"),
        "opinion_status": row.get("opinion_status"),
        "active_substance": row.get("active_substance"),
        "inn_common_name": row.get("international_non_proprietary_name_common_name"),
        "atc_code": row.get("atc_code_human") or row.get("atcvet_code_veterinary"),
        "pharmacotherapeutic_group": (
            row.get("pharmacotherapeutic_group_human")
            or row.get("pharmacotherapeutic_group_veterinary")
        ),
        "therapeutic_area_mesh": row.get("therapeutic_area_mesh"),
        "therapeutic_indication": row.get("therapeutic_indication"),
        "marketing_authorisation_holder": row.get(
            "marketing_authorisation_developer_applicant_holder"
        ),
        "species_veterinary": row.get("species_veterinary"),
        "orphan_medicine": row.get("orphan_medicine"),
        "conditional_approval": row.get("conditional_approval"),
        "exceptional_circumstances": row.get("exceptional_circumstances"),
        "accelerated_assessment": row.get("accelerated_assessment"),
        "advanced_therapy": row.get("advanced_therapy"),
        "prime_priority_medicine": row.get("prime_priority_medicine"),
        "additional_monitoring": row.get("additional_monitoring"),
        "patient_safety": row.get("patient_safety"),
        "biosimilar": row.get("biosimilar"),
        "generic": row.get("generic"),
        "marketing_authorisation_date": row.get("marketing_authorisation_date"),
        "european_commission_decision_date": row.get(
            "european_commission_decision_date"
        ),
        "opinion_adopted_date": row.get("opinion_adopted_date"),
        "refusal_of_marketing_authorisation_date": row.get(
            "refusal_of_marketing_authorisation_date"
        ),
        "suspension_of_marketing_authorisation_date": row.get(
            "suspension_of_marketing_authorisation_date"
        ),
        "withdrawal_expiry_revocation_lapse_date": row.get(
            "withdrawal_expiry_revocation_lapse_of_marketing_authorisation_date"
        ),
        "withdrawal_of_application_date": row.get("withdrawal_of_application_date"),
        "latest_procedure_affecting_product_information": row.get(
            "latest_procedure_affecting_product_information"
        ),
        "revision_number": row.get("revision_number"),
        "first_published_date": row.get("first_published_date"),
        "last_updated_date": row.get("last_updated_date"),
        "medicine_url": row.get("medicine_url"),
    }


@register_tool("EMAMedicinesTool")
class EMAMedicinesTool(BaseTool):
    """Query centrally authorised medicines from the European Medicines Agency (EMA)."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}
        operation = (
            arguments.get("operation")
            or (self.tool_config["parameter"]["properties"]["operation"]["const"])
        )
        try:
            if operation == "search":
                return self._search(arguments)
            if operation == "get_details":
                return self._get_details(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation '{operation}'. Supported: search, get_details",
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "EMA API request timed out after 30s"}
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"EMA API HTTP error {code}"}
        except Exception as e:  # noqa: BLE001 - tools must never raise
            return {"status": "error", "error": f"EMA lookup failed: {str(e)}"}

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query")
        atc_code = arguments.get("atc_code")
        category = arguments.get("category")
        status_filter = arguments.get("medicine_status")
        orphan_only = arguments.get("orphan_only")
        limit = arguments.get("limit")

        q_norm = _norm(query)
        atc_norm = _norm(atc_code)
        cat_norm = _norm(category)
        stat_norm = _norm(status_filter)

        if not q_norm and not atc_norm and not orphan_only:
            return {
                "status": "error",
                "error": "Provide at least one search filter: 'query', 'atc_code', or 'orphan_only=true'",
            }

        try:
            max_results = int(limit) if limit is not None else 10
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "'limit' must be an integer between 1 and 50",
            }
        max_results = max(1, min(max_results, 50))

        # The catalog is already in memory, so every match is reachable -- but
        # only through an offset. Without one, `orphan_only=true` could show 50
        # of the 254 EU orphan medicines and the other 204 could not be reached
        # at all, with nothing in the answer saying the list was cut.
        offset_raw = arguments.get("offset")
        try:
            offset = int(offset_raw) if offset_raw is not None else 0
        except (TypeError, ValueError):
            return {"status": "error", "error": "'offset' must be a whole number >= 0"}
        if isinstance(offset_raw, bool) or offset < 0:
            return {"status": "error", "error": "'offset' must be a whole number >= 0"}

        rows, meta = _load_ema_catalog(timeout=30)
        q_tokens = [t for t in q_norm.split() if len(t) >= 2] if q_norm else []

        scored: List[tuple[int, Dict[str, Any]]] = []
        for row in rows:
            if cat_norm and _norm(row.get("category")) != cat_norm:
                continue
            if stat_norm and stat_norm not in _norm(row.get("medicine_status")):
                continue
            if orphan_only and not _is_yes(row.get("orphan_medicine")):
                continue

            row_atc = _norm(
                row.get("atc_code_human") or row.get("atcvet_code_veterinary")
            )
            if atc_norm and not row_atc.startswith(atc_norm):
                continue

            rank = 0
            if q_norm:
                name = _norm(row.get("name_of_medicine"))
                subst = _norm(row.get("active_substance"))
                inn = _norm(row.get("international_non_proprietary_name_common_name"))
                mesh = _norm(row.get("therapeutic_area_mesh"))
                group = _norm(row.get("pharmacotherapeutic_group_human"))
                indic = _norm(row.get("therapeutic_indication"))
                haystack = " ".join((name, subst, inn, mesh, group, indic))

                if q_norm == name or q_norm == subst or q_norm == inn:
                    rank = 100
                elif q_norm in name or q_norm in subst or q_norm in inn:
                    rank = 80
                elif q_norm in mesh or q_norm in group:
                    rank = 60
                elif q_norm in indic:
                    rank = 40
                elif q_tokens and all(tok in haystack for tok in q_tokens):
                    rank = 25
                else:
                    continue
            else:
                rank = 10

            # Prefer Authorised human medicines on ties
            if _norm(row.get("medicine_status")) == "authorised":
                rank += 5
            if _norm(row.get("category")) == "human":
                rank += 2
            scored.append((rank, row))

        scored.sort(key=lambda pair: (-pair[0], _norm(pair[1].get("name_of_medicine"))))
        total = len(scored)
        window = scored[offset : offset + max_results]
        matches = [_summarize_row(r) for _, r in window]
        has_more = offset + len(matches) < total
        return {
            "status": "success",
            "data": matches,
            "metadata": {
                "total_matches": total,
                "total_matches_is_exact": True,
                "returned": len(matches),
                "offset": offset,
                "limit": max_results,
                "has_more": has_more,
                "next_offset": offset + len(matches) if has_more else None,
                "truncated": has_more,
                "result_set_complete": offset == 0 and not has_more,
                "offset_past_last_match": bool(total and offset >= total),
                "catalog_total_records": meta.get("total_records", len(rows)),
                "catalog_timestamp": meta.get("timestamp"),
                "source": "European Medicines Agency (EMA) EPAR Medicines JSON",
            },
        }

    def _get_details(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        prod_num = arguments.get("ema_product_number")
        med_name = arguments.get("medicine_name")
        p_norm = _norm(prod_num)
        n_norm = _norm(med_name)

        if not p_norm and not n_norm:
            return {
                "status": "error",
                "error": "Provide either 'ema_product_number' or 'medicine_name'",
            }

        rows, meta = _load_ema_catalog(timeout=30)
        best: Optional[Dict[str, Any]] = None
        # How the record was found, and what else it could have been. The
        # substring step below answers with the FIRST row whose name or
        # substance merely contains the text asked for: medicine_name="insulin"
        # returns "Kyinsu", one of 104 catalog records containing "insulin",
        # and nothing in the answer used to say the match was approximate or
        # that there were others.
        matched_by: Optional[str] = None
        other_candidates: List[str] = []

        if p_norm:
            for row in rows:
                if _norm(row.get("ema_product_number")) == p_norm:
                    best = row
                    matched_by = "ema_product_number"
                    break
        if best is None and n_norm:
            # Exact medicine name or active substance match first, then substring
            for row in rows:
                if _norm(row.get("name_of_medicine")) == n_norm:
                    best = row
                    matched_by = "exact_medicine_name"
                    break
            if best is None:
                for row in rows:
                    if (
                        _norm(row.get("active_substance")) == n_norm
                        or _norm(
                            row.get("international_non_proprietary_name_common_name")
                        )
                        == n_norm
                    ):
                        best = row
                        matched_by = "exact_active_substance_or_inn"
                        break
            if best is None:
                partial = [
                    row
                    for row in rows
                    if n_norm in _norm(row.get("name_of_medicine"))
                    or n_norm in _norm(row.get("active_substance"))
                ]
                if partial:
                    best = partial[0]
                    matched_by = "substring_fallback"
                    other_candidates = [
                        str(row.get("name_of_medicine")) for row in partial[1:21]
                    ]

        if best is None:
            return {
                "status": "error",
                "error": (
                    f"No EMA medicine record found for "
                    f"ema_product_number={prod_num!r}, medicine_name={med_name!r}. "
                    "Note: EMA's central EPAR catalog covers centrally authorised EU "
                    "medicines; older nationally authorised generics may not appear."
                ),
            }

        metadata: Dict[str, Any] = {
            "requested_ema_product_number": prod_num,
            "requested_medicine_name": med_name,
            "resolved_medicine": best.get("name_of_medicine"),
            "resolved_ema_product_number": best.get("ema_product_number"),
            "matched_by": matched_by,
            "is_exact_match": matched_by != "substring_fallback",
            "catalog_timestamp": meta.get("timestamp"),
            "source": "European Medicines Agency (EMA) EPAR Medicines JSON",
        }
        if matched_by == "substring_fallback":
            metadata["other_matching_medicines"] = other_candidates
            metadata["note"] = (
                f"No EMA record is named {med_name!r} exactly. This is the first of "
                f"{len(other_candidates) + 1}+ records whose name or active substance "
                f"contains it; other_matching_medicines lists the next ones. Use "
                f"EMA_search_medicines to see them all, or an exact name or EMA "
                f"product number for one record."
            )
        return {
            "status": "success",
            "data": dict(best),
            "metadata": metadata,
        }
