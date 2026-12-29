"""
hu.MAP 3.0 Tool

Access to hu.MAP 3.0, a proteome-wide map of human protein complexes inferred
by machine learning from large-scale mass-spectrometry protein-protein
interaction data (over 25,000 experiments). hu.MAP 3.0 reports 15,326 predicted
complexes, each with a confidence score (1 = highest confidence) and its member
proteins as UniProt accessions and gene names.

hu.MAP is complementary to curated/experimental resources: whereas CORUM and
the EBI Complex Portal record individually curated complexes, hu.MAP is a
data-driven prediction across the whole proteome, so it covers many complexes
that have no manual annotation. Confidence reflects the strength of the
supporting interaction evidence, not manual curation.

The hu.MAP 3.0 site is a static download page with no query API, so this tool
downloads the complete complex-membership table once
(hu.MAP3.0_complexes_wConfidenceScores..._wGenenames CSV, ~1.3 MB), keeps it in
the user's cache folder as an SQLite file, and answers all queries from that.

Website / download: https://humap3.proteincomplexes.org/
Reference: Drew, Wallingford & Marcotte, hu.MAP 3.0 (bioRxiv 2024).
"""

import sqlite3
from typing import Any, Dict, List, Union

import requests

from .base_tool import BaseTool
from .bulk_table import BulkTable
from .http_utils import DEFAULT_USER_AGENT
from .tool_registry import register_tool

_DOWNLOAD_URL = (
    "https://humap3.proteincomplexes.org/static/downloads/humap3/"
    "hu.MAP3.0_complexes_wConfidenceScores_total15326_wGenenames_20240922.csv"
)
# The download server does not filter on User-Agent: the house string, a
# made-up one and no User-Agent header at all all answer 200/206 with the real
# CSV header (measured 2026-12-28), so there is nothing to pretend to be.
_USER_AGENT = DEFAULT_USER_AGENT


def _members(column: str):
    """The members in capitals, each between bars so that it is found whole."""
    return lambda row: "|" + "|".join(row[column].upper().split()) + "|"


_TABLE = BulkTable(
    "humap3_complexes",
    _DOWNLOAD_URL,
    required=("HuMAP3_ID", "ComplexConfidence", "Uniprot_ACCs", "genenames"),
    keys={
        "complex_id": lambda r: r["HuMAP3_ID"].strip(),
        "genes": _members("genenames"),
        "uniprots": _members("Uniprot_ACCs"),
    },
    max_age=30 * 86400,  # the address names one dated release
    timeout=30,
    headers={"User-Agent": _USER_AGENT},
    indexed=("complex_id",),
)


def _confidence(text: str) -> Union[int, float, str]:
    for number in (int, float):
        try:
            return number(text)
        except ValueError:
            pass
    return text


def _complex(row: Dict[str, str]) -> Dict[str, Any]:
    uniprots = row["Uniprot_ACCs"].split()
    return {
        "complex_id": row["HuMAP3_ID"].strip(),
        "confidence": _confidence(row["ComplexConfidence"].strip()),
        "uniprot_accessions": uniprots,
        "genes": row["genenames"].split(),
        "n_subunits": len(uniprots),
    }


@register_tool("HuMAP3Tool")
class HuMAP3Tool(BaseTool):
    """Query hu.MAP 3.0 predicted human protein complexes from the cached table.

    One class serves three operations, selected through ``fields.operation``:
      - ``get_complexes_by_gene``    : complexes containing a gene symbol
      - ``get_complexes_by_protein`` : complexes containing a UniProt accession
      - ``get_complex``              : members of one complex by its hu.MAP id
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_complexes_by_gene"
        )

    @staticmethod
    def _find(where: str, value: str) -> List[Dict[str, Any]]:
        with _TABLE.open() as table:
            return [_complex(row) for row in table.find(where, [value])[1]]

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            return self._answer(arguments)
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {_TABLE.timeout}s"}
        except requests.exceptions.RequestException as err:
            return {"status": "error", "error": f"Download failed: {err}"}
        except (OSError, RuntimeError, sqlite3.Error) as err:
            return {
                "status": "error",
                "error": f"Could not load hu.MAP 3.0 data: {err}",
            }

    def _answer(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.operation
        if operation == "get_complexes_by_gene":
            return self._by_gene(arguments)
        if operation == "get_complexes_by_protein":
            return self._by_protein(arguments)
        if operation == "get_complex":
            return self._get_complex(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _by_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene = arguments.get("gene")
        if not gene or not str(gene).strip():
            return {"status": "error", "error": "Missing required parameter: gene"}
        data = self._find("instr(genes, ?)", f"|{str(gene).strip().upper()}|")
        return {
            "status": "success",
            "gene": str(gene).strip(),
            "count": len(data),
            "data": data,
        }

    def _by_protein(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        accession = arguments.get("uniprot_accession")
        if not accession or not str(accession).strip():
            return {
                "status": "error",
                "error": "Missing required parameter: uniprot_accession",
            }
        data = self._find("instr(uniprots, ?)", f"|{str(accession).strip().upper()}|")
        return {
            "status": "success",
            "uniprot_accession": str(accession).strip(),
            "count": len(data),
            "data": data,
        }

    def _get_complex(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        complex_id = arguments.get("complex_id")
        if not complex_id or not str(complex_id).strip():
            return {
                "status": "error",
                "error": "Missing required parameter: complex_id",
            }
        found = self._find("complex_id = ?", str(complex_id).strip())
        if not found:
            return {
                "status": "error",
                "error": f"No hu.MAP 3.0 complex found for id '{complex_id}'",
            }
        return {"status": "success", "data": found[-1]}
