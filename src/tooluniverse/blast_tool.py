"""NCBI BLAST search over the public URL API.

BLAST is a job service: a query is submitted, NCBI answers with a request id
(RID), and the result is collected by polling. The wait is therefore the part
a wrapper has to get right. Biopython's ``NCBIWWW.qblast`` polls in a
``while True`` loop with no deadline -- it only emits a warning after ten
minutes -- and it keeps polling even after NCBI reports ``Status=FAILED`` or
``Status=UNKNOWN``, so a caller could be held for ever on a job that will
never finish. This wrapper speaks the same documented URL API directly so the
wait has a deadline, so a terminal status is reported instead of polled, and
so the caller is told the RID when the wrapper stops waiting and can collect
the result later.

API: https://blast.ncbi.nlm.nih.gov/Blast.cgi
Documented at
https://blast.ncbi.nlm.nih.gov/Blast.cgi?CMD=Web&PAGE_TYPE=BlastDocs&DOC_TYPE=DeveloperInfo

Biopython is still used, for parsing the BLAST XML only.
"""

import re
import time
from io import StringIO
from typing import Any, Dict, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

# Optional dependency - Biopython (XML parsing only)
try:
    from Bio.Blast import NCBIXML

    BIOPYTHON_AVAILABLE = True
except ImportError:  # pragma: no cover - exercised only without Biopython
    BIOPYTHON_AVAILABLE = False

NCBI_BLAST_URL = "https://blast.ncbi.nlm.nih.gov/Blast.cgi"

# NCBI's developer guidance: do not contact the server more than once every
# ten seconds, and do not poll one RID more often than once a minute. The
# first check is early because short queries often finish quickly; every
# later check is a minute apart, which is what Biopython does too.
_FIRST_POLL_DELAY = 20.0
_POLL_DELAY = 60.0

DEFAULT_MAX_WAIT_SECONDS = 300
MIN_MAX_WAIT_SECONDS = 1
MAX_MAX_WAIT_SECONDS = 1800

_HTTP_TIMEOUT = 60

_STATUS_RE = re.compile(r"Status\s*=\s*([A-Za-z_]+)")
_RID_RE = re.compile(r"RID\s*=\s*(\S+)")
_RTOE_RE = re.compile(r"RTOE\s*=\s*(\d+)")

# Indirection so a test can drive the polling loop on a fake clock. Patching
# ``time.sleep``/``time.monotonic`` themselves would reach every other module
# in the process.
_sleep = time.sleep
_now = time.monotonic


class _BlastServiceError(RuntimeError):
    """NCBI answered, but with something other than a usable result."""


@register_tool("NCBIBlastTool")
class NCBIBlastTool(BaseTool):
    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        # Per-HTTP-request timeout. The overall wait for the job is bounded
        # separately by max_wait_seconds, because one poll returning promptly
        # says nothing about when the job finishes.
        self.timeout = tool_config.get("timeout", _HTTP_TIMEOUT)
        self.max_wait_time = tool_config.get(
            "max_wait_seconds", DEFAULT_MAX_WAIT_SECONDS
        )

    # ------------------------------------------------------------------
    # URL API
    # ------------------------------------------------------------------
    @staticmethod
    def _qblast_info(text: str) -> Dict[str, Optional[str]]:
        """Pull RID/RTOE/Status out of NCBI's QBlastInfo comment block."""
        rid = _RID_RE.search(text)
        rtoe = _RTOE_RE.search(text)
        status = _STATUS_RE.search(text)
        return {
            "rid": rid.group(1) if rid else None,
            "rtoe": rtoe.group(1) if rtoe else None,
            "status": status.group(1).upper() if status else None,
        }

    def _submit(self, params: Dict[str, Any]) -> Tuple[str, Optional[int]]:
        """Submit the search and return (request id, estimated seconds)."""
        response = requests.post(
            NCBI_BLAST_URL,
            data=params,
            headers={"User-Agent": "ToolUniverse"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        info = self._qblast_info(response.text)
        if not info["rid"]:
            raise _BlastServiceError(
                "NCBI BLAST did not return a request id for the submitted query"
            )
        try:
            rtoe = int(info["rtoe"]) if info["rtoe"] is not None else None
        except (TypeError, ValueError):
            rtoe = None
        return info["rid"], rtoe

    def _check_status(self, rid: str) -> str:
        """Ask NCBI what has become of one request id."""
        response = requests.get(
            NCBI_BLAST_URL,
            params={"CMD": "Get", "RID": rid, "FORMAT_OBJECT": "SearchInfo"},
            headers={"User-Agent": "ToolUniverse"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return self._qblast_info(response.text)["status"] or "UNKNOWN"

    def _fetch_xml(self, rid: str, hitlist_size: int) -> str:
        """Collect the finished result as BLAST XML."""
        response = requests.get(
            NCBI_BLAST_URL,
            params={
                "CMD": "Get",
                "RID": rid,
                "FORMAT_TYPE": "XML",
                # The declared hit limit has to reach the formatting step as
                # well, or the alignment section is capped at NCBI's own
                # default of 500 with nothing said.
                "ALIGNMENTS": hitlist_size,
                "DESCRIPTIONS": hitlist_size,
            },
            headers={"User-Agent": "ToolUniverse"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.text

    def _wait_for_result(
        self, rid: str, max_wait: float, first_delay: float
    ) -> Tuple[bool, float]:
        """Poll until the job is ready or the deadline passes.

        Returns (ready, seconds waited). A terminal non-ready status raises,
        so a failed job is reported rather than polled for ever.
        """
        started = _now()
        delay = first_delay
        while True:
            remaining = max_wait - (_now() - started)
            if remaining <= 0:
                return False, _now() - started
            _sleep(min(delay, remaining))
            delay = _POLL_DELAY
            status = self._check_status(rid)
            if status == "READY":
                return True, _now() - started
            if status == "WAITING":
                continue
            if status == "UNKNOWN":
                raise _BlastServiceError(
                    f"NCBI BLAST no longer knows request id {rid}; results expire "
                    "after about 24 hours and a rejected query is dropped at once"
                )
            raise _BlastServiceError(
                f"NCBI BLAST reported Status={status} for request id {rid}"
            )

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------
    @staticmethod
    def _hsp_to_dict(hsp: Any) -> Dict[str, Any]:
        """One high-scoring pair, including which strand it is on.

        BLAST XML puts the orientation of a hit in ``Hsp_hit-frame`` alone --
        Biopython exposes it as ``hsp.frame`` -- so a row carrying only
        hit_start/hit_end said nothing about the strand, and a nucleotide hit
        on the reverse strand was indistinguishable from one on the forward
        strand.
        """
        frame = getattr(hsp, "frame", None)
        query_frame = hit_frame = None
        if isinstance(frame, (tuple, list)):
            if len(frame) > 0:
                query_frame = frame[0]
            if len(frame) > 1:
                hit_frame = frame[1]
        strand = None
        if isinstance(hit_frame, int):
            strand = "plus" if hit_frame > 0 else "minus" if hit_frame < 0 else None
        return {
            "score": getattr(hsp, "score", 0),
            "bits": getattr(hsp, "bits", 0),
            "expect": getattr(hsp, "expect", 0),
            "identities": getattr(hsp, "identities", 0),
            "positives": getattr(hsp, "positives", 0),
            "gaps": getattr(hsp, "gaps", 0),
            "align_length": getattr(hsp, "align_length", 0),
            "query_start": getattr(hsp, "query_start", 0),
            "query_end": getattr(hsp, "query_end", 0),
            "hit_start": getattr(hsp, "sbjct_start", 0),
            "hit_end": getattr(hsp, "sbjct_end", 0),
            "query_frame": query_frame,
            "hit_frame": hit_frame,
            "hit_strand": strand,
            "query": getattr(hsp, "query", ""),
            "match": getattr(hsp, "match", ""),
            "sbjct": getattr(hsp, "sbjct", ""),
        }

    def _parse_blast_results(self, blast_xml: str) -> Dict[str, Any]:
        """Parse BLAST XML results into structured data"""
        try:
            blast_record = NCBIXML.read(StringIO(blast_xml))

            results = {
                "query_id": blast_record.query_id,
                "query_length": blast_record.query_length,
                "database": blast_record.database,
                "algorithm": blast_record.application,
                "alignments": [],
            }

            for alignment in blast_record.alignments:
                results["alignments"].append(
                    {
                        "hit_id": getattr(alignment, "hit_id", "unknown"),
                        "hit_def": getattr(alignment, "hit_def", "unknown"),
                        "hit_length": getattr(alignment, "length", 0),
                        "hsps": [self._hsp_to_dict(hsp) for hsp in alignment.hsps],
                    }
                )

            return results

        except Exception as e:
            return {
                "status": "error",
                "error": f"Failed to parse BLAST results: {str(e)}",
                "raw_xml": (
                    blast_xml[:1000] + "..." if len(blast_xml) > 1000 else blast_xml
                ),
            }

    # ------------------------------------------------------------------
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute BLAST search using NCBI's BLAST URL API."""
        if not BIOPYTHON_AVAILABLE:
            return {
                "status": "error",
                "error": "Biopython is required for BLAST tools. Install with: pip install biopython",
            }

        sequence = str(arguments.get("sequence") or "")

        # Determine blast_type from tool name or arguments
        tool_name = self.tool_config.get("name", "")
        if "protein" in tool_name.lower():
            default_blast_type = "blastp"
            default_database = "nr"
        else:
            default_blast_type = "blastn"
            default_database = "nt"

        blast_type = arguments.get("blast_type") or default_blast_type
        database = arguments.get("database") or default_database
        expect = arguments.get("expect")
        if expect is None:
            expect = 10.0
        hitlist_size = arguments.get("hitlist_size")
        if hitlist_size is None:
            hitlist_size = 50
        try:
            hitlist_size = int(hitlist_size)
        except (TypeError, ValueError):
            return {"status": "error", "error": "hitlist_size must be an integer"}
        if hitlist_size < 1:
            return {"status": "error", "error": "hitlist_size must be at least 1"}

        max_wait = arguments.get("max_wait_seconds")
        if max_wait is None:
            max_wait = self.max_wait_time
        try:
            max_wait = float(max_wait)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "max_wait_seconds must be a number of seconds",
            }
        max_wait = max(MIN_MAX_WAIT_SECONDS, min(max_wait, MAX_MAX_WAIT_SECONDS))

        if not sequence.strip():
            return {"status": "error", "error": "Missing required parameter: sequence"}
        if len(sequence.strip()) < 10:
            return {
                "status": "error",
                "error": "Sequence too short (minimum 10 residues)",
            }

        try:
            rid, rtoe = self._submit(
                {
                    "CMD": "Put",
                    "PROGRAM": blast_type,
                    "DATABASE": database,
                    "QUERY": sequence,
                    "EXPECT": expect,
                    "HITLIST_SIZE": hitlist_size,
                    "FORMAT_TYPE": "XML",
                    "tool": "tooluniverse",
                }
            )
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Could not submit the BLAST search to NCBI: {e}",
            }
        except _BlastServiceError as e:
            return {"status": "error", "error": str(e)}

        result_url = f"{NCBI_BLAST_URL}?CMD=Get&RID={rid}"

        first_delay = _FIRST_POLL_DELAY
        if isinstance(rtoe, int) and rtoe > 0:
            first_delay = min(max(float(rtoe), 1.0), _FIRST_POLL_DELAY)

        try:
            ready, waited = self._wait_for_result(rid, max_wait, first_delay)
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": (
                    f"Lost contact with NCBI while waiting for BLAST request {rid}: {e}"
                ),
                "request_id": rid,
                "result_url": result_url,
            }
        except _BlastServiceError as e:
            return {
                "status": "error",
                "error": str(e),
                "request_id": rid,
                "result_url": result_url,
            }

        if not ready:
            return {
                "status": "error",
                "error": (
                    f"NCBI BLAST was still running after {round(waited, 1)}s, so the "
                    f"wrapper stopped waiting at its {int(max_wait)}s limit instead "
                    f"of holding the call open. The search itself was accepted and "
                    f"is request id {rid}: raise max_wait_seconds, or collect the "
                    f"result from {result_url} (NCBI keeps it about 24 hours)."
                ),
                "request_id": rid,
                "result_url": result_url,
                "waited_seconds": round(waited, 1),
                "max_wait_seconds": int(max_wait),
                "timed_out": True,
            }

        try:
            blast_xml = self._fetch_xml(rid, hitlist_size)
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Could not collect BLAST result {rid} from NCBI: {e}",
                "request_id": rid,
                "result_url": result_url,
            }

        parsed_results = self._parse_blast_results(blast_xml)

        if "error" in parsed_results:
            return {
                "status": "error",
                "error": parsed_results["error"],
                "raw_data": parsed_results.get("raw_xml", ""),
                "request_id": rid,
            }

        hit_count = len(parsed_results["alignments"])
        result = {
            "status": "success",
            "data": parsed_results,
            "query_sequence": sequence,
            "blast_type": blast_type,
            "database": database,
            "hit_count": hit_count,
            "request_id": rid,
            "waited_seconds": round(waited, 1),
            # A hit list as long as the limit is a list that was cut: BLAST
            # reports the best hitlist_size hits and says nothing about the
            # rest, so the limit has to be reported next to the count.
            "hitlist_size": hitlist_size,
            "hit_list_truncated": hit_count >= hitlist_size,
        }
        if result["hit_list_truncated"]:
            result["truncation_note"] = (
                f"NCBI returned the {hit_count} best hits, which is the hitlist_size "
                "asked for; further hits above the E-value threshold may exist. "
                "Raise hitlist_size to see them."
            )
        return result
