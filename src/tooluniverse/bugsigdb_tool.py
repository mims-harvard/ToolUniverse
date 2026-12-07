"""
BugSigDB API Tool

Provides programmatic access to BugSigDB (https://bugsigdb.org), a community
curated database of published microbial signatures: sets of microbes reported
as increased or decreased in a host condition relative to a control group.

This tool reads the official machine-readable full export maintained by the
BugSigDB team (waldronlab/BugSigDBExports, `full_dump.csv`, one row per
signature). BugSigDB itself is a MediaWiki whose Cargo query API is disabled,
so the published CSV export is the supported programmatic data source.

Supports:
- Searching signatures (microbe-condition associations) by condition, body site
  and/or taxon
- Listing the curated conditions with signature counts

Export source:
https://raw.githubusercontent.com/waldronlab/BugSigDBExports/devel/full_dump.csv

Note on filtering: the full export is a single CSV, so this tool downloads it
and filters locally (case-insensitive substring matching). A short-lived
in-process cache avoids re-downloading on every call. Each returned row keeps
all BugSigDB columns and adds a parsed ``taxa`` list; the association direction
is in the ``Abundance in Group 1`` column ('increased' or 'decreased').
"""

import csv
import io
import time
import threading
from typing import Dict, Any, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

BUGSIGDB_DUMP_URL = (
    "https://raw.githubusercontent.com/waldronlab/BugSigDBExports/devel/full_dump.csv"
)
USER_AGENT = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"
_CACHE_TTL_SECONDS = 3600

# Module-level cache: key -> (timestamp, rows)
_CACHE: Dict[str, Any] = {}
_CACHE_LOCK = threading.Lock()


@register_tool("BugSigDBTool")
class BugSigDBTool(BaseTool):
    """Query the BugSigDB microbial signature database.

    Handles two operations: ``search_signatures`` and ``list_conditions``.
    The operation is taken from the ``operation`` argument.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    # ------------------------------------------------------------------ #
    # Data loading with simple TTL cache
    # ------------------------------------------------------------------ #
    def _load_rows(self) -> List[Dict[str, Any]]:
        """Download and parse full_dump.csv, caching for _CACHE_TTL_SECONDS."""
        now = time.time()
        with _CACHE_LOCK:
            cached = _CACHE.get("rows")
            if cached is not None and (now - cached[0]) < _CACHE_TTL_SECONDS:
                return cached[1]

        response = requests.get(
            BUGSIGDB_DUMP_URL,
            headers={"User-Agent": USER_AGENT},
            timeout=30,
        )
        response.raise_for_status()
        text = response.text

        # The export starts with a comment banner line ('# BugSigDB ...');
        # the real header is the first line that is not a comment.
        lines = text.splitlines(keepends=True)
        start = 0
        for idx, line in enumerate(lines):
            if not line.lstrip().startswith("#") and line.count(",") > 5:
                start = idx
                break
        reader = csv.DictReader(io.StringIO("".join(lines[start:])))
        rows = list(reader)

        with _CACHE_LOCK:
            _CACHE["rows"] = (now, rows)
        return rows

    @staticmethod
    def _parse_taxa(row: Dict[str, Any]) -> List[str]:
        raw = row.get("MetaPhlAn taxon names") or ""
        if raw in ("", "NA"):
            return []
        return [t for t in (p.strip() for p in raw.split(",")) if t]

    def run(self, arguments: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        arguments = arguments or {}
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required argument: operation"}

        try:
            if operation == "search_signatures":
                return self._search_signatures(arguments)
            if operation == "list_conditions":
                return self._list_conditions(arguments)
            return {"status": "error", "error": f"Unknown operation: {operation}"}
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "BugSigDB request timed out after 30s"}
        except requests.exceptions.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "unknown"
            return {"status": "error", "error": f"BugSigDB HTTP error {code}"}
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"BugSigDB request failed: {exc}"}
        except csv.Error as exc:
            return {
                "status": "error",
                "error": f"Could not parse BugSigDB export: {exc}",
            }
        except Exception as exc:  # pragma: no cover - defensive
            return {"status": "error", "error": f"Unexpected error: {exc}"}

    # ------------------------------------------------------------------ #
    # Operations
    # ------------------------------------------------------------------ #
    def _search_signatures(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        condition = arguments.get("condition")
        body_site = arguments.get("body_site")
        taxon = arguments.get("taxon")
        if not condition and not body_site and not taxon:
            return {
                "status": "error",
                "error": "Provide at least one of: condition, body_site, taxon",
            }

        limit = arguments.get("limit")
        if limit is None:
            limit = 50
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit must be an integer"}
        if limit < 1:
            return {"status": "error", "error": "limit must be >= 1"}

        rows = self._load_rows()

        cond_q = condition.lower().strip() if condition else None
        site_q = body_site.lower().strip() if body_site else None
        taxon_q = taxon.lower().strip() if taxon else None

        matches: List[Dict[str, Any]] = []
        for row in rows:
            if cond_q and cond_q not in (row.get("Condition") or "").lower():
                continue
            if site_q and site_q not in (row.get("Body site") or "").lower():
                continue
            if (
                taxon_q
                and taxon_q not in (row.get("MetaPhlAn taxon names") or "").lower()
            ):
                continue
            enriched = dict(row)
            enriched["taxa"] = self._parse_taxa(row)
            matches.append(enriched)

        total = len(matches)
        return {
            "status": "success",
            "data": matches[:limit],
            "metadata": {
                "total_matches": total,
                "returned": min(total, limit),
                "limit": limit,
                "filters": {
                    "condition": condition,
                    "body_site": body_site,
                    "taxon": taxon,
                },
                "note": (
                    "BugSigDB's wiki Cargo query API is disabled, so this tool "
                    "downloaded the official full_dump.csv export and filtered "
                    "client-side with case-insensitive substring matching. Each "
                    "row is a signature; 'Abundance in Group 1' is the direction "
                    "('increased'/'decreased') and 'taxa' lists the member "
                    "microbes. All export columns are preserved per row."
                ),
                "source": BUGSIGDB_DUMP_URL,
            },
        }

    def _list_conditions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        rows = self._load_rows()
        search = arguments.get("search")
        q = search.lower().strip() if search else None

        counts: Dict[str, int] = {}
        for row in rows:
            cond = (row.get("Condition") or "").strip()
            if not cond or cond == "NA":
                continue
            if q and q not in cond.lower():
                continue
            counts[cond] = counts.get(cond, 0) + 1

        data = [
            {"condition": cond, "signature_count": n}
            for cond, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        return {
            "status": "success",
            "data": data,
            "metadata": {
                "count": len(data),
                "filter": {"search": search} if search else None,
                "source": BUGSIGDB_DUMP_URL,
            },
        }
