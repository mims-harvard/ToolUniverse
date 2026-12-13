"""
Foldseek API tool for ToolUniverse.

Foldseek is a fast and sensitive protein structure search tool that finds
structural similarities even in the absence of sequence similarity.

API: https://search.foldseek.com/api
No authentication required.

Documentation: https://github.com/steineggerlab/foldseek
"""

import time
import requests
from typing import Any

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool

FOLDSEEK_BASE = "https://search.foldseek.com/api"


def _as_float(value: Any):
    """Coerce a Foldseek field (returned as a string) to float, or None."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any):
    """Coerce a Foldseek field (returned as a string) to int, or None."""
    number = _as_float(value)
    return int(number) if number is not None else None


@register_tool("FoldseekTool")
class FoldseekTool(BaseRESTTool):
    """
    Tool for searching protein structures using Foldseek.

    Supports:

    - Submitting PDB structures for similarity search against AlphaFold DB,
      PDB, and other databases
    - Polling for job completion (async)
    - Retrieving alignment results

    No authentication required.
    """

    def __init__(self, tool_config: dict):
        super().__init__(tool_config)
        self.timeout = 30
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments: dict) -> dict:
        """Execute the Foldseek API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Foldseek request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Foldseek server.",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Foldseek error: {str(e)}",
            }

    def _query(self, arguments: dict) -> dict:
        """Route to the appropriate operation."""
        op = self.operation
        if op == "search":
            return self._submit_search(arguments)
        elif op == "get_result":
            return self._get_result(arguments)
        return {"status": "error", "error": f"Unknown operation: {op}"}

    def _submit_search(self, arguments: dict) -> dict:
        """Submit a PDB structure for similarity search and wait for results."""
        pdb_id = arguments.get("pdb_id", "").strip().upper()
        # Accept 'query' as alias for 'sequence'
        sequence = (arguments.get("sequence") or arguments.get("query") or "").strip()
        database = arguments.get("database", "afdb50")
        # Fix-R2A-008: must match the JSON schema's documented default
        # ("3diaa", Foldseek's fast structural-alphabet mode). The prior
        # "tmalign" fallback silently returned noise-level hits (e-value ~0.3,
        # ~2-5% identity) for every query, including trivial control cases.
        mode = arguments.get("mode", "3diaa")
        max_results = arguments.get("max_results", 10)
        offset = arguments.get("offset", 0)
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or not 1 <= max_results <= 50
        ):
            return {
                "status": "error",
                "error": "max_results must be an integer from 1 to 50",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }

        if not pdb_id and not sequence:
            return {
                "status": "error",
                "error": "Either pdb_id or sequence (amino acid sequence) is required.",
            }

        data: dict[str, Any] = {"mode": mode, "database[]": database}

        if pdb_id:
            # Fetch PDB structure from RCSB and submit as a file
            pdb_url = f"https://files.rcsb.org/download/{pdb_id}.pdb"
            resp = requests.get(pdb_url, timeout=15)
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"Could not fetch PDB file for {pdb_id} from RCSB.",
                }
            resp = requests.post(
                f"{FOLDSEEK_BASE}/ticket",
                files={"q": (f"{pdb_id}.pdb", resp.text)},
                data=data,
                timeout=self.timeout,
            )
        else:
            # Sequence must be in FASTA format for Foldseek
            if not sequence.startswith(">"):
                fasta_seq = f">query\n{sequence}"
            else:
                fasta_seq = sequence
            resp = requests.post(
                f"{FOLDSEEK_BASE}/ticket",
                data={**data, "q": fasta_seq},
                timeout=self.timeout,
            )
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Foldseek submission failed: HTTP {resp.status_code}",
            }

        ticket = resp.json()
        ticket_id = ticket.get("id")
        if not ticket_id:
            return {
                "status": "error",
                "error": "Foldseek did not return a ticket ID.",
            }

        # Poll for completion
        max_wait = 120
        poll_interval = 3
        elapsed = 0
        while elapsed < max_wait:
            status_resp = requests.get(
                f"{FOLDSEEK_BASE}/ticket/{ticket_id}", timeout=15
            )
            if status_resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"Failed to check job status: HTTP {status_resp.status_code}",
                }
            status_data = status_resp.json()
            job_status = status_data.get("status", "")

            if job_status == "COMPLETE":
                break
            elif job_status == "ERROR":
                if not pdb_id and sequence:
                    return {
                        "status": "error",
                        "error": (
                            "Foldseek sequence search failed. "
                            "Foldseek requires a PDB structure for structure-based search. "
                            "Provide a pdb_id instead of a raw sequence."
                        ),
                    }
                return {
                    "status": "error",
                    "error": "Foldseek search failed on the server.",
                }
            time.sleep(poll_interval)
            elapsed += poll_interval

        if elapsed >= max_wait:
            return {
                "status": "error",
                "error": f"Foldseek search timed out after {max_wait}s. Ticket: {ticket_id}",
            }

        # Get results (database index 0)
        result_resp = requests.get(f"{FOLDSEEK_BASE}/result/{ticket_id}/0", timeout=30)
        if result_resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Failed to retrieve results: HTTP {result_resp.status_code}",
            }

        result_data = result_resp.json()
        return self._parse_results(
            result_data,
            pdb_id or "query",
            database,
            max_results,
            offset,
            ticket_id,
        )

    def _get_result(self, arguments: dict) -> dict:
        """Get results for a previously submitted Foldseek job."""
        ticket_id = arguments.get("ticket_id", "").strip()
        max_results = arguments.get("max_results", 10)
        offset = arguments.get("offset", 0)

        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or not 1 <= max_results <= 50
        ):
            return {
                "status": "error",
                "error": "max_results must be an integer from 1 to 50",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }

        if not ticket_id:
            return {
                "status": "error",
                "error": "ticket_id is required.",
            }

        # Check status
        status_resp = requests.get(f"{FOLDSEEK_BASE}/ticket/{ticket_id}", timeout=15)
        if status_resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Failed to check job status: HTTP {status_resp.status_code}",
            }
        status_data = status_resp.json()
        job_status = status_data.get("status", "")

        if job_status != "COMPLETE":
            return {
                "status": "success",
                "data": {
                    "ticket_id": ticket_id,
                    "job_status": job_status,
                    "alignments": [],
                    "total_hits": 0,
                },
                "metadata": {
                    "source": "Foldseek",
                    "description": f"Job status: {job_status}. Try again later.",
                },
            }

        result_resp = requests.get(f"{FOLDSEEK_BASE}/result/{ticket_id}/0", timeout=30)
        if result_resp.status_code != 200:
            return {
                "status": "error",
                "error": f"Failed to retrieve results: HTTP {result_resp.status_code}",
            }

        result_data = result_resp.json()
        return self._parse_results(
            result_data, "query", "unknown", max_results, offset, ticket_id
        )

    def _parse_results(
        self,
        result_data: dict,
        query_id: str,
        database: str,
        max_results: int,
        offset: int = 0,
        ticket_id: str | None = None,
    ) -> dict:
        """Parse Foldseek result JSON into structured output."""
        all_results = result_data.get("results", [])
        alignments = []

        for db_result in all_results:
            db_name = db_result.get("db", database)
            for alignment_set in db_result.get("alignments", []):
                for aln in (
                    alignment_set
                    if isinstance(alignment_set, list)
                    else [alignment_set]
                ):
                    if not isinstance(aln, dict):
                        continue
                    # The Foldseek target is "<accession> <description>"; the
                    # endpoint carries no separate `tDescription` key, so derive
                    # the description from the part after the accession rather
                    # than always reporting it empty.
                    target_full = aln.get("target", "")
                    description = aln.get("tDescription") or ""
                    if (
                        not description
                        and isinstance(target_full, str)
                        and len(target_full.split(None, 1)) == 2
                    ):
                        description = target_full.split(None, 1)[1]
                    alignments.append(
                        {
                            "target": target_full,
                            "database": db_name,
                            "seq_identity": aln.get("seqId"),
                            "e_value": aln.get("eval"),
                            "score": aln.get("score"),
                            "probability": _as_float(aln.get("prob")),
                            "query_start": aln.get("qStartPos"),
                            "query_end": aln.get("qEndPos"),
                            "target_start": aln.get("dbStartPos"),
                            "target_end": aln.get("dbEndPos"),
                            "alignment_length": aln.get("alnLength"),
                            "query_length": _as_int(aln.get("qLen")),
                            "target_length": _as_int(aln.get("dbLen")),
                            "mismatches": _as_int(aln.get("missmatches")),
                            "gaps_opened": _as_int(aln.get("gapsopened")),
                            "query_alignment": aln.get("qAln"),
                            "target_alignment": aln.get("dbAln"),
                            "target_sequence": aln.get("tSeq"),
                            "taxonomy_id": aln.get("taxId"),
                            "taxonomy_name": aln.get("taxName"),
                            "target_description": description,
                        }
                    )

        # Sort by e-value (lower is better). The endpoint returns `eval` as a
        # string ("2.168e-05"), so coerce before comparing or the ranking the
        # description promises would be lexical, not numeric.
        alignments.sort(
            key=lambda x: (
                float("inf")
                if _as_float(x.get("e_value")) is None
                else _as_float(x.get("e_value"))
            )
        )
        total_hits = len(alignments)
        alignments = alignments[offset : offset + max_results]
        next_offset = offset + len(alignments)
        has_more = next_offset < total_hits

        return {
            "status": "success",
            "data": {
                "query": query_id,
                "ticket_id": ticket_id,
                "alignments": alignments,
                "total_hits": total_hits,
                "returned": len(alignments),
                "offset": offset,
                "max_results": max_results,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "result_set_complete": offset == 0 and len(alignments) == total_hits,
            },
            "metadata": {
                "database": database,
                "source": "Foldseek",
                "description": (
                    "Structural similarity search results. Lower e_value = more "
                    "significant hit; probability = Foldseek match probability. "
                    "seq_identity = percent identical residues over the aligned "
                    "region. query_alignment/target_alignment are the aligned "
                    "residue strings; taxonomy_name is the organism of the hit. "
                    "Full target CA coordinates (not included here) are available "
                    "from the target's AlphaFold DB / PDB entry."
                ),
            },
        }
