# dbptm_tool.py
"""
dbPTM post-translational modification (PTM) site tool for ToolUniverse.

dbPTM (https://biomics.lab.nycu.edu.tw/dbPTM/) is the largest integrated
database of experimentally verified protein PTM sites. It aggregates sites
from more than 30 primary resources and from literature text mining, covering
72 modification types (phosphorylation, acetylation, ubiquitination,
methylation, succinylation, S-nitrosylation, SUMOylation, glycosylation, and
many rarer types) across all organisms. Each site carries the supporting
PubMed reference(s) and the flanking sequence window centered on the modified
residue -- evidence that the catalogue's per-protein UniProt feature view does
not expose.

dbPTM has no JSON REST API. Its canonical machine-readable distribution is a
set of per-modification-type gzipped tar archives at
    https://biomics.lab.nycu.edu.tw/dbPTM/download/experiment/<Type>.gz
Each archive holds one tab-separated file with columns:
    protein_id  uniprot_accession  position  ptm_type  pmids  flanking_window

This tool downloads the requested per-type file once per process, caches it in
memory, and filters it locally by UniProt accession or protein entry name.
Because the file is fetched per PTM type, each query names exactly one
modification type; the Phosphorylation file is ~33 MB and is slower to load on
first use than the others.

Distinct value vs. related tools: use UniProt_get_ptm_processing_by_accession
for a protein's curated UniProtKB PTM features; use OmniPath_get_enzyme_substrate
for kinase/phosphatase -> substrate relationships; use this tool for
experimentally verified sites with their explicit literature references and
flanking sequence windows, by modification type.

No authentication required.
"""

import io
import tarfile
from typing import Dict, Any, List, Optional
from urllib.parse import quote
import re
import requests
from .base_tool import BaseTool
from .tool_registry import register_tool

DBPTM_BASE = "https://biomics.lab.nycu.edu.tw/dbPTM/"
DBPTM_DOWNLOAD_PAGE = DBPTM_BASE + "download.php"
DBPTM_EXPERIMENT_URL = DBPTM_BASE + "download/experiment/{type}.gz"

# A real browser User-Agent; the server may reject the default python-requests
# UA.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    )
}


@register_tool("DbPTMTool")
class DbPTMTool(BaseTool):
    """
    Tool for querying experimentally verified PTM sites from dbPTM.

    Two operations (selected via the 'operation' field in the tool config):
      - list_ptm_types:         catalogue of the 72 queryable modification types
      - get_protein_ptm_sites:  verified sites for one protein and one PTM type,
                                with supporting PMIDs and flanking windows

    No authentication required.
    """

    # Class-level caches shared across all instances in a process.
    _TYPES_CACHE: Optional[List[str]] = None
    _TYPE_ROWS_CACHE: Dict[str, List[Dict[str, Any]]] = {}

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_protein_ptm_sites"
        )

    # ---------- shared data loading ----------

    def _load_types(self) -> List[str]:
        """Parse the dbPTM download page for the available experiment types."""
        if DbPTMTool._TYPES_CACHE is not None:
            return DbPTMTool._TYPES_CACHE
        response = requests.get(
            DBPTM_DOWNLOAD_PAGE, headers=_HEADERS, timeout=self.timeout
        )
        response.raise_for_status()
        types = sorted(
            set(re.findall(r"download/experiment/([^\"']+?)\.gz", response.text))
        )
        DbPTMTool._TYPES_CACHE = types
        return types

    def _load_type_rows(self, ptm_type: str) -> List[Dict[str, Any]]:
        """Download and parse one per-type experiment file (cached in memory)."""
        key = ptm_type.lower()
        cached = DbPTMTool._TYPE_ROWS_CACHE.get(key)
        if cached is not None:
            return cached

        url = DBPTM_EXPERIMENT_URL.format(type=quote(ptm_type))
        response = requests.get(url, headers=_HEADERS, timeout=self.timeout)
        response.raise_for_status()

        rows: List[Dict[str, Any]] = []
        with tarfile.open(fileobj=io.BytesIO(response.content), mode="r:gz") as tf:
            for member in tf.getmembers():
                if not member.isfile():
                    continue
                handle = tf.extractfile(member)
                if handle is None:
                    continue
                text = handle.read().decode("utf-8", errors="replace")
                for line in text.splitlines():
                    parts = line.split("\t")
                    if len(parts) < 4:
                        continue
                    window = parts[5].strip() if len(parts) > 5 else ""
                    residue = None
                    if window and len(window) % 2 == 1:
                        mid = window[len(window) // 2]
                        if mid.isalpha():
                            residue = mid
                    pmid_field = parts[4].strip() if len(parts) > 4 else ""
                    pmids = [p for p in pmid_field.split(";") if p.strip()]
                    rows.append(
                        {
                            "protein_id": parts[0].strip(),
                            "uniprot_accession": parts[1].strip(),
                            "position": parts[2].strip(),
                            "ptm_type": parts[3].strip(),
                            "residue": residue,
                            "pmids": pmids,
                            "flanking_window": window or None,
                        }
                    )
        DbPTMTool._TYPE_ROWS_CACHE[key] = rows
        return rows

    def _resolve_type(self, ptm_type: str) -> Optional[str]:
        """Case-insensitively map a requested type name to its canonical form."""
        for t in self._load_types():
            if t.lower() == ptm_type.strip().lower():
                return t
        return None

    # ---------- dispatch ----------

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if arguments is None:
            arguments = {}
        try:
            if self.operation == "list_ptm_types":
                return self._list_ptm_types()
            if self.operation == "get_protein_ptm_sites":
                return self._get_protein_ptm_sites(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"dbPTM request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": (
                    "Failed to connect to biomics.lab.nycu.edu.tw. Check network."
                ),
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"dbPTM returned HTTP {code}"}
        except Exception as e:  # never raise to caller
            return {"status": "error", "error": f"Error querying dbPTM: {str(e)}"}

    # ---------- operations ----------

    def _list_ptm_types(self) -> Dict[str, Any]:
        types = self._load_types()
        return {
            "status": "success",
            "data": types,
            "metadata": {
                "source": "dbPTM (biomics.lab.nycu.edu.tw/dbPTM)",
                "num_ptm_types": len(types),
                "note": (
                    "Pass any of these strings as 'ptm_type' to "
                    "get_protein_ptm_sites (case-insensitive)."
                ),
            },
        }

    def _get_protein_ptm_sites(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        ptm_type = (arguments.get("ptm_type") or "").strip()
        if not ptm_type:
            return {
                "status": "error",
                "error": (
                    "ptm_type is required (e.g., 'Phosphorylation', "
                    "'S-nitrosylation'). Use list_ptm_types for valid values."
                ),
            }
        accession = (arguments.get("uniprot_accession") or "").strip()
        protein_id = (arguments.get("protein_id") or "").strip()
        if not accession and not protein_id:
            return {
                "status": "error",
                "error": (
                    "Provide uniprot_accession (e.g., 'O00429') or protein_id "
                    "(dbPTM/UniProt entry name, e.g., 'DNM1L_HUMAN')."
                ),
            }

        canonical = self._resolve_type(ptm_type)
        if canonical is None:
            return {
                "status": "error",
                "error": (
                    f"Unknown ptm_type '{ptm_type}'. Use list_ptm_types for the "
                    "72 valid modification types."
                ),
            }

        rows = self._load_type_rows(canonical)
        acc_u = accession.upper()
        pid_u = protein_id.upper()
        matches = [
            r
            for r in rows
            if (acc_u and r["uniprot_accession"].upper() == acc_u)
            or (pid_u and r["protein_id"].upper() == pid_u)
        ]

        page = self._paginate(arguments, matches)
        if page.get("status") == "error":
            return page
        data = page["matches"]

        return {
            "status": "success",
            "data": data,
            "metadata": {
                "source": "dbPTM (biomics.lab.nycu.edu.tw/dbPTM)",
                "ptm_type": canonical,
                "uniprot_accession": accession or None,
                "protein_id": protein_id or None,
                "total_matching": page["total"],
                "returned": len(data),
                "offset": page["offset"],
                "limit": page["limit"],
                "has_more": page["has_more"],
                "next_offset": page["next_offset"],
                "note": (
                    "Experimentally verified sites filtered from a cached copy "
                    f"of the dbPTM '{canonical}' experiment file. Each row lists "
                    "the modified position, flanking window, and supporting PMIDs."
                ),
            },
        }

    @staticmethod
    def _paginate(
        arguments: Dict[str, Any], matches: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Return one explicit, resumable page from a locally filtered set."""
        limit = arguments.get("limit", 100)
        if limit is None:
            limit = 100
        offset = arguments.get("offset", 0)
        if offset is None:
            offset = 0
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }
        total = len(matches)
        page_matches = matches[offset : offset + limit]
        has_more = offset + len(page_matches) < total
        return {
            "matches": page_matches,
            "total": total,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(page_matches) if has_more else None,
        }
