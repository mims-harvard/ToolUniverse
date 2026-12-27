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
and filters locally (case-insensitive substring matching). The table is kept on
disk as an SQLite file and checked for changes after an hour; parsed in memory
it took about 450 MB. Each returned row keeps all BugSigDB columns and adds a
parsed ``taxa`` list; the association direction is in the ``Abundance in Group
1`` column ('increased' or 'decreased').
"""

import csv
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .bulk_table import BulkTable
from .tool_registry import register_tool

BUGSIGDB_DUMP_URL = (
    "https://raw.githubusercontent.com/waldronlab/BugSigDBExports/devel/full_dump.csv"
)
USER_AGENT = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"

_TABLE = BulkTable(
    "bugsigdb_full_dump",
    BUGSIGDB_DUMP_URL,
    required=("Condition", "Body site", "MetaPhlAn taxon names"),
    keys={
        "condition": lambda r: (r["Condition"] or "").strip(),
        "condition_lower": lambda r: (r["Condition"] or "").lower(),
        "site_lower": lambda r: (r["Body site"] or "").lower(),
        "taxa_lower": lambda r: (r["MetaPhlAn taxon names"] or "").lower(),
    },
    max_age=3600,
    timeout=30,
    headers={"User-Agent": USER_AGENT},
    indexed=("condition", "condition_lower", "site_lower"),
)


@register_tool("BugSigDBTool")
class BugSigDBTool(BaseTool):
    """Query the BugSigDB microbial signature database.

    Handles two operations: ``search_signatures`` and ``list_conditions``.
    The operation is taken from the ``operation`` argument.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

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

        conditions, values = ["1"], []
        for column, wanted in (
            ("condition_lower", condition),
            ("site_lower", body_site),
            ("taxa_lower", taxon),
        ):
            wanted = wanted.lower().strip() if wanted else None
            if wanted:
                conditions.append(f"instr({column}, ?)")
                values.append(wanted)
        where = " AND ".join(conditions)
        with _TABLE.open() as table:
            total, matches = table.find(where, values, limit)
        for row in matches:
            row["taxa"] = self._parse_taxa(row)

        return {
            "status": "success",
            "data": matches,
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
        search = arguments.get("search")
        q = search.lower().strip() if search else None

        counts: Dict[str, int] = {}
        with _TABLE.open() as table:
            for cond, rows in table.select(
                "condition, count(*)", then="GROUP BY condition"
            ):
                if not cond or cond == "NA":
                    continue
                if q and q not in cond.lower():
                    continue
                counts[cond] = rows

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
