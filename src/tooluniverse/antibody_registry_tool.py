"""
Antibody Registry tool for ToolUniverse.

The Antibody Registry (antibodyregistry.org, a SciCrunch/RRID resource)
assigns a persistent RRID (e.g. ``AB_2298772``) to every research antibody
and records its vendor, catalog number, target, clonality, host/source
organism, conjugate, applications, and defining citation. Journals
increasingly require antibody RRIDs for reproducibility, so this tool lets an
agent (a) search 3M+ antibodies by target/keyword and (b) resolve a specific
RRID to its full provenance record.

API: https://www.antibodyregistry.org/api (public, no authentication).
Search uses the full-text endpoint ``/api/fts-antibodies?q=...``; ``/api/antibodies``
without a query simply lists the whole database.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

ANTIBODY_API = "https://www.antibodyregistry.org/api"

# The raw record has ~38 fields, many internal (insert/curate timestamps, ix,
# feedback). Surface the scientifically useful subset plus the derived RRID.
_USEFUL_FIELDS = (
    "abName",
    "abTarget",
    "abTargetUniprotId",
    "abTargetEntrezId",
    "uniprotId",
    "clonality",
    "cloneId",
    "epitope",
    "targetSpecies",
    "sourceOrganism",
    "productConjugate",
    "productIsotype",
    "productForm",
    "applications",
    "vendorName",
    "vendorUrl",
    "catalogNum",
    "catAlt",
    "commercialType",
    "definingCitation",
    "numOfCitation",
    "comments",
    "url",
    "status",
    # The registry marks a withdrawn product "Discontinued" here. It was never
    # surfaced, so a discontinued antibody read exactly like one still for sale:
    # 7 of the first 100 "phospho" search hits carry it (measured 2026-12-28).
    "discDate",
)


def _normalize(item: Dict[str, Any]) -> Dict[str, Any]:
    """Trim a raw antibody record to useful fields and add the derived RRID."""
    out = {k: item.get(k) for k in _USEFUL_FIELDS if item.get(k) not in (None, "")}
    if "discDate" in out:
        out["discontinued"] = out.pop("discDate")
    ab_id = item.get("abId")
    if ab_id is not None:
        out["rrid"] = f"AB_{ab_id}"
        out["ab_id"] = ab_id
    return out


@register_tool("AntibodyRegistryTool")
class AntibodyRegistryTool(BaseTool):
    """Search and resolve research antibodies in the Antibody Registry (RRID)."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self.operation: str = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.operation
        if operation == "search":
            return self._search(arguments)
        if operation == "get_by_rrid":
            return self._get_by_rrid(arguments)
        return {
            "status": "error",
            "error": f"Unknown operation: {operation}. Supported: search, get_by_rrid.",
        }

    def _request(self, path: str, params: Dict[str, Any] | None = None):
        try:
            resp = requests.get(
                f"{ANTIBODY_API}/{path}",
                params=params or {},
                headers={"Accept": "application/json"},
                timeout=self.timeout,
            )
        except requests.Timeout:
            return None, {
                "status": "error",
                "error": f"Antibody Registry request timed out after {self.timeout}s.",
            }
        except requests.exceptions.RequestException as e:
            return None, {
                "status": "error",
                "error": f"Failed to reach Antibody Registry: {str(e)}",
            }
        if resp.status_code != 200:
            return None, {
                "status": "error",
                "error": f"Antibody Registry returned HTTP {resp.status_code}",
                "detail": resp.text[:300],
            }
        try:
            return resp.json(), None
        except ValueError:
            return None, {
                "status": "error",
                "error": "Antibody Registry returned a non-JSON response.",
            }

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query") or arguments.get("q")
        if not query or not str(query).strip():
            return {
                "status": "error",
                "error": "Parameter 'query' is required (e.g. a target like 'GFAP' or 'anti-CD3').",
            }
        try:
            # `limit` is the name nearly every other ToolUniverse search takes,
            # and it was accepted and ignored here: size=10 answered a caller
            # who asked for limit=50.
            raw_size = arguments.get("size", arguments.get("limit", 10))
            raw_page = arguments.get("page", 1)
            if isinstance(raw_size, bool) or isinstance(raw_page, bool):
                raise ValueError
            size = int(raw_size)
            page = int(raw_page)  # pages start at 1
            if (
                isinstance(raw_size, float)
                and not raw_size.is_integer()
                or isinstance(raw_page, float)
                and not raw_page.is_integer()
                or not 1 <= size <= 500
                or page < 1
            ):
                raise ValueError
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": (
                    "Parameter 'size' must be an integer from 1 to 500 and "
                    "'page' must be an integer starting at 1."
                ),
            }

        body, err = self._request(
            "fts-antibodies", {"q": str(query), "size": size, "page": page}
        )
        if err:
            return err

        items: List[Dict[str, Any]] = (
            body.get("items", []) if isinstance(body, dict) else []
        )
        total_matches = body.get("totalElements") if isinstance(body, dict) else None
        current_page = body.get("page", page) if isinstance(body, dict) else page
        total_pages = (
            (total_matches + size - 1) // size
            if isinstance(total_matches, int)
            else None
        )
        has_more = (
            current_page < total_pages
            if isinstance(current_page, int) and isinstance(total_pages, int)
            else len(items) >= size
        )
        return {
            "status": "success",
            "data": [_normalize(it) for it in items],
            "metadata": {
                "source": "Antibody Registry (antibodyregistry.org)",
                "query": str(query),
                "total_matches": total_matches,
                "total_pages": total_pages,
                "returned": len(items),
                "size": size,
                "page": current_page,
                "has_more": has_more,
                "truncated": has_more,
                "next_page": current_page + 1 if has_more else None,
            },
        }

    def _get_by_rrid(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        rrid = arguments.get("rrid") or arguments.get("ab_id")
        if rrid is None or not str(rrid).strip():
            return {
                "status": "error",
                "error": "Parameter 'rrid' is required (e.g. 'AB_2298772' or '2298772').",
            }
        # Accept 'AB_2298772', 'RRID:AB_2298772', or a bare numeric id.
        numeric = str(rrid).strip().upper().replace("RRID:", "").replace("AB_", "")
        if not numeric.isdigit():
            return {
                "status": "error",
                "error": f"Invalid RRID '{rrid}'. Expected 'AB_<number>' or a numeric antibody id.",
            }

        body, err = self._request(f"antibodies/{numeric}")
        if err:
            return err

        records = body if isinstance(body, list) else [body]
        records = [r for r in records if isinstance(r, dict)]
        if not records:
            return {
                "status": "error",
                "error": f"No antibody found for RRID AB_{numeric}.",
            }
        # One RRID can hold several vendor listings: the registry answers
        # AB_2298772 -- the example in this tool's own description -- with both
        # Millipore MAB377 and Sigma-Aldrich MAB377, each with its own name,
        # clonality and defining citations. Returning records[0] alone dropped
        # the current supplier of an antibody whose vendor was acquired, and
        # said nothing. 2 of 59 sampled RRIDs resolve to more than one listing
        # (measured 2026-12-28).
        listings = [_normalize(r) for r in records]
        data = dict(listings[0])
        data["vendor_listing_count"] = len(listings)
        data["additional_vendor_listings"] = listings[1:]
        metadata = {
            "source": "Antibody Registry (antibodyregistry.org)",
            "rrid": f"AB_{numeric}",
            "vendor_listing_count": len(listings),
        }
        if len(listings) > 1:
            vendors = [r.get("vendorName") or "unnamed vendor" for r in listings]
            metadata["note"] = (
                f"RRID AB_{numeric} is registered against {len(listings)} vendor "
                f"listings ({', '.join(vendors)}). The fields at the top of `data` "
                "are the first of them; the rest are in "
                "`data.additional_vendor_listings`."
            )
        return {
            "status": "success",
            "data": data,
            "metadata": metadata,
        }
