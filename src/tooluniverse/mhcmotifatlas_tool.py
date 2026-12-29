"""MHC Motif Atlas - naturally-presented MHC ligand peptides tool.

The MHC Motif Atlas (mhcmotifatlas.org) provides curated lists of
naturally-presented MHC ligand peptides per allele (MHC class I and class II)
across human, mouse, cattle and chicken, together with per-allele MHC protein
sequences. These data support binding-motif and specificity analysis.

This tool retrieves ligand peptides for a given allele and, optionally, the
MHC protein sequence for that allele. All endpoints are keyless plain-text
TSV files.

Endpoints:
- http://mhcmotifatlas.org/data/classI/all_peptides.txt        (Allele, Peptide)
- http://mhcmotifatlas.org/data/classII/MS/Peptides/all_peptides.txt
                                                  (Allele, Peptide, Core)
- http://mhcmotifatlas.org/data/classI/MHC_I_sequences.txt     (Allele, Sequence)
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .http_utils import request_with_retry
from .tool_registry import register_tool

# Standard MHC nomenclature, e.g. "HLA-A*02:01", "A*02:01:01:01",
# "DRB1*01:01", "BoLA-DRB3*001:01". Only the first two fields identify the
# allele the atlas tabulates, so anything after them is dropped.
_STANDARD_ALLELE = re.compile(
    r"^(?P<locus>[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)"
    r"\*(?P<field1>\d+):(?P<field2>\d+)(?::[\d:A-Za-z]+)?$"
)
# Mouse class I, written "H2-Kb" in the atlas and "H-2Kb"/"H2Kb" elsewhere.
_MOUSE_CLASS_I = re.compile(r"^H-?2-?(?P<haplotype>[A-Za-z0-9]+)$")

_BASE_URL = "http://mhcmotifatlas.org/data"
_REQUEST_TIMEOUT = 30

_PEPTIDE_URLS = {
    "I": f"{_BASE_URL}/classI/all_peptides.txt",
    "II": f"{_BASE_URL}/classII/MS/Peptides/all_peptides.txt",
}
_SEQUENCE_URLS = {
    "I": f"{_BASE_URL}/classI/MHC_I_sequences.txt",
    "II": f"{_BASE_URL}/classII/MHC_II_sequences.txt",
}


@register_tool("MHCMotifAtlasTool")
class MHCMotifAtlasTool(BaseTool):
    """Retrieve naturally-presented MHC ligand peptides per allele."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            # The caller's spelling is kept as written and resolved against the
            # atlas's own Allele column further down, case ignored. Upper-casing
            # it here instead made every non-human allele in the atlas
            # unreachable, because the atlas writes those in mixed case:
            # "H2-Kb" became "H2-KB" and its 8,098 mouse ligands were reported
            # as "No ligands found", as were cattle (BoLA_DRB3_*) and chicken
            # (Gaga_BLB*) -- 28 of the 237 alleles and 99,441 of the 1,087,972
            # peptide rows (measured 2026-12-29).
            allele = (arguments.get("allele") or "").strip()
            if not allele:
                return {
                    "status": "error",
                    "error": "allele is required (e.g. 'A0101' for class I, 'DRB1_01_01' for class II)",
                }

            mhc_class = self._normalize_class(arguments.get("mhc_class", "I"))
            if mhc_class not in ("I", "II"):
                return {
                    "status": "error",
                    "error": "mhc_class must be 'I' or 'II'",
                }

            include_sequence = arguments.get("include_sequence", False)
            if not isinstance(include_sequence, bool):
                return {
                    "status": "error",
                    "error": "include_sequence must be a boolean",
                }

            limit = arguments.get("limit", 100)
            offset = arguments.get("offset", 0)
            if limit is None:
                limit = 100
            if offset is None:
                offset = 0
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not 1 <= limit <= 1000
            ):
                return {
                    "status": "error",
                    "error": "limit must be an integer from 1 to 1000",
                }
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                }

            return self._fetch_ligands(
                allele, mhc_class, include_sequence, limit, offset
            )
        except Exception as exc:  # never raise
            return {"status": "error", "error": f"Unexpected error: {exc}"}

    @staticmethod
    def _normalize_class(value: Any) -> str:
        s = str(value).strip().upper()
        s = s.replace("MHC-", "").replace("CLASS", "").replace("MHC", "").strip()
        if s in ("1", "I"):
            return "I"
        if s in ("2", "II"):
            return "II"
        return s

    @staticmethod
    def _atlas_candidates(allele: str, mhc_class: str) -> List[str]:
        """Spellings of one allele to try against the atlas's Allele column.

        The atlas codes an allele as "A0201" (class I) or "DRB1_01_01" (class
        II), while every sibling HLA tool in ToolUniverse answers in standard
        nomenclature -- VDJdb returns ``mhc.a: "HLA-A*02:01"`` and IEDB
        ``mhc_restriction: "HLA-A*02:01"``. Passing either straight through
        matched nothing, so "HLA-A*02:01" was reported as no ligands for the
        atlas's best-covered allele (22,475 peptides under "A0201").
        """
        candidates: List[str] = []

        def add(value: str) -> None:
            if value and value not in candidates:
                candidates.append(value)

        add(allele)
        core = allele[4:].strip() if allele[:4].upper() == "HLA-" else allele
        add(core)

        mouse = _MOUSE_CLASS_I.match(core)
        if mouse and mhc_class == "I":
            add(f"H2-{mouse.group('haplotype')}")

        # A class II heterodimer is one code built from both chains, e.g.
        # "DPA1_01_03__DPB1_04_01"; accept the usual separators between them.
        chains = [part for part in re.split(r"__|/|\+", core) if part.strip()]
        coded = []
        for chain in chains:
            match = _STANDARD_ALLELE.match(chain.strip())
            if not match:
                coded = []
                break
            locus = match.group("locus")
            field1, field2 = match.group("field1"), match.group("field2")
            if mhc_class == "II":
                coded.append(f"{locus.replace('-', '_')}_{field1}_{field2}")
            else:
                coded.append(f"{locus}{field1}{field2}")
        if coded:
            add("__".join(coded) if mhc_class == "II" else coded[0])
        return candidates

    @staticmethod
    def _sequence_keys(atlas_allele: str, mhc_class: str) -> List[str]:
        """Allele keys to look up in the per-class MHC sequence table.

        The atlas's two class II tables do not agree with each other: the
        peptide table keys on "DRB1_01_01" while MHC_II_sequences.txt keys on
        "DRB1*01:01", so looking the peptide-table code up in the sequence
        table never matched and every class II sequence request answered "No
        MHC protein sequence found" for an allele whose sequence is on file.
        Mouse rows are the exception -- they are spelled "H2_Aa_b" in both.
        """
        if mhc_class != "II":
            return [atlas_allele]
        keys = []
        for chain in atlas_allele.split("__"):
            chain = chain.strip()
            if not chain or chain.lower() == "reverse":
                continue
            if chain[:3].upper() == "H2_":
                keys.append(chain)
                continue
            parts = chain.split("_")
            if len(parts) >= 3:
                locus = "-".join(parts[:-2])
                keys.append(f"{locus}*{parts[-2]}:{parts[-1]}")
            else:
                keys.append(chain)
        return keys

    @staticmethod
    def _index_first_column(lines: List[str]) -> Dict[str, str]:
        """Map the upper-cased first column of a TSV to its own spelling."""
        index: Dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            key = line.split("\t", 1)[0]
            if key:
                index.setdefault(key.upper(), key)
        return index

    def _fetch_text(self, url: str) -> Dict[str, Any]:
        try:
            resp = request_with_retry(requests, "GET", url, timeout=_REQUEST_TIMEOUT)
        except Exception as exc:
            return {"status": "error", "error": f"Request failed: {exc}"}
        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"HTTP {resp.status_code} fetching {url}",
            }
        return {"status": "success", "text": resp.text}

    def _fetch_ligands(
        self,
        allele: str,
        mhc_class: str,
        include_sequence: bool,
        limit: int,
        offset: int,
    ) -> Dict[str, Any]:
        result = self._fetch_text(_PEPTIDE_URLS[mhc_class])
        if result.get("status") == "error":
            return result

        lines = result["text"].splitlines()
        if not lines:
            return {"status": "error", "error": "Empty peptide table"}

        header = lines[0].split("\t")
        has_core = len(header) >= 3 and header[2].lower() == "core"

        index = self._index_first_column(lines)
        resolved = None
        for candidate in self._atlas_candidates(allele, mhc_class):
            resolved = index.get(candidate.upper())
            if resolved:
                break

        if resolved is None:
            return {
                "status": "error",
                "error": (
                    f"No allele matching '{allele}' is tabulated in MHC class "
                    f"{mhc_class} of the MHC Motif Atlas. Standard "
                    "nomenclature is accepted ('HLA-A*02:01', 'DRB1*01:01') "
                    "as well as the atlas's own codes ('A0201', 'H2-Kb', "
                    "'DRB1_01_01', 'DPA1_01_03__DPB1_04_01'). Check the class: "
                    "an HLA-DR/DP/DQ or H2-A/E allele is class II, an "
                    "HLA-A/B/C or H2-K/D/L allele class I."
                ),
                "requested_allele": allele,
                "tried": self._atlas_candidates(allele, mhc_class),
                "mhc_class": mhc_class,
            }

        matches: List[Dict[str, str]] = []
        for line in lines[1:]:
            if not line:
                continue
            cols = line.split("\t")
            if len(cols) < 2:
                continue
            if cols[0] != resolved:
                continue
            rec = {"peptide": cols[1]}
            if has_core and len(cols) >= 3:
                rec["core"] = cols[2]
            matches.append(rec)

        requested_allele = allele
        allele = resolved
        peptides = matches[offset : offset + limit]
        next_offset = offset + len(peptides)
        has_more = next_offset < len(matches)

        chains: List[Dict[str, Any]] = []
        sequence = None
        sequence_error = None
        if include_sequence:
            chains, sequence_error = self._fetch_sequence(allele, mhc_class)
            found = [c for c in chains if c.get("sequence")]
            # A class II heterodimer has two chains, so there is no single
            # sequence for it; `sequence_chains` names each one.
            sequence = found[0]["sequence"] if len(found) == 1 else None

        return {
            "status": "success",
            "data": {
                "allele": allele,
                "mhc_class": mhc_class,
                "peptides": peptides,
                "sequence": sequence,
                "sequence_chains": chains,
            },
            "metadata": {
                "source": "MHC Motif Atlas (mhcmotifatlas.org)",
                "requested_allele": requested_allele,
                "resolved_allele": allele,
                "total_matches": len(matches),
                "total_matches_is_exact": True,
                "returned": len(peptides),
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "truncated": offset > 0 or has_more,
                "result_set_complete": offset == 0 and len(peptides) == len(matches),
                "has_core_column": has_core,
                "sequence_requested": include_sequence,
                "sequence_found": bool(chains)
                and all(c.get("sequence") for c in chains),
                "sequence_error": sequence_error,
                "requested_scope_complete": not include_sequence
                or (bool(chains) and all(c.get("sequence") for c in chains)),
            },
        }

    def _fetch_sequence(
        self, allele: str, mhc_class: str
    ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
        """One row per MHC chain of this allele, with its protein sequence."""
        url = _SEQUENCE_URLS.get(mhc_class)
        if not url:
            return [], f"No sequence table is configured for MHC class {mhc_class}"
        result = self._fetch_text(url)
        if result.get("status") == "error":
            return [], result.get("error")

        lines = result["text"].splitlines()
        sequences: Dict[str, str] = {}
        for line in lines[1:]:
            if not line:
                continue
            cols = line.split("\t")
            if len(cols) >= 2 and cols[0]:
                sequences.setdefault(cols[0].upper(), cols[1])

        chains: List[Dict[str, Any]] = []
        missing: List[str] = []
        for key in self._sequence_keys(allele, mhc_class):
            sequence = sequences.get(key.upper())
            chains.append({"allele": key, "sequence": sequence})
            if sequence is None:
                missing.append(key)

        if missing:
            return chains, (
                "No MHC protein sequence on file for "
                f"{', '.join(repr(name) for name in missing)}"
            )
        return chains, None
