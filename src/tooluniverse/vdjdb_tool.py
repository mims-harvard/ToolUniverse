"""
VDJdb - TCR/BCR Clonotype Database Tool

Provides access to the VDJdb API for querying T-cell receptor (TCR) and
B-cell receptor (BCR) sequences with known antigen specificities.

VDJdb is a curated database of TCR sequences with experimentally
verified antigen specificity data, integrating 226,000+ records
from 300+ studies across human, mouse, and macaque species.

API base: https://vdjdb.com/api/
No authentication required.

Reference: Bagaev et al., NAR 2020 (PMID: 31782517)
"""

import json
import requests
from typing import Any, Dict, List, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool


VDJDB_BASE_URL = "https://vdjdb.com/api"

# Column name -> index mapping based on /api/database/meta.
# VDJdb now answers 22 columns per row (confirmed live against
# /api/database/meta: numberOfColumns == 22). The six after vdjdb.score are
# the record's experimental-validation and structural-support evidence --
# the provenance that makes this a database of "experimentally verified"
# antigen specificity -- and had been dropped from every search row because
# this list stopped at vdjdb.score. They arrive as plain strings
# ('True'/'false'/''), not JSON.
COLUMN_NAMES = [
    "gene",
    "cdr3",
    "v.segm",
    "j.segm",
    "species",
    "mhc.a",
    "mhc.b",
    "mhc.class",
    "antigen.epitope",
    "antigen.gene",
    "antigen.species",
    "reference.id",
    "method",
    "meta",
    "cdr3fix",
    "vdjdb.score",
    "TCR_hash",
    "evidence.validation.same.study",
    "evidence.validation.independent",
    "evidence.structure.native",
    "evidence.structure.contacts",
    "evidence.structure.quality",
]

# VDJdb's `species` column is an exact-match filter restricted to these 3
# CamelCase values -- common plain-language aliases (confirmed live:
# "human" silently matched zero of the 20,139 real HomoSapiens records)
# are normalized here rather than left to fail silently.
_SPECIES_ALIASES = {
    "human": "HomoSapiens",
    "homosapiens": "HomoSapiens",
    "mouse": "MusMusculus",
    "musmusculus": "MusMusculus",
    "macaque": "MacacaMulatta",
    "monkey": "MacacaMulatta",
    "macacamulatta": "MacacaMulatta",
}


def _normalize_species(species: Optional[str]) -> Optional[str]:
    if not species:
        return species
    return _SPECIES_ALIASES.get(species.strip().lower(), species)


def _parse_row(entries: List[str], metadata: Dict) -> Dict[str, Any]:
    """Parse a raw VDJdb search row into a structured dictionary."""
    record = {}
    for i, col_name in enumerate(COLUMN_NAMES):
        if i < len(entries):
            val = entries[i]
            # Parse JSON fields
            if col_name in ("method", "meta", "cdr3fix"):
                try:
                    val = json.loads(val)
                except (json.JSONDecodeError, TypeError):
                    pass
            # Convert score to integer
            elif col_name == "vdjdb.score":
                try:
                    val = int(val)
                except (ValueError, TypeError):
                    pass
            record[col_name] = val

    # Add metadata
    if metadata:
        record["paired_id"] = metadata.get("pairedID", "0")
        record["cdr3_v_end"] = metadata.get("cdr3vEnd")
        record["cdr3_j_start"] = metadata.get("cdr3jStart")

    return record


@register_tool("VDJDBTool")
class VDJDBTool(BaseTool):
    """
    Tool for querying the VDJdb T-cell receptor sequence database.

    VDJdb is a curated database of TCR sequences with experimentally
    verified antigen specificity. It links CDR3 sequences to specific
    epitopes, MHC alleles, and antigen sources.

    Supported operations:
    - search_cdr3: Search by CDR3 amino acid sequence
    - get_antigen_specificity: Search by epitope sequence
    - get_database_summary: Get database statistics
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.session = requests.Session()
        self.timeout = 30

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the VDJdb API tool with given arguments."""
        if not isinstance(arguments, dict):
            return {"status": "error", "error": "arguments must be an object"}
        operation = arguments.get("operation")
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        operation_handlers = {
            "search_cdr3": self._search_cdr3,
            "get_antigen_specificity": self._get_antigen_specificity,
            "get_database_summary": self._get_database_summary,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": list(operation_handlers.keys()),
            }

        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "VDJdb API request timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to VDJdb API"}
        except Exception as e:
            return {"status": "error", "error": f"VDJdb operation failed: {str(e)}"}

    def _post_search(
        self,
        filters: List[Dict],
        page: Optional[int] = None,
        page_size: int = 25,
        paired: bool = False,
        sort: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Make a POST search request to VDJdb API."""
        url = f"{VDJDB_BASE_URL}/database/search"
        body = {"filters": filters}
        if page is not None:
            body["page"] = page
            body["pageSize"] = page_size
        if paired:
            body["paired"] = True
        if sort:
            body["sort"] = sort

        response = self.session.post(
            url,
            json=body,
            headers={"Content-Type": "application/json"},
            timeout=self.timeout,
        )

        if response.status_code != 200:
            return {
                "ok": False,
                "error": f"VDJdb API returned status {response.status_code}",
                "detail": response.text[:500],
            }

        try:
            data = response.json()
        except Exception:
            return {"ok": False, "error": "Invalid JSON response from VDJdb"}

        return {"ok": True, "data": data}

    def _search_cdr3(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search VDJdb by CDR3 amino acid sequence."""
        cdr3 = arguments.get("cdr3")
        if not cdr3:
            return {"status": "error", "error": "cdr3 parameter is required"}

        # Fix-R8A-3: VDJdb's API 500s on a CDR3 containing a character
        # outside the 20 standard amino acid one-letter codes (confirmed
        # live with 'X', a common placeholder for an unresolved residue in
        # real sequencing-derived CDR3 calls) instead of a clean 4xx/empty
        # result. Reject it client-side with an actionable message rather
        # than passing the raw upstream 500 through.
        invalid_chars = sorted(set(cdr3.upper()) - set("ACDEFGHIKLMNPQRSTVWY"))
        if invalid_chars:
            return {
                "status": "error",
                "error": (
                    f"cdr3 contains character(s) not in the 20 standard "
                    f"amino acid one-letter codes: {invalid_chars}. VDJdb's "
                    "API does not accept ambiguous codes (e.g. 'X' for an "
                    "unresolved residue) and returns a server error rather "
                    "than a normal empty result. Remove or resolve these "
                    "positions before searching."
                ),
            }

        species = _normalize_species(arguments.get("species"))
        gene = arguments.get("gene")
        match_type = arguments.get("match_type", "exact")
        page = arguments.get("page", 0)
        page_size = arguments.get("page_size", 25)
        if match_type not in {"exact", "fuzzy", "pattern"}:
            return {
                "status": "error",
                "error": "match_type must be exact, fuzzy, or pattern",
            }
        error = self._validate_controls(page, page_size, species, gene)
        if error:
            return error

        filters = []

        # CDR3 filter
        if match_type == "exact":
            filters.append(
                {
                    "column": "cdr3",
                    "value": cdr3,
                    "filterType": "exact",
                    "negative": False,
                }
            )
        elif match_type == "fuzzy":
            # Fuzzy match: value format is "sequence:substitutions:insertions:deletions"
            subs = arguments.get("substitutions", 1)
            ins = arguments.get("insertions", 1)
            dels = arguments.get("deletions", 1)
            filters.append(
                {
                    "column": "cdr3",
                    "value": f"{cdr3}:{subs}:{ins}:{dels}",
                    "filterType": "sequence",
                    "negative": False,
                }
            )
        elif match_type == "pattern":
            filters.append(
                {
                    "column": "cdr3",
                    "value": cdr3,
                    "filterType": "pattern",
                    "negative": False,
                }
            )

        # Optional species filter
        if species:
            filters.append(
                {
                    "column": "species",
                    "value": species,
                    "filterType": "exact",
                    "negative": False,
                }
            )

        # Optional gene filter (TRA or TRB)
        if gene:
            filters.append(
                {
                    "column": "gene",
                    "value": gene,
                    "filterType": "exact",
                    "negative": False,
                }
            )

        result = self._post_search(filters, page=page, page_size=page_size)
        if not result["ok"]:
            return {"status": "error", "error": result["error"]}

        raw = result["data"]
        error = self._validate_page(raw, page, page_size)
        if error:
            return error
        records = [
            _parse_row(row["entries"], row.get("metadata", {}))
            for row in raw.get("rows", [])
        ]

        return {
            "status": "success",
            "data": {
                "records": records,
                "records_found": raw.get("recordsFound", 0),
                "page": raw.get("page", -1),
                "page_size": raw.get("pageSize", -1),
                "page_count": raw.get("pageCount", -1),
                "has_more": page + 1 < raw["pageCount"],
                "next_page": page + 1 if page + 1 < raw["pageCount"] else None,
                "result_set_complete": raw["recordsFound"] == len(records),
            },
        }

    def _get_antigen_specificity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search VDJdb by epitope sequence to find TCRs recognizing an antigen."""
        epitope = arguments.get("epitope")
        if not epitope:
            return {"status": "error", "error": "epitope parameter is required"}

        species = _normalize_species(arguments.get("species"))
        gene = arguments.get("gene")
        mhc_class = arguments.get("mhc_class")
        min_score = arguments.get("min_score")
        page = arguments.get("page", 0)
        page_size = arguments.get("page_size", 25)
        error = self._validate_controls(page, page_size, species, gene)
        if error:
            return error
        if mhc_class not in {None, "MHCI", "MHCII"}:
            return {"status": "error", "error": "mhc_class must be MHCI or MHCII"}
        if min_score is not None and (
            isinstance(min_score, bool)
            or not isinstance(min_score, int)
            or not 0 <= min_score <= 3
        ):
            return {
                "status": "error",
                "error": "min_score must be an integer from 0 to 3",
            }

        filters = [
            {
                "column": "antigen.epitope",
                "value": epitope,
                "filterType": "exact",
                "negative": False,
            }
        ]

        if species:
            filters.append(
                {
                    "column": "species",
                    "value": species,
                    "filterType": "exact",
                    "negative": False,
                }
            )

        if gene:
            filters.append(
                {
                    "column": "gene",
                    "value": gene,
                    "filterType": "exact",
                    "negative": False,
                }
            )

        if mhc_class:
            filters.append(
                {
                    "column": "mhc.class",
                    "value": mhc_class,
                    "filterType": "exact",
                    "negative": False,
                }
            )

        if min_score is not None:
            filters.append(
                {
                    "column": "vdjdb.score",
                    "value": str(min_score),
                    "filterType": "level",
                    "negative": False,
                }
            )

        result = self._post_search(filters, page=page, page_size=page_size)
        if not result["ok"]:
            return {"status": "error", "error": result["error"]}

        raw = result["data"]
        error = self._validate_page(raw, page, page_size)
        if error:
            return error
        records = [
            _parse_row(row["entries"], row.get("metadata", {}))
            for row in raw.get("rows", [])
        ]

        return {
            "status": "success",
            "data": {
                "records": records,
                "records_found": raw.get("recordsFound", 0),
                "page": raw.get("page", -1),
                "page_size": raw.get("pageSize", -1),
                "page_count": raw.get("pageCount", -1),
                "has_more": page + 1 < raw["pageCount"],
                "next_page": page + 1 if page + 1 < raw["pageCount"] else None,
                "result_set_complete": raw["recordsFound"] == len(records),
            },
        }

    @staticmethod
    def _validate_controls(page, page_size, species, gene):
        if isinstance(page, bool) or not isinstance(page, int) or page < 0:
            return {"status": "error", "error": "page must be a non-negative integer"}
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 100
        ):
            return {
                "status": "error",
                "error": "page_size must be an integer from 1 to 100",
            }
        if species not in {None, "HomoSapiens", "MusMusculus", "MacacaMulatta"}:
            return {"status": "error", "error": "species is not supported by VDJdb"}
        if gene not in {None, "TRA", "TRB"}:
            return {"status": "error", "error": "gene must be TRA or TRB"}
        return None

    @staticmethod
    def _validate_page(raw, page, page_size):
        if (
            not isinstance(raw, dict)
            or raw.get("page") != page
            or raw.get("pageSize") != page_size
            or not isinstance(raw.get("rows"), list)
            or not isinstance(raw.get("recordsFound"), int)
            or not isinstance(raw.get("pageCount"), int)
        ):
            return {
                "status": "error",
                "error": "VDJdb returned inconsistent pagination metadata",
            }
        return None

    def _get_database_summary(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get VDJdb database metadata and column information."""
        url = f"{VDJDB_BASE_URL}/database/meta"
        response = self.session.get(url, timeout=self.timeout)

        if response.status_code != 200:
            return {
                "status": "error",
                "error": f"VDJdb meta endpoint returned status {response.status_code}",
            }

        try:
            data = response.json()
        except Exception:
            return {"status": "error", "error": "Invalid JSON from VDJdb meta endpoint"}

        meta = data.get("metadata", {})
        columns = meta.get("columns", [])
        column_info = []
        for col in columns:
            column_info.append(
                {
                    "name": col.get("name"),
                    "title": col.get("title"),
                    "data_type": col.get("dataType"),
                    "column_type": col.get("columnType"),
                    "comment": col.get("comment"),
                }
            )

        return {
            "status": "success",
            "data": {
                "total_records": meta.get("numberOfRecords", 0),
                "number_of_columns": meta.get("numberOfColumns", 0),
                "columns": column_info,
            },
        }
