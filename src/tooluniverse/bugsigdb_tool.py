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
and filters locally (case-insensitive substring matching). The file is kept on
disk for an hour and read row by row; parsed in memory it took about 450 MB.
Each returned row keeps all BugSigDB columns and adds a parsed ``taxa`` list; the
association direction is in the ``Abundance in Group 1`` column ('increased' or
'decreased').
"""

import csv
import itertools
from typing import Any, Dict, Iterator, List, Optional

import requests

from .base_tool import BaseTool
from .cached_download import cached_download
from .tool_registry import register_tool

BUGSIGDB_DUMP_URL = (
    "https://raw.githubusercontent.com/waldronlab/BugSigDBExports/devel/full_dump.csv"
)
USER_AGENT = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"


@register_tool("BugSigDBTool")
class BugSigDBTool(BaseTool):
    """Query the BugSigDB microbial signature database.

    Handles two operations: ``search_signatures`` and ``list_conditions``.
    The operation is taken from the ``operation`` argument.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)

    def _load_rows(self) -> Iterator[Dict[str, Any]]:
        """The signatures one by one, from a copy at most an hour old."""
        path = cached_download(
            BUGSIGDB_DUMP_URL,
            "bugsigdb_full_dump.csv",
            max_age=3600,
            timeout=30,
            headers={"User-Agent": USER_AGENT},
        )
        with open(path, encoding="utf-8", newline="") as file:
            # The export starts with a comment banner line ('# BugSigDB ...');
            # the real header is the first line that is not a comment.
            header = next(
                (
                    line
                    for line in file
                    if not line.lstrip().startswith("#") and line.count(",") > 5
                ),
                "",
            )
            yield from csv.DictReader(itertools.chain([header], file))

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

        total = 0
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
            total += 1
            if len(matches) < limit:
                row["taxa"] = self._parse_taxa(row)
                matches.append(row)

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
