"""
COCONUT tools for ToolUniverse -- the COlleCtion of Open NatUral producTs.

COCONUT (https://coconut.naturalproducts.net) is the largest open, aggregated
collection of elucidated natural-product structures (hundreds of thousands of
compounds) assembled from dozens of source databases. These tools wrap its one
public endpoint, the Advanced Molecule Search (POST /api/search), to look up
natural products by name, SMILES structure, or InChIKey and to fetch a single
compound by its COCONUT identifier.

Scope of the PUBLIC API (documented honestly so callers are not misled):
each matched compound carries its COCONUT id, canonical SMILES (structure),
name, IUPAC name, annotation level, and the COUNTS of linked source organisms,
literature citations, geographic records, and collections. The producing
organism *names*, molecular formula, and InChI live behind the authenticated
Orion REST API (GET/POST /api/molecules*, which answers HTTP 401 without a
token) and are therefore not available from these tools. organism_count > 0
signals the compound has documented natural sources; use the COCONUT id on the
website to see them.

API: POST https://coconut.naturalproducts.net/api/search  (public, JSON, no key)
  body: {"query": "...", "type": "text" | "inchikey" (omit for SMILES),
         "limit": <per page>, "page": <1-based>}
  response: {"data": {"data": [ ...compounds... ], "total": N, "current_page": P,
             "last_page": L, "per_page": PP}}
"""

import re
from typing import Any, Dict, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

COCONUT_SEARCH_URL = "https://coconut.naturalproducts.net/api/search"
_UA = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"
_ID_RE = re.compile(r"^CNP\d{7}(\.\d+)?$", re.IGNORECASE)


def _summarize(c: Dict[str, Any]) -> Dict[str, Any]:
    """Normalized projection of one COCONUT search hit.

    source_record (added by the callers) preserves every upstream field, so
    this projection is a convenience, not the whole record.
    """
    return {
        "coconut_id": c.get("identifier"),
        "name": c.get("name"),
        "iupac_name": c.get("iupac_name"),
        "canonical_smiles": c.get("canonical_smiles"),
        "annotation_level": c.get("annotation_level"),
        "organism_count": c.get("organism_count"),
        "citation_count": c.get("citation_count"),
        "geo_count": c.get("geo_count"),
        "collection_count": c.get("collection_count"),
    }


def _post_search(
    query: str, search_type: Optional[str], limit: int, page: int, timeout: int
) -> Dict[str, Any]:
    """POST the Advanced Molecule Search; return the inner data object.

    Returns {"__error__": {...}} on failure so callers can forward it.
    """
    body: Dict[str, Any] = {"query": query, "limit": limit, "page": page}
    if search_type:
        body["type"] = search_type
    try:
        resp = requests.post(
            COCONUT_SEARCH_URL,
            json=body,
            headers={
                "Accept": "application/json",
                "Content-Type": "application/json",
                "User-Agent": _UA,
            },
            timeout=timeout,
        )
    except requests.exceptions.Timeout:
        return {
            "__error__": {
                "status": "error",
                "error": f"COCONUT request timed out after {timeout}s",
            }
        }
    except requests.exceptions.RequestException as e:
        return {
            "__error__": {"status": "error", "error": f"COCONUT request failed: {e}"}
        }

    if resp.status_code == 500 and not search_type:
        # The default (structure) mode parses query as SMILES in SQL; a 500 here
        # is almost always an unparseable SMILES rather than a server outage.
        return {
            "__error__": {
                "status": "error",
                "error": (
                    "COCONUT could not parse the query as a SMILES structure. "
                    "Use search_type='name' or 'inchikey' for non-structure queries."
                ),
            }
        }
    try:
        resp.raise_for_status()
    except requests.exceptions.HTTPError as e:
        code = e.response.status_code if e.response is not None else "?"
        return {"__error__": {"status": "error", "error": f"COCONUT HTTP {code}"}}
    try:
        payload = resp.json()
    except ValueError:
        return {
            "__error__": {
                "status": "error",
                "error": "COCONUT returned a non-JSON response",
            }
        }

    inner = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(inner, dict) or not isinstance(inner.get("data"), list):
        return {
            "__error__": {
                "status": "error",
                "error": "COCONUT returned an unexpected search payload",
            }
        }
    return inner


@register_tool("COCONUTSearchTool")
class COCONUTSearchTool(BaseTool):
    """Search COCONUT natural products by name, SMILES, or InChIKey."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = dict(arguments or {})
        query = arguments.get("query")
        if not isinstance(query, str) or not query.strip():
            return {
                "status": "error",
                "error": "'query' is required (a name, SMILES, or InChIKey)",
            }
        query = query.strip()

        search_type = arguments.get("search_type", "name")
        if search_type not in ("name", "smiles", "inchikey"):
            return {
                "status": "error",
                "error": "search_type must be one of 'name', 'smiles', 'inchikey'",
            }

        limit = arguments.get("limit", 10)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            return {
                "status": "error",
                "error": "limit must be an integer between 1 and 100",
            }
        page = arguments.get("page", 1)
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return {"status": "error", "error": "page must be an integer >= 1"}

        # name -> "text"; inchikey -> "inchikey"; smiles -> default (no type).
        api_type = {"name": "text", "inchikey": "inchikey", "smiles": None}[search_type]

        inner = _post_search(query, api_type, limit, page, self.timeout)
        if "__error__" in inner:
            return inner["__error__"]

        hits = [c for c in inner["data"] if isinstance(c, dict)]
        results = []
        for c in hits:
            row = _summarize(c)
            row["source_record"] = c
            results.append(row)

        total = inner.get("total")
        last_page = inner.get("last_page")
        current_page = inner.get("current_page", page)
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "query": query,
                "search_type": search_type,
                "total_results": total,
                "returned": len(results),
                "limit": limit,
                "page": current_page,
                "last_page": last_page,
                "has_more": bool(
                    isinstance(last_page, int)
                    and isinstance(current_page, int)
                    and current_page < last_page
                ),
                "source": "COCONUT",
            },
        }


@register_tool("COCONUTCompoundTool")
class COCONUTCompoundTool(BaseTool):
    """Get a single COCONUT compound by its COCONUT identifier."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("fields", {}).get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = dict(arguments or {})
        unknown = sorted(set(arguments) - {"coconut_id"})
        if unknown:
            return {
                "status": "error",
                "error": f"Unknown parameter(s): {', '.join(unknown)}",
            }
        raw = arguments.get("coconut_id")
        if not isinstance(raw, str) or not raw.strip():
            return {
                "status": "error",
                "error": "'coconut_id' is required (e.g. 'CNP0103504')",
            }
        coconut_id = raw.strip()
        if not _ID_RE.match(coconut_id):
            return {
                "status": "error",
                "error": "coconut_id must be 'CNP' followed by 7 digits, optionally '.<version>' (e.g. CNP0103504 or CNP0103504.0)",
            }
        base_id = coconut_id.split(".")[0].upper()

        inner = _post_search(coconut_id, "text", 10, 1, self.timeout)
        if "__error__" in inner:
            return inner["__error__"]

        match = None
        for c in inner["data"]:
            if not isinstance(c, dict):
                continue
            ident = str(c.get("identifier") or "")
            if ident.split(".")[0].upper() == base_id:
                match = c
                break
        if match is None:
            return {
                "status": "error",
                "error": f"COCONUT compound not found: {coconut_id}",
                "query_coconut_id": coconut_id,
            }

        data = _summarize(match)
        data["source_record"] = match
        return {
            "status": "success",
            "data": data,
            "metadata": {
                "query_coconut_id": coconut_id,
                "resolved_identifier": match.get("identifier"),
                "source": "COCONUT",
                "source_record_complete": True,
                "source_field_count": len(match),
                "source_fields": sorted(match),
                "note": (
                    "Public search returns structure (SMILES), names, annotation level, and "
                    "source/citation COUNTS. Molecular formula, InChI, and organism names require "
                    "the authenticated COCONUT Orion API and are not included."
                ),
            },
        }
