"""
GenCC (Gene Curation Coalition) tool for ToolUniverse.

GenCC aggregates gene-disease validity classifications from multiple expert
curators (ClinGen, Ambry Genetics, Genomics England PanelApp, OMIM, Orphanet,
etc.). It provides standardized gene-disease validity evidence levels:
Definitive, Strong, Moderate, Limited, Disputed, Refuted, Animal Model Only,
and No Known Disease Relationship.

Since GenCC has no REST API, this tool downloads and parses the TSV bulk
export from https://search.thegencc.org/download/action/submissions-export-tsv

API Documentation:
- GenCC website: https://thegencc.org
- Data downloads: https://search.thegencc.org/download

The table is kept on disk as an SQLite file and checked for changes after an
hour. Parsed in memory it took about 250 MB for as long as the process lived.
"""

import requests
from typing import Any, Dict, List, Tuple
from .base_tool import BaseTool
from .bulk_table import BulkTable
from .tool_registry import register_tool

GENCC_TSV_URL = "https://search.thegencc.org/download/action/submissions-export-tsv"

# Classification hierarchy from most to least confident
CLASSIFICATION_ORDER = {
    "Definitive": 1,
    "Strong": 2,
    "Moderate": 3,
    "Limited": 4,
    "Animal Model Only": 5,
    "Disputed": 6,
    "Refuted": 7,
    "No Known Disease Relationship": 8,
}


_TABLE = BulkTable(
    "gencc_submissions",
    GENCC_TSV_URL,
    required=(
        "gene_symbol",
        "submitted_as_hgnc_symbol",
        "disease_curie",
        "disease_title",
        "disease_original_curie",
        "classification_title",
        "submitter_title",
    ),
    keys={
        "symbol_upper": lambda r: r["gene_symbol"].upper(),
        "submitted_upper": lambda r: r["submitted_as_hgnc_symbol"].upper(),
        "title_lower": lambda r: r["disease_title"].lower(),
        "curie_lower": lambda r: r["disease_curie"].lower(),
        "original_lower": lambda r: r["disease_original_curie"].lower(),
        "classification_lower": lambda r: r["classification_title"].lower(),
        "submitter_lower": lambda r: r["submitter_title"].lower(),
        "gene": lambda r: r["gene_symbol"],
        "disease": lambda r: r["disease_curie"],
        "classification": lambda r: r["classification_title"],
        "submitter": lambda r: r["submitter_title"],
    },
    max_age=3600,
    timeout=120,
    headers={"User-Agent": "ToolUniverse/GenCC"},
    delimiter="\t",
    indexed=(
        "symbol_upper",
        "submitted_upper",
        "gene",
        "disease",
        "classification, submitter",
    ),
)

# HGNC renames genes (e.g. GBA to GBA1) and a submission may use the old name.
_GENE_IS = "(symbol_upper = ? OR submitted_upper = ?)"


def _disease_is(query: str) -> Tuple[str, List[str]]:
    """The condition for a disease name or curie.

    Substring match, or all words of the query in the disease title: GenCC
    names have hyphens, e.g. 'breast cancer' is to match 'breast-ovarian
    cancer, familial...'.
    """
    query = query.lower()
    where = [
        f"instr({column}, ?)"
        for column in ("title_lower", "curie_lower", "original_lower")
    ]
    values = [query] * 3
    words = query.split()
    if len(words) > 1:
        where.append("(" + " AND ".join(["instr(title_lower, ?)"] * len(words)) + ")")
        values += words
    return f"({' OR '.join(where)})", values


def _split_pmids(raw: str) -> List[str]:
    """GenCC packs the supporting PMIDs of a submission into one string,
    comma-delimited (15,889 of 31,868 submissions carry more than one)."""
    if not raw:
        return []
    return [p.strip() for p in raw.replace(";", ",").split(",") if p.strip()]


def _clean(value: str):
    """Normalise a GenCC cell: strip, drop the non-breaking spaces GenCC
    leaves in some URLs (e.g. 'PMID:\xa028106320'), empty string -> None."""
    if not value:
        return None
    v = value.replace("\xa0", " ").strip()
    return v or None


def _submission_row(r: Dict[str, str]) -> Dict[str, Any]:
    """One GenCC submission in the shape the tool returns.

    Both search handlers call this, so a gene search and a disease search
    carry the identical record (they used to each build their own and could
    drift). Beyond the harmonised gene/disease/classification labels, the
    substance of a GenCC submission is the evidence behind the call, and none
    of it reached the caller: the PMIDs the assertion rests on (filled on
    77% of submissions), the curator's public report URL (45%) and the
    assertion-criteria framework it followed (96%). A "Definitive"
    classification arrived with no way to read or cite why. The submitter's
    own disease target (disease_original_curie / _title, 100%) is kept beside
    the harmonised MONDO because harmonisation can retarget it, and the
    submission uuid with the GenCC curies for classification, inheritance and
    submitter are the keys to join or follow up.
    """
    return {
        "uuid": r.get("uuid"),
        "gene_symbol": r.get("gene_symbol", ""),
        "gene_curie": r.get("gene_curie", ""),
        "disease_title": r.get("disease_title", ""),
        "disease_curie": r.get("disease_curie", ""),
        "disease_original_curie": r.get("disease_original_curie", ""),
        "disease_original_title": r.get("disease_original_title", ""),
        "classification": r.get("classification_title", ""),
        "classification_curie": r.get("classification_curie", ""),
        "mode_of_inheritance": r.get("moi_title", ""),
        "mode_of_inheritance_curie": r.get("moi_curie", ""),
        "submitter": r.get("submitter_title", ""),
        "submitter_curie": r.get("submitter_curie", ""),
        "submitted_date": r.get("submitted_as_date", ""),
        "pmids": _split_pmids(r.get("submitted_as_pmids", "")),
        "public_report_url": _clean(r.get("submitted_as_public_report_url")),
        "assertion_criteria_url": _clean(r.get("submitted_as_assertion_criteria_url")),
        "notes": _clean(r.get("submitted_as_notes")),
    }


def _submissions(
    where: str, values: List[str], classification: str
) -> List[Dict[str, str]]:
    """The submissions that meet a condition, in GenCC's order."""
    if classification:
        where += " AND instr(classification_lower, ?)"
        values = [*values, classification.lower()]
    with _TABLE.open() as table:
        return table.find(where, values)[1]


@register_tool("GenCCTool")
class GenCCTool(BaseTool):
    """
    Tool for querying GenCC gene-disease validity classifications.

    GenCC (Gene Curation Coalition) aggregates gene-disease validity
    assessments from multiple expert curators worldwide. Classifications
    range from Definitive to Refuted, following ClinGen gene-disease
    validity framework standards.

    No authentication required. Data is downloaded from GenCC bulk export.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 120)
        self.parameter = tool_config.get("parameter", {})

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute GenCC operation."""
        operation = arguments.get("operation", "")
        # Auto-fill operation from tool config const if not provided by user
        if not operation:
            operation = self.get_schema_const_operation()

        if operation == "search_gene":
            return self._search_gene(arguments)
        elif operation == "search_disease":
            return self._search_disease(arguments)
        elif operation == "get_classifications":
            return self._get_classifications(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}. Supported: search_gene, search_disease, get_classifications",
            }

    def _search_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get gene-disease validity classifications for a gene.

        Args:
            arguments: Dict containing:
                - gene_symbol: HGNC gene symbol (e.g., BRCA2, TP53)
                - classification: Optional filter by classification level
        """
        gene_symbol = arguments.get("gene_symbol", "").strip().upper()
        if not gene_symbol:
            return {
                "status": "error",
                "error": "Missing required parameter: gene_symbol",
            }

        classification_filter = arguments.get("classification", "")

        try:
            matches = _submissions(_GENE_IS, [gene_symbol] * 2, classification_filter)

            # Build structured results
            results = []
            seen = set()
            for r in matches:
                key = (
                    r.get("disease_curie", ""),
                    r.get("submitter_title", ""),
                    r.get("classification_title", ""),
                )
                if key in seen:
                    continue
                seen.add(key)
                results.append(_submission_row(r))

            # Sort by classification strength
            results.sort(
                key=lambda x: CLASSIFICATION_ORDER.get(x["classification"], 99)
            )

            metadata: Dict[str, Any] = {
                "source": "GenCC (Gene Curation Coalition)",
                "gene_symbol": gene_symbol,
            }
            if not results:
                # GenCC uses current HGNC-approved symbols; older/alias symbols return empty.
                metadata["note"] = (
                    f"No GenCC submissions found for '{gene_symbol}'. "
                    "GenCC uses current HGNC-approved gene symbols. "
                    "If the gene was recently renamed (e.g. GBA→GBA1), "
                    "try the current approved symbol from HGNC."
                )
            return {
                "status": "success",
                "data": {
                    "gene_symbol": gene_symbol,
                    "submissions": results,
                    "submission_count": len(results),
                    "unique_diseases": len(set(r["disease_curie"] for r in results)),
                },
                "metadata": metadata,
            }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to download GenCC data: {str(e)}",
            }
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _search_disease(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Find genes with validity evidence for a disease.

        Args:
            arguments: Dict containing:
                - disease: Disease name or MONDO/OMIM ID to search
                - classification: Optional filter by classification level
        """
        disease = (
            arguments.get("disease") or arguments.get("disease_name", "")
        ).strip()
        if not disease:
            return {"status": "error", "error": "Missing required parameter: disease"}

        classification_filter = arguments.get("classification", "")

        try:
            matches = _submissions(*_disease_is(disease), classification_filter)

            # Deduplicate and structure results
            results = []
            seen = set()
            for r in matches:
                key = (
                    r.get("gene_symbol", ""),
                    r.get("disease_curie", ""),
                    r.get("submitter_title", ""),
                    r.get("classification_title", ""),
                )
                if key in seen:
                    continue
                seen.add(key)
                results.append(_submission_row(r))

            # Sort by classification strength
            results.sort(
                key=lambda x: CLASSIFICATION_ORDER.get(x["classification"], 99)
            )

            return {
                "status": "success",
                "data": {
                    "disease": disease,
                    "submissions": results,
                    "submission_count": len(results),
                    "unique_genes": len(set(r["gene_symbol"] for r in results)),
                },
                "metadata": {
                    "source": "GenCC (Gene Curation Coalition)",
                    "disease": disease,
                },
            }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to download GenCC data: {str(e)}",
            }
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_classifications(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get summary of all gene-disease validity classification levels.

        Returns classification levels with counts and descriptions.
        Optionally filter by submitter organization.

        Args:
            arguments: Dict containing:
                - submitter: Optional filter by submitting organization name
        """
        submitter_filter = arguments.get("submitter", "").strip()
        gene_symbol = arguments.get("gene_symbol", "").strip().upper()
        disease_filter = arguments.get("disease", "").strip().lower()

        try:
            conditions, values = ["1"], []
            if gene_symbol:
                conditions.append(_GENE_IS)
                values += [gene_symbol] * 2
            if disease_filter:
                condition, wanted = _disease_is(disease_filter)
                conditions.append(condition)
                values += wanted
            if submitter_filter:
                conditions.append("instr(submitter_lower, ?)")
                values.append(submitter_filter.lower())

            where = " AND ".join(conditions)
            classification_counts: Dict[str, int] = {}
            submitter_counts: Dict[str, int] = {}
            with _TABLE.open() as table:
                for cls, sub, rows in table.select(
                    "classification, submitter, count(*)",
                    where,
                    values,
                    "GROUP BY classification, submitter ORDER BY min(id)",
                ):
                    classification_counts[cls] = (
                        classification_counts.get(cls, 0) + rows
                    )
                    submitter_counts[sub] = submitter_counts.get(sub, 0) + rows
                genes, diseases = (
                    next(table.select(f"count(DISTINCT {column})", where, values))[0]
                    for column in ("gene", "disease")
                )

            # Build ordered classification summary
            classifications = []
            for cls_name in sorted(
                classification_counts.keys(),
                key=lambda x: CLASSIFICATION_ORDER.get(x, 99),
            ):
                classifications.append(
                    {
                        "classification": cls_name,
                        "count": classification_counts[cls_name],
                        "rank": CLASSIFICATION_ORDER.get(cls_name, 99),
                    }
                )

            # Top submitters
            top_submitters = sorted(submitter_counts.items(), key=lambda x: -x[1])[:20]

            return {
                "status": "success",
                "data": {
                    "classifications": classifications,
                    "total_submissions": sum(classification_counts.values()),
                    "unique_genes": genes,
                    "unique_diseases": diseases,
                    "top_submitters": [
                        {"name": s[0], "count": s[1]} for s in top_submitters
                    ],
                },
                "metadata": {
                    "source": "GenCC (Gene Curation Coalition)",
                    "note": "Classifications follow ClinGen gene-disease validity framework",
                },
            }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to download GenCC data: {str(e)}",
            }
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}
