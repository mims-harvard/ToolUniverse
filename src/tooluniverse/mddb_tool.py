# mddb_tool.py
"""
MDDB (Molecular Dynamics Database) tool for ToolUniverse.

MDDB indexes over 15,000 molecular dynamics simulation trajectories
(MoDEL, BioExcel, DESRES-ANTON releases, and community depositions): force
field, ensemble, temperature, simulated time, frame count, and trajectory
file size, searchable by protein name or PDB identifier. ToolUniverse can
run its own MD-adjacent predictions but had no way to find or characterize
an existing published trajectory.

A project search runs in two passes, because MDDB's `search` argument and
its protein names live in different places. `search` covers NAME,
DESCRIPTION, AUTHORS, GROUPS and REFERENCES, so it finds a UniProt
accession but not a protein name: measured on 2026-12-28,
`search=carbonic anhydrase` matched 0 projects while
`filter=metadata.DOMAINS=ct='carbonic anhydrase'` matched 364, MD-A00001
("MoDEL 12CA") among them. So a zero-match `search` is retried once against
metadata.DOMAINS, and the metadata says which pass answered.

API: https://mdposit.mddbr.eu/api/rest/v1
No authentication required.
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

MDDB_BASE_URL = "https://mdposit.mddbr.eu/api/rest/v1"


@register_tool("MDDBTool")
class MDDBTool(BaseTool):
    """
    Tool for searching the MDDB molecular dynamics trajectory database.

    Supports searching projects by protein name or PDB id, and fetching
    one project's simulation metadata (force field, ensemble, temperature,
    length, frame count).

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 45)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_projects"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the MDDB lookup."""
        try:
            if self.operation == "search_projects":
                return self._search_projects(arguments)
            if self.operation == "get_project":
                return self._get_project(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"MDDB request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to MDDB. Check network.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"MDDB returned HTTP {code}"}
        except ValueError:
            return {"status": "error", "error": "MDDB returned a non-JSON response"}
        except Exception as e:
            return {"status": "error", "error": f"Error querying MDDB: {str(e)}"}

    def _projects_request(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """One /projects request, returning the decoded payload."""
        response = requests.get(
            f"{MDDB_BASE_URL}/projects",
            params=params,
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    def _search_projects(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search MD trajectory projects by protein name or PDB id."""
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query is required, e.g. a protein name or PDB id "
                "such as '6M71'.",
            }
        if "'" in query:
            # The domain filter below is a quoted expression in MDDB's own
            # grammar; a query holding an apostrophe cannot be placed in it
            # safely, and MDDB answers HTTP 400 for a broken one.
            return {
                "status": "error",
                "error": "query cannot contain an apostrophe (') -- MDDB's "
                "metadata filter grammar quotes the value. Drop the "
                "apostrophe, e.g. 'Parkinsons' for \"Parkinson's\".",
            }

        limit = arguments.get("limit")
        if not isinstance(limit, int) or limit <= 0:
            limit = 25
        limit = min(limit, 100)

        matched_by = "search"
        payload = self._projects_request({"search": query, "limit": limit})
        projects = payload.get("projects") or []

        if not projects:
            # `search` does not reach metadata.DOMAINS, which is where MDDB
            # keeps protein names. Measured 2026-12-28: search='carbonic
            # anhydrase' 0 projects, the domain filter 364.
            matched_by = "metadata.DOMAINS"
            payload = self._projects_request(
                {"filter": f"metadata.DOMAINS=ct='{query}'", "limit": limit}
            )
            projects = payload.get("projects") or []

        if not projects:
            return {
                "status": "error",
                "error": f"No MDDB projects matching '{query}' by name, "
                "description, authors, groups or UniProt reference, nor by "
                "protein domain (metadata.DOMAINS).",
            }

        rows = []
        for project in projects:
            metadata = project.get("metadata") or {}
            rows.append(
                {
                    "accession": project.get("accession"),
                    "name": metadata.get("NAME"),
                    "pdb_ids": metadata.get("PDBIDS") or [],
                    "description": metadata.get("DESCRIPTION"),
                    "domains": metadata.get("DOMAINS") or [],
                    "force_field": metadata.get("FF"),
                    "program": metadata.get("PROGRAM"),
                }
            )

        total = payload.get("filteredCount")
        has_more = isinstance(total, int) and total > len(rows)
        return {
            "status": "success",
            "data": rows,
            "metadata": {
                "query": query,
                "matched_by": matched_by,
                "total_matching": total,
                "returned": len(rows),
                "limit": limit,
                "has_more": has_more,
                "note": "accession is what get_project expects for full "
                "simulation parameters."
                + (
                    " matched_by='metadata.DOMAINS' means MDDB's `search` "
                    "argument (NAME, DESCRIPTION, AUTHORS, GROUPS, "
                    "REFERENCES) found nothing and the protein-domain "
                    "metadata was searched instead; `domains` says what "
                    "matched."
                    if matched_by == "metadata.DOMAINS"
                    else ""
                )
                + (
                    f" Showing {len(rows)} of {total}; raise limit (max 100) for more."
                    if has_more
                    else ""
                ),
                "source": "MDDB (Molecular Dynamics Database)",
            },
        }

    def _get_project(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Fetch one MD project's simulation parameters and trajectory stats."""
        accession = (arguments.get("accession") or "").strip()
        if not accession:
            return {
                "status": "error",
                "error": "accession is required, e.g. 'MD-A001UA'. Use "
                "search_projects to find one.",
            }

        response = requests.get(
            f"{MDDB_BASE_URL}/projects/{accession}", timeout=self.timeout
        )
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No MDDB project with accession '{accession}'.",
            }
        response.raise_for_status()
        payload = response.json()
        metadata = payload.get("metadata") or {}

        return {
            "status": "success",
            "data": {
                "accession": payload.get("accession"),
                "name": metadata.get("NAME"),
                "pdb_ids": metadata.get("PDBIDS") or [],
                "description": metadata.get("DESCRIPTION"),
                "force_field": metadata.get("FF"),
                "temperature_k": metadata.get("TEMP"),
                "ensemble": metadata.get("ENSEMBLE"),
                "program": metadata.get("PROGRAM"),
                "chains": payload.get("chains") or [],
                "md_replica_count": payload.get("mdcount"),
                # MDDB's `totalTime` is in nanoseconds, not picoseconds: for
                # MD-A001RE (NAME "...100 ns MD...") it is 100.1, matching the
                # metadata LENGTH of 100 ns and FRAMESTEP(ns) * totalFrames. The
                # field was named `_ps`, reporting a 100 ns run as 100 ps --
                # off by 1000x under the total simulated time the tool promises.
                "total_simulated_time_ns": payload.get("totalTime"),
                "total_frames": payload.get("totalFrames"),
                "total_size_bytes": payload.get("totalSize"),
            },
            "metadata": {
                "accession": accession,
                "note": "total_simulated_time_ns is in nanoseconds, summed "
                "across all MD replicas listed under md_replica_count.",
                "source": "MDDB (Molecular Dynamics Database)",
            },
        }
