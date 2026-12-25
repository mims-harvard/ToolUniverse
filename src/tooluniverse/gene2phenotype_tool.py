"""Gene2Phenotype (G2P) panel contents.

The G2P API builds a panel download while it sends it: the DD panel (2,878
records) took 739 s. EMBL-EBI also publishes every panel as a file once a
month, with the same columns; the DD file takes under 2 s.
"""

import csv
import gzip
import io
import re
import time
from typing import Any, Dict, List, Tuple

import requests

from .base_tool import BaseTool
from .http_utils import request_with_retry
from .tool_registry import register_tool

API_URL = "https://www.ebi.ac.uk/gene2phenotype/api/panel/{panel}/download/"
RELEASES_URL = "https://ftp.ebi.ac.uk/pub/databases/gene2phenotype/G2P_data_downloads/"


@register_tool("G2PPanelTool")
class G2PPanelTool(BaseTool):
    """All curated records of one G2P panel, filtered and paged."""

    timeout = 60
    _listing: Tuple[float, Any] = (0.0, None)

    def _get(self, url: str) -> requests.Response:
        response = request_with_retry(
            requests,
            "GET",
            url,
            headers={"User-Agent": "ToolUniverse"},
            timeout=self.timeout,
            max_attempts=4,
            backoff_seconds=1.0,
        )
        response.raise_for_status()
        return response

    def _newest_files(self) -> Tuple[str, Dict[str, str]]:
        """(folder, {lower-case panel name: file name}) of the newest release."""
        read_at, listing = self._listing
        if listing and time.monotonic() - read_at < 3600:
            return listing
        folders = re.findall(r'href="(\d{4}_\d\d_\d\d)/"', self._get(RELEASES_URL).text)
        # The newest folder may still be empty while it is being filled.
        for folder in sorted(folders, reverse=True)[:2]:
            files = re.findall(
                r'href="(([A-Za-z ]+)G2P_[\d-]+\.csv\.gz)"',
                self._get(f"{RELEASES_URL}{folder}/").text,
            )
            if files:
                listing = folder, {name.lower(): file for file, name in files}
                self._listing = (time.monotonic(), listing)
                return listing
        raise ValueError("The G2P release folder lists no panel files.")

    def _release(self, panel: str) -> Tuple[str, str, str]:
        """(csv text, url, release date) of the newest monthly file."""
        folder, by_panel = self._newest_files()
        if panel.lower() not in by_panel:
            names = sorted(f.split("G2P_")[0] for f in by_panel.values())
            raise ValueError(f"No G2P panel '{panel}'. Panels: {', '.join(names)}.")
        url = f"{RELEASES_URL}{folder}/{by_panel[panel.lower()]}"
        text = gzip.decompress(self._get(url).content).decode("utf-8")
        return text, url, folder.replace("_", "-")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        panel = str(arguments.get("panel") or "").strip()
        if not panel:
            return {"status": "error", "error": "'panel' is required"}
        source = arguments.get("source") or "release"
        try:
            limit = max(1, int(arguments.get("limit") or 100))
            offset = max(0, int(arguments.get("offset") or 0))
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit and offset must be integers"}

        try:
            if source == "live":
                url = API_URL.format(panel=requests.utils.quote(panel, safe=""))
                text, released = self._get(url).text, None
            else:
                text, url, released = self._release(panel)
        except ValueError as e:
            return {"status": "error", "error": str(e)}
        except requests.RequestException as e:
            return {
                "status": "error",
                "error": (
                    f"G2P download failed: {e}. source='live' reads the G2P "
                    "database instead (slow for large panels)."
                ),
            }
        if text.lstrip()[:1] == "<":
            return {"status": "error", "error": "G2P returned a web page, not CSV."}

        reader = csv.DictReader(io.StringIO(text))
        every: List[Dict[str, str]] = [dict(row) for row in reader]
        records = every
        for argument, column in (
            ("confidence", "confidence"),
            ("gene_symbol", "gene symbol"),
        ):
            wanted = str(arguments.get(argument) or "").strip().lower()
            if wanted:
                records = [r for r in records if r[column].lower() == wanted]
        page = records[offset : offset + limit]
        end = offset + len(page)
        more = bool(page) and end < len(records)
        return {
            "status": "success",
            "data": page,
            "url": url,
            "count": len(page),
            "columns": list(reader.fieldnames or []),
            "metadata": {
                "panel_records": len(every),
                "total_results": len(records),
                "genes": sorted({r["gene symbol"] for r in records}),
                "offset": offset,
                "limit": limit,
                "has_more": more,
                "next_offset": end if more else None,
                "release_date": released,
                "note": (
                    f"From the monthly G2P release of {released}."
                    if released
                    else "From the live G2P database."
                ),
            },
        }
