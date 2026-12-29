"""
ClinGen Database REST API Tool

This tool provides access to ClinGen (Clinical Genome Resource) data including:
- Gene-Disease Validity curations
- Dosage Sensitivity curations
- Clinical Actionability curations
- Variant Pathogenicity data

ClinGen is a NIH-funded resource providing authoritative information on
gene-disease relationships for use in clinical genomics.
"""

import requests
import csv
import io
import re
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List, Optional
from .base_tool import BaseTool
from .clingen_ar_tool import canonical_allele_id
from .tool_registry import register_tool
from .http_utils import upstream_reason_suffix

# Base URLs for ClinGen APIs
CLINGEN_BASE_URL = "https://search.clinicalgenome.org"
ACTIONABILITY_ADULT_URL = "https://actionability.clinicalgenome.org/ac/Adult/api"
ACTIONABILITY_PEDIATRIC_URL = (
    "https://actionability.clinicalgenome.org/ac/Pediatric/api"
)
EREPO_BASE_URL = "https://erepo.clinicalgenome.org/evrepo/api"
ALLELE_REGISTRY_URL = "https://reg.genome.network/allele"

# CAid and ClinVar VariationID lookups use `summary/classifications` with exact
# matching instead of `classifications` (confirmed live):
#   * `classifications` stores an empty `caid` on some records, so `caid=`
#     misses them -- CA015543 (APC c.847C>T, Pathogenic) returned nothing
#   * its `caid` and `variationId` filters match on substring:
#     `variationId=804` returned 57 records, `caid=CA11913` two unrelated ones
#   * it can lag the current document version: CA16020878 is Likely
#     Pathogenic in v2.0.0 but Uncertain Significance there
# The summary endpoint answers a query with no match with HTTP 404. A few
# records carry no CAid in either endpoint; a CAid with no match is retried by
# the allele's ClinVar VariationIDs from the ClinGen Allele Registry.
_SUMMARY_COLUMN = {"caid": "caId", "variationId": "cvId"}

# Confirmed live against the Evidence Repository's `classifications` endpoint:
#   * `gene`, `caid`, `hgvs` and `variationId` are real server-side filters
#   * `variant` is not a parameter at all -- it is accepted and ignored, so the
#     request degrades to an unfiltered listing of the whole repository. A
#     deliberately bogus `variant=ZZZNOTAVARIANT` returned the same first rows
#     as sending no filter whatsoever.
#   * the response carries no total, and an unspecified `matchLimit` pages at 25
# Those two facts together understated PAH by 32x -- `total: 25` reported for a
# gene with 817 curated classifications -- and reported curated variants as
# absent, because the old client-side narrowing ran over an arbitrary 25-row
# page: CAID CA16020993 (PAH c.1315+1G>T) is row 401 of PAH's 817, so it was
# answered "No variant classifications found ... Not all genes have active
# VCEPs" when in fact the Phenylketonuria VCEP had classified it.
#
# The largest single gene is RUNX1 at 1,648 rows and the entire repository is
# 13,084 rows, so this cap covers any gene-scoped query outright.
_EREPO_MATCH_LIMIT = 5000

# `data` stays capped so a listing cannot return tens of MB; `total` reports the
# real count beside it and the gap is now disclosed rather than left to be
# inferred from counting rows.
_MAX_PUBLISHED = 100


def _published(
    rows: List[Dict[str, Any]],
    narrow_hint: str,
    total_is_capped: bool = False,
    limit: int = _MAX_PUBLISHED,
    offset: int = 0,
) -> Dict[str, Any]:
    """Publish one `limit`/`offset` page of `rows` and state it beside the total.

    Every listing in this module pages `data` for payload size while reporting
    the full `total` next to it. Undisclosed, that reads as a total which
    disagrees with the rows printed beside it: ClinGen_get_gene_validity
    published `total: 3659` directly above exactly 100 rows, on a tool whose
    own description promises a "comprehensive list".

    `truncated` / `truncation_note` follow the repo-wide disclosure convention
    (see cbioportal_tool._truncation_fields and clinvar_tool.
    _truncation_disclosure) so a caller reading truncation generically does not
    need a spelling unique to this module. `total_is_capped` marks the case
    where the upstream request itself filled `_EREPO_MATCH_LIMIT`, which makes
    `total` a lower bound rather than a count. `has_more` / `next_offset` say
    how to fetch the rest.
    """
    published = rows[offset : offset + limit]
    next_offset = offset + len(published)
    has_more = next_offset < len(rows)
    result: Dict[str, Any] = {
        "data": published,
        "total": len(rows),
        "returned": len(published),
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }
    span = (
        f"rows {offset + 1}-{next_offset}"
        if published
        else f"no rows at offset {offset}"
    )
    more = f" Pass offset={next_offset} for the next page." if has_more else ""
    if total_is_capped:
        result["truncated"] = True
        result["truncation_note"] = (
            f"The query filled the {_EREPO_MATCH_LIMIT}-row request cap, so "
            f"`total` is a lower bound rather than the true count, and `data` "
            f"carries {span} ({len(published)} rows).{more} {narrow_hint}"
        )
    elif len(published) < len(rows):
        result["truncated"] = True
        result["truncation_note"] = (
            f"`total` is the full count for this query; `data` carries {span} "
            f"({len(published)} rows).{more} {narrow_hint}"
        )
    else:
        result["truncated"] = False
    return result


def _clean(value: Any) -> Optional[str]:
    """Normalise a filter argument to a non-blank string, or None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _variant_query_param(variant: Any) -> tuple:
    """Map a variant identifier onto the erepo parameter that filters on it.

    Returns an (endpoint parameter name, value) pair. `hgvs` is the fallback
    because it matches protein-change strings as well as full HGVS -- confirmed
    live that `hgvs=p.Arg408Trp` resolves to a single classification.
    """
    value = str(variant).strip()
    caid = value.upper().removeprefix("CAR:")
    if re.fullmatch(r"CA\d+", caid):
        return "caid", caid
    if value.isdigit():
        return "variationId", value
    return "hgvs", value


def _not_a_gene_symbol(gene: str) -> Optional[Dict[str, Any]]:
    """Refuse an identifier this file cannot be keyed by, instead of '[]'.

    ClinGen's gene-validity and gene-dosage downloads are CSVs keyed by HGNC
    symbol. There is no coordinate, Ensembl or HGVS index in them, so any
    other kind of identifier filters to nothing -- and `{"status": "success",
    "data": [], "total": 0}` is exactly what a curated gene with no
    classifications would return. Measured 2026-11-12:

        gene="BRCA1"                    -> 2 Definitive curations
        gene="chr17:43044295-43125483"  -> success, [], 0

    Same locus. An agent reading the second concludes the region is
    uncurated. The capability gap is small; the silence is the defect.
    """
    value = gene.strip()
    kind = None
    # `chr`-prefixed only. A bare "X", "M" or "T" is a chromosome name AND a
    # real gene symbol -- T was HGNC's symbol for brachyury before TBXT -- and
    # refusing a real symbol would be the same defect pointed the other way.
    # A bare number is caught below as a number, which no symbol is.
    if re.fullmatch(r"chr[0-9]{1,2}|chr[XYM]|chrMT", value, re.IGNORECASE):
        kind = "a chromosome name"
    elif re.match(r"^(chr)?[0-9XYMT]{1,2}\s*[:\-]\s*[\d,]+", value, re.IGNORECASE):
        kind = "a genomic coordinate or range"
    elif re.fullmatch(r"ENS[A-Z]*[GTP]\d{6,}(\.\d+)?", value, re.IGNORECASE):
        kind = "an Ensembl identifier"
    elif re.match(r"^(NM|NR|NP|NC|NG|XM|XR|XP)_\d+", value, re.IGNORECASE):
        kind = "a RefSeq accession"
    elif re.search(r":[cgnpmr]\.", value, re.IGNORECASE):
        kind = "an HGVS expression"
    elif re.fullmatch(r"(MONDO|OMIM|DOID|HP|MEDGEN)[:_]?\d+", value, re.IGNORECASE):
        kind = "a disease or phenotype identifier"
    elif re.fullmatch(r"\d+", value):
        kind = "a bare number"
    if kind is None:
        return None
    return {
        "status": "error",
        "error": (
            f"`gene` takes an HGNC gene symbol such as BRCA1; {value!r} is "
            f"{kind}. ClinGen's curation files are keyed by symbol and carry "
            "no coordinate, transcript or ontology index, so this cannot be "
            "resolved here -- and an empty result would have been "
            "indistinguishable from a gene that has no curations. Resolve it "
            "to one or more symbols first (Ensembl_get_region_features for a "
            "region, Ensembl_lookup_id or translate-id for an accession) and "
            "call again per symbol."
        ),
        "error_details": {
            "type": "UnsupportedIdentifier",
            "submitted": value,
            "submitted_looks_like": kind,
            "parameter_accepts": "HGNC gene symbol",
            "retriable": False,
            "next_steps": [
                "Ensembl_get_region_features with feature_types='gene' turns a "
                "region into gene symbols",
                "Call this tool once per symbol",
            ],
        },
    }


def _same_gene(label: Any, gene: str) -> bool:
    """Exact HGNC symbol match; the `gene` filter matches on substring
    server-side, so `gene=ATM` also returns GATM classifications."""
    return str(label or "").strip().upper() == gene.upper()


def _gene_listed_in(label: Any, gene: str) -> bool:
    """True when `gene` is one of the symbols a comma-joined field names.

    ClinGen's actionability `geneOrVariant` holds every gene of a panel
    curation, comma-joined ("ATM,CHEK2", "GAMT,GATM,SLC6A8"). That is why the
    filter here was a substring test -- but a substring test over the joined
    string also matches a symbol that merely occurs INSIDE another symbol, and
    confirmed live `ClinGen_search_actionability {"gene": "ATM"}` returned
    pediatric_count 2, the second row being GATM ("Morbidity due to creatine
    biosynthesis deficiency"), and adult_count 5, the fifth being
    GAMT,GATM,SLC6A8 ("Cerebral creatine deficiency syndromes"). The right
    answers are 1 and 4. `_same_gene` above already carries this warning for the
    validity and dosage paths; the actionability paths never got it.

    Split on the separator and compare each symbol exactly, so a panel curation
    still matches on any of its own genes and GATM no longer answers for ATM.
    """
    wanted = str(gene or "").strip().upper()
    if not wanted:
        return False
    return any(
        part.strip().upper() == wanted
        for part in re.split(r"[,;/|]", str(label or ""))
        if part.strip()
    )


# The two classification paths spell the gene column differently: the evidence
# repository's flattened rows carry "HGNC Gene Symbol", the summary endpoint's
# carry "GENE SYMBOL".
_GENE_COLUMNS = ("HGNC Gene Symbol", "GENE SYMBOL", "gene")


def _gene_labels_of(rows: list) -> set:
    """The distinct gene symbols a set of classification rows is about."""
    labels = set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        for column in _GENE_COLUMNS:
            value = str(row.get(column) or "").strip()
            if value:
                labels.add(value)
                break
    return labels


def _is_no_records(response: Any) -> bool:
    """True for the summary endpoint's 404 meaning "no record matched"."""
    try:
        status = response.json().get("status") or {}
    except ValueError:
        return False
    return "no records" in str(status.get("msg", "")).lower()


@register_tool("ClinGenTool")
class ClinGenTool(BaseTool):
    """
    ClinGen Database REST API tool.

    Provides access to ClinGen curated data including gene-disease validity,
    dosage sensitivity, and clinical actionability.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "")
        self.timeout = fields.get("timeout", 60)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to operation handler based on config."""
        operation = self.operation or arguments.get("operation")

        if not operation:
            return {"status": "error", "error": "Missing: operation"}

        operation_map = {
            "get_gene_validity": self._get_gene_validity,
            "search_gene_validity": self._search_gene_validity,
            "get_dosage_sensitivity": self._get_dosage_sensitivity,
            "search_dosage_sensitivity": self._search_dosage_sensitivity,
            "get_actionability_adult": self._get_actionability_adult,
            "get_actionability_pediatric": self._get_actionability_pediatric,
            "search_actionability": self._search_actionability,
            "get_variant_classifications": self._get_variant_classifications,
        }

        handler = operation_map.get(operation)
        if not handler:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

        # Every ClinGen operation that takes `gene` means an HGNC symbol, and
        # every one of them answers anything else with an empty success. One
        # gate here, before any download, rather than six that can drift.
        gene = arguments.get("gene")
        if gene:
            refusal = _not_a_gene_symbol(str(gene))
            if refusal is not None:
                return refusal

        return handler(arguments)

    def _get_gene_validity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get all gene-disease validity curations from ClinGen."""
        try:
            url = f"{CLINGEN_BASE_URL}/kb/gene-validity/download"

            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()

            # Parse CSV response
            curations = self._parse_csv(response.text)

            # Optional filtering by gene
            gene = arguments.get("gene")
            if gene:
                gene_upper = gene.upper()
                # Handle both "GENE SYMBOL" (from CSV) and "Gene Symbol" key formats
                curations = [
                    c
                    for c in curations
                    if c.get("GENE SYMBOL", c.get("Gene Symbol", "")).upper()
                    == gene_upper
                ]

            try:
                limit = max(1, min(int(arguments.get("limit") or 100), 500))
                offset = max(0, int(arguments.get("offset", 0)))
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": "Parameters 'limit' and 'offset' must be integers.",
                }
            page = _published(
                curations,
                "Pass `gene` to narrow to one gene's curations, or use "
                "ClinGen_search_gene_validity, which returns every match.",
                limit=limit,
                offset=offset,
            )
            return {
                "status": "success",
                **page,
                "metadata": {
                    key: page[key]
                    for key in (
                        "total",
                        "returned",
                        "offset",
                        "limit",
                        "has_more",
                        "truncated",
                        "next_offset",
                    )
                },
                "source": "ClinGen Gene-Disease Validity",
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _search_gene_validity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search gene-disease validity curations by gene symbol."""
        gene = arguments.get("gene")
        if not gene:
            return {"status": "error", "error": "Missing required parameter: gene"}

        try:
            url = f"{CLINGEN_BASE_URL}/kb/gene-validity/download"

            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()

            # Parse CSV response
            curations = self._parse_csv(response.text)

            # Filter by gene symbol (case-insensitive, EXACT match -- this
            # column holds a single precise HGNC symbol, not free text, and
            # substring matching silently pulled in unrelated genes whose
            # symbol happens to contain the query, e.g. "OTC" -> "NOTCH1"/
            # "NOTCH2" (confirmed live). Mirrors _get_gene_validity's already-
            # correct exact-match filter above.
            gene_upper = gene.upper()
            matches = [
                c
                for c in curations
                if c.get("GENE SYMBOL", c.get("Gene Symbol", "")).upper() == gene_upper
            ]

            result = {
                "status": "success",
                "data": matches,
                "total": len(matches),
                "gene_searched": gene,
                "curated_genes_in_file": len(
                    {
                        (c.get("GENE SYMBOL") or c.get("Gene Symbol") or "").upper()
                        for c in curations
                    }
                    - {""}
                ),
                "source": "ClinGen Gene-Disease Validity",
            }
            # An empty result has two meanings and they are not the same
            # answer: ClinGen has never curated this symbol, or the symbol is
            # not a symbol. The second is refused above; the first is said
            # here rather than left as a bare zero.
            if not matches:
                result["note"] = (
                    f"{gene} does not appear in ClinGen's gene-validity file, "
                    f"which covers {result['curated_genes_in_file']} genes. "
                    "That is a statement about ClinGen's curation coverage, "
                    "not about the gene: most human genes have no gene-disease "
                    "validity curation. Check the symbol is the current HGNC "
                    "one (an older alias will not match) before concluding "
                    "anything from this."
                )
            return result
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _get_dosage_sensitivity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get all dosage sensitivity curations from ClinGen."""
        include_regions = arguments.get("include_regions", False)

        try:
            if include_regions:
                url = f"{CLINGEN_BASE_URL}/kb/gene-dosage/downloadall"
            else:
                url = f"{CLINGEN_BASE_URL}/kb/gene-dosage/download"

            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()

            # Parse CSV response
            curations = self._parse_csv(response.text)

            # Optional filtering by gene -- EXACT match (case-insensitive):
            # this column holds a single precise HGNC symbol, not free text,
            # and substring matching silently pulled in unrelated genes
            # whose symbol happens to contain the query, e.g. "OTC" ->
            # "NOTCH1"/"NOTCH2" (confirmed live).
            gene = arguments.get("gene")
            if gene:
                gene_upper = gene.upper()
                # Handle both "GENE SYMBOL" and "Gene Symbol" key formats
                curations = [
                    c
                    for c in curations
                    if c.get("GENE SYMBOL", c.get("Gene Symbol", "")).upper()
                    == gene_upper
                ]

            try:
                limit = max(1, min(int(arguments.get("limit") or 100), 500))
                offset = max(0, int(arguments.get("offset", 0)))
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": "Parameters 'limit' and 'offset' must be integers.",
                }
            return {
                "status": "success",
                **_published(
                    curations,
                    "Pass `gene` to narrow to one gene's dosage curations.",
                    limit=limit,
                    offset=offset,
                ),
                "include_regions": include_regions,
                "source": "ClinGen Dosage Sensitivity",
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _search_dosage_sensitivity(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search dosage sensitivity curations by gene symbol."""
        gene = arguments.get("gene")
        if not gene:
            return {"status": "error", "error": "Missing required parameter: gene"}

        try:
            # Use the simpler download endpoint (genes only) for searching
            url = f"{CLINGEN_BASE_URL}/kb/gene-dosage/download"

            response = requests.get(url, timeout=self.timeout)
            response.raise_for_status()

            # Parse CSV response
            curations = self._parse_csv(response.text)

            # Filter by gene symbol (case-insensitive, EXACT match -- this
            # column holds a single precise HGNC symbol, not free text, and
            # substring matching silently pulled in unrelated genes whose
            # symbol happens to contain the query, e.g. "OTC" -> "NOTCH1"/
            # "NOTCH2" (confirmed live).
            # Handle different column name formats from different endpoints
            gene_upper = gene.upper()
            matches = [
                c
                for c in curations
                if c.get(
                    "GENE SYMBOL", c.get("GENE/REGION", c.get("Gene Symbol", ""))
                ).upper()
                == gene_upper
            ]

            return {
                "status": "success",
                "data": matches,
                "total": len(matches),
                "gene_searched": gene,
                "source": "ClinGen Dosage Sensitivity",
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _get_actionability_adult(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get clinical actionability curations for adult context."""
        return self._get_actionability(arguments, "Adult")

    def _get_actionability_pediatric(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get clinical actionability curations for pediatric context."""
        return self._get_actionability(arguments, "Pediatric")

    @staticmethod
    def _actionability_rows_to_dicts(data: Any) -> list:
        """The ?flavor=flat actionability API returns a columnar table --
        {"columns": [...], "rows": [[...], ...]} -- not a list of record
        dicts (confirmed live). Neither older code path recognized this
        shape (isinstance(data, list) is False and there's no "data" key),
        so the gene filter silently matched nothing and the raw un-parsed
        table was returned as-is. Zip columns with each row into dicts.
        """
        if isinstance(data, list):
            return data
        if isinstance(data, dict) and isinstance(data.get("columns"), list):
            columns = data["columns"]
            return [
                dict(zip(columns, row))
                for row in data.get("rows", [])
                if isinstance(row, list)
            ]
        if isinstance(data, dict) and isinstance(data.get("data"), list):
            return data["data"]
        return []

    def _get_actionability(
        self, arguments: Dict[str, Any], context: str
    ) -> Dict[str, Any]:
        """Get clinical actionability curations for a specific context."""
        try:
            base_url = (
                ACTIONABILITY_ADULT_URL
                if context == "Adult"
                else ACTIONABILITY_PEDIATRIC_URL
            )

            # Use flat format for easier parsing
            url = f"{base_url}/summ?flavor=flat"

            headers = {"Accept": "application/json"}
            response = requests.get(url, headers=headers, timeout=self.timeout)
            response.raise_for_status()

            curations = self._actionability_rows_to_dicts(response.json())

            # Optional filtering by gene. geneOrVariant is a comma-joined
            # multi-gene field for panel curations (e.g. "BRCA1,BRCA2"), so
            # match each listed symbol exactly rather than testing the joined
            # string for a substring -- see _gene_listed_in: the substring test
            # answered an ATM query with GATM curations.
            gene = arguments.get("gene")
            if gene:
                curations = [
                    c
                    for c in curations
                    if _gene_listed_in(c.get("geneOrVariant"), gene)
                    or _gene_listed_in(c.get("gene"), gene)
                    or _gene_listed_in(c.get("Gene"), gene)
                ]

            try:
                limit = max(1, min(int(arguments.get("limit") or 100), 500))
                offset = max(0, int(arguments.get("offset", 0)))
            except (TypeError, ValueError):
                return {
                    "status": "error",
                    "error": "Parameters 'limit' and 'offset' must be integers.",
                }
            return {
                "status": "success",
                **_published(
                    curations,
                    "Pass `gene` to narrow to one gene's actionability curations.",
                    limit=limit,
                    offset=offset,
                ),
                "context": context,
                "source": f"ClinGen Clinical Actionability ({context})",
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _fetch_actionability_context(
        self, base_url: str, gene: str
    ) -> List[Dict[str, Any]]:
        """Fetch and gene-filter one actionability context (Adult/Pediatric).
        Raises on failure -- the caller decides how to handle a failed context."""
        url = f"{base_url}/summ?flavor=flat"
        headers = {"Accept": "application/json"}
        response = requests.get(url, headers=headers, timeout=self.timeout)
        response.raise_for_status()

        curations = self._actionability_rows_to_dicts(response.json())

        # Filter by gene. geneOrVariant is a comma-joined multi-gene field
        # for panel curations, so match each listed symbol exactly rather than
        # testing the joined string for a substring (see _gene_listed_in).
        return [
            c
            for c in curations
            if _gene_listed_in(c.get("geneOrVariant"), gene)
            or _gene_listed_in(c.get("gene"), gene)
            or _gene_listed_in(c.get("Gene"), gene)
        ]

    def _search_actionability(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search clinical actionability across both adult and pediatric contexts."""
        gene = arguments.get("gene")
        if not gene:
            return {"status": "error", "error": "Missing required parameter: gene"}

        try:
            # Fix-R53A-1: the Adult and Pediatric actionability endpoints are
            # each independently slow (confirmed live: the Adult endpoint
            # alone took ~124s for a 138KB response -- expensive server-side
            # computation, not a network issue) but are fetched one after
            # the other despite being fully independent requests, so a
            # caller paid the sum of both (up to ~4 minutes, and close to
            # this tool's own 120s per-request timeout budget even for a
            # single context). Fetching them concurrently bounds the wait
            # to the slower of the two instead of the sum of both.
            contexts = [
                ("Adult", ACTIONABILITY_ADULT_URL),
                ("Pediatric", ACTIONABILITY_PEDIATRIC_URL),
            ]
            results = {"Adult": [], "Pediatric": []}
            # Fix-R43-1: a failed context must not read as a genuine zero, so
            # record which ones failed rather than swallowing the exception.
            failures: Dict[str, str] = {}
            with ThreadPoolExecutor(max_workers=len(contexts)) as executor:
                futures = {
                    executor.submit(
                        self._fetch_actionability_context, base_url, gene
                    ): context
                    for context, base_url in contexts
                }
                for future in futures:
                    context = futures[future]
                    try:
                        results[context] = future.result()
                    except Exception as exc:
                        failures[context] = f"{type(exc).__name__}: {exc}"

            response: Dict[str, Any] = {
                "gene_searched": gene,
                "source": "ClinGen Clinical Actionability",
            }
            if failures:
                response["failed_contexts"] = failures
            if len(failures) == len(contexts):
                # Both counts would be a fabricated zero. proteins_api_tool
                # likewise reports error when nothing at all was retrieved.
                response["status"] = "error"
                response["error"] = (
                    f"All ClinGen actionability contexts failed to fetch for "
                    f"{gene}; see failed_contexts. No count can be reported."
                )
                return response

            response.update(
                status="success",
                data=results,
                adult_count=len(results["Adult"]),
                pediatric_count=len(results["Pediatric"]),
            )
            if failures:
                response["note"] = (
                    f"Partial result: {', '.join(sorted(failures))} could not be "
                    "fetched, so its count of 0 means 'not retrieved', not "
                    "'no curation exists'. Retry for a complete answer."
                )
            return response
        except Exception as e:
            return {"status": "error", "error": str(e)}

    @staticmethod
    def _flatten_classification(item: Dict[str, Any]) -> Dict[str, Any]:
        """Map one `classifications` JSON record to the tool's
        declared 7-field return_schema (Variation, ClinVar Variation Id,
        HGNC Gene Symbol, Disease, Mondo Id, Assertion, Expert Panel)."""
        hgvs = item.get("hgvs") or []
        gene = item.get("gene") or {}
        condition = item.get("condition") or {}
        guidelines = item.get("guidelines") or []
        first_guideline = guidelines[0] if guidelines else {}
        agents = first_guideline.get("agents") or []
        first_agent = agents[0] if agents else {}
        return {
            # The last hgvs entry is the gene-and-protein-notation form,
            # e.g. "NM_000277.2(PAH):c.1A>G (p.Met1Val)" -- matches the old
            # TSV "Variation" column's format.
            "Variation": hgvs[-1] if hgvs else None,
            "ClinVar Variation Id": item.get("variationId"),
            "HGNC Gene Symbol": gene.get("label"),
            "Disease": condition.get("label"),
            "Mondo Id": condition.get("@id"),
            "Assertion": (first_guideline.get("outcome") or {}).get("label"),
            "Expert Panel": first_agent.get("affiliation"),
            # WHICH specification was applied. A pathogenicity call under the
            # ENIGMA BRCA1 panel's version 1.0.0 of the ACMG/AMP guidelines is
            # a different claim from one under the generic rules, and the
            # record names the specification, its version and its CSPEC id.
            "Guidelines": [
                {
                    "label": guideline.get("label"),
                    "version": guideline.get("version"),
                    "outcome": (guideline.get("outcome") or {}).get("label"),
                    "cspec_id": guideline.get("cspecId"),
                    "id": guideline.get("@id"),
                    "agents": [
                        {
                            "label": agent.get("label"),
                            "affiliation": agent.get("affiliation"),
                            "id": agent.get("@id"),
                        }
                        for agent in (guideline.get("agents") or [])
                        if isinstance(agent, dict)
                    ],
                }
                for guideline in guidelines
                if isinstance(guideline, dict)
            ],
            # The curator's warnings on this interpretation, dropped whole.
            # One of BRCA1's reads "Gene obtained from curated document aligns
            # with the Allele Registry but not with ClinVar data" -- a stated
            # disagreement with ClinVar about a pathogenicity classification,
            # and the caller saw the classification without it.
            "Warnings": [
                {
                    "id": (warning.get("warningId") or {}).get("value"),
                    "message": (
                        (
                            (
                                (warning.get("warningId") or {}).get("properties") or {}
                            ).get("msg")
                            or {}
                        ).get("value")
                    ),
                }
                for warning in (item.get("warnings") or [])
                if isinstance(warning, dict)
            ],
            "Published Date": item.get("publishedDate"),
            "UUID": item.get("uuid"),
            # The registry refuses the "CAR:CA000387" spelling this endpoint
            # reports ("Canonical allele id must consist of prefix 'CA' or 'PA'
            # and decimal number. Given value: 'CAR:CA000387'."), while the
            # summary path below reports the bare "CA000387" for the same
            # variant. So one variant came back under two identifiers depending
            # on how it was looked up, and only one of them worked in
            # ClinGenAllele_get_allele or ClinGenAR_get_external_records.
            "CAID": canonical_allele_id(item.get("caid")) or None,
            "HGVS": hgvs,
            "Evidence Links": item.get("evidenceLinks") or [],
        }

    @staticmethod
    def _flatten_summary_row(row: Dict[str, Any]) -> Dict[str, Any]:
        """Map one `summary/classifications` row to the same 7 fields, plus the
        criteria, evidence summary, dates and identifiers that flat record
        carries and the compact projection omitted."""
        hgvs = row.get("hgvs") or []
        return {
            "Variation": hgvs[-1] if hgvs else row.get("preferredVarTitle"),
            "ClinVar Variation Id": row.get("cvId"),
            "HGNC Gene Symbol": row.get("gene"),
            "Disease": row.get("condition"),
            "Mondo Id": row.get("mondoId"),
            "Assertion": row.get("classification"),
            "Expert Panel": row.get("ep"),
            "CAID": row.get("caId"),
            "Mode of Inheritance": row.get("moi"),
            "Met Criteria": row.get("metCodes") or [],
            "Unmet Criteria": row.get("unMetCodes") or [],
            "Summary": row.get("summaryDesc"),
            "Approved Date": row.get("approvedDate"),
            "Published Date": row.get("publishedDate"),
            "Document Version": row.get("docVersion"),
            "UUID": row.get("uuid"),
            "HGVS": hgvs,
        }

    def _summary_rows(self, key: str, value: str) -> List[Dict[str, Any]]:
        """Summary rows whose CAid (`caid`) or ClinVar VariationID
        (`variationId`) equals `value` exactly."""
        column = _SUMMARY_COLUMN[key]
        response = requests.get(
            f"{EREPO_BASE_URL}/summary/classifications",
            params={
                "columns": column,
                "values": value,
                "matchTypes": "exact",
                "pgSize": _EREPO_MATCH_LIMIT,
                "pg": 1,
            },
            timeout=self.timeout,
        )
        if response.status_code == 404 and _is_no_records(response):
            return []
        response.raise_for_status()
        rows = response.json().get("data") or []
        return [r for r in rows if str(r.get(column) or "") == value]

    def _clinvar_ids_for_caid(self, caid: str) -> List[str]:
        """ClinVar VariationIDs the ClinGen Allele Registry links to `caid`."""
        response = requests.get(f"{ALLELE_REGISTRY_URL}/{caid}", timeout=self.timeout)
        if response.status_code == 404:
            return []
        response.raise_for_status()
        records = (response.json().get("externalRecords") or {}).get(
            "ClinVarVariations"
        ) or []
        return sorted({str(r["variationId"]) for r in records if r.get("variationId")})

    def _lookup_by_identifier(self, key: str, value: str) -> Dict[str, Any]:
        """Exact CAid / ClinVar VariationID lookup.

        Returns the matching summary rows plus, for a CAid with no direct
        match, the ClinVar VariationIDs tried and any Allele Registry error.
        """
        rows = self._summary_rows(key, value)
        lookup: Dict[str, Any] = {"rows": rows, "clinvar_ids": [], "error": None}
        if rows or key != "caid":
            return lookup
        try:
            lookup["clinvar_ids"] = self._clinvar_ids_for_caid(value)
        except requests.exceptions.RequestException as e:
            lookup["error"] = str(e)
            return lookup
        by_uuid: Dict[Any, Dict[str, Any]] = {}
        for clinvar_id in lookup["clinvar_ids"]:
            for row in self._summary_rows("variationId", clinvar_id):
                by_uuid[row.get("uuid") or id(row)] = row
        lookup["rows"] = list(by_uuid.values())
        return lookup

    @staticmethod
    def _empty_variant_note(
        variant: str, key: str, value: str, gene: Optional[str], lookup: Dict
    ) -> str:
        scope = f" for gene '{gene}'" if gene else ""
        if key == "caid":
            note = (
                f"No ClinGen Evidence Repository classification matches CAid "
                f"'{value}'{scope}."
            )
            if lookup.get("error"):
                note += (
                    " The ClinGen Allele Registry could not be reached "
                    f"({lookup['error']}), so records stored without a CAid "
                    "were not checked; retry, or query by ClinVar VariationID."
                )
            elif lookup.get("clinvar_ids"):
                note += (
                    " Also checked its ClinVar VariationID(s) "
                    f"{', '.join(lookup['clinvar_ids'])} from the ClinGen "
                    "Allele Registry."
                )
        elif key == "variationId":
            note = (
                f"No ClinGen Evidence Repository classification matches ClinVar "
                f"VariationID '{value}'{scope}."
            )
        else:
            note = (
                f"No classification's stored HGVS contains '{variant}'{scope}. "
                "Each record stores one notation, so an equivalent form (another "
                "transcript version, dup vs repeat notation) will not match; try "
                "the CAid or ClinVar VariationID."
            )
        return note + " Use ClinVar_search_variants for ClinVar classifications."

    def _get_variant_classifications(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get variant pathogenicity classifications from ClinGen Evidence Repository.

        classifications/all fetches the *entire* ~22MB, ~10k-row repository
        with no server-side filter and filters client-side -- confirmed live
        this routinely took 2-5+ minutes (and sometimes hung past a 300s
        client timeout) even for a gene with zero curated variants. The
        classifications endpoint (no /all) supports real server-side filtering.
        Calling it with neither gene nor variant set is just as unbounded as
        classifications/all (confirmed live: also hangs past 30s with no
        params), so require at least one.

        A CAid or ClinVar VariationID is matched exactly on the summary
        endpoint (see `_SUMMARY_COLUMN`). `gene` and HGVS / protein-change
        strings are filtered by the `classifications` endpoint, with the gene
        symbol re-checked exactly. See `_variant_query_param` and
        `_EREPO_MATCH_LIMIT` for why the tool must name the parameter the
        endpoint actually implements and must state its own page size.

        Cost of stating the page size: asking for every row is what makes
        `total` a count rather than a page size, and the endpoint reports no
        total of its own, so there is no cheaper way to get it. Measured live,
        gene queries go from 44 KB / 0.8s to 1.5 MB / ~5s (PAH) and 8.1 MB /
        ~15s at the worst case in the repository (RUNX1, 1,648 rows). That sits
        inside this tool's 120s timeout with roughly 8x headroom.
        """
        # Strip before the guard, not after. A whitespace-only `variant` is
        # truthy, so it satisfied "at least one filter" and then resolved to an
        # empty `hgvs=`, sending exactly the unfiltered request this guard
        # exists to prevent -- measured live at a full 120s timeout, with the
        # cost paid upstream as well as here.
        gene = _clean(arguments.get("gene"))
        variant = _clean(arguments.get("variant"))
        if not gene and not variant:
            return {
                "status": "error",
                "error": (
                    "gene or variant parameter is required. The ClinGen "
                    "Evidence Repository's classifications endpoint has no "
                    "working unfiltered listing (an unfiltered request is "
                    "just as unbounded as the bulk classifications/all "
                    "download) -- query by gene and/or variant instead."
                ),
            }
        try:
            try:
                limit = max(1, min(int(arguments.get("limit", _MAX_PUBLISHED)), 500))
            except (TypeError, ValueError):
                limit = _MAX_PUBLISHED
            try:
                offset = max(0, int(arguments.get("offset", 0)))
            except (TypeError, ValueError):
                offset = 0

            variant_key = variant_value = None
            if variant:
                variant_key, variant_value = _variant_query_param(variant)

            lookup: Dict[str, Any] = {}
            if variant_key in _SUMMARY_COLUMN:
                lookup = self._lookup_by_identifier(variant_key, variant_value)
                rows = lookup["rows"]
                if gene:
                    rows = [r for r in rows if _same_gene(r.get("gene"), gene)]
                data = [self._flatten_summary_row(r) for r in rows]
                capped = False
            else:
                params: Dict[str, Any] = {"matchLimit": _EREPO_MATCH_LIMIT}
                if gene:
                    params["gene"] = gene
                if variant_key:
                    params[variant_key] = variant_value

                response = requests.get(
                    f"{EREPO_BASE_URL}/classifications",
                    params=params,
                    timeout=self.timeout,
                )
                response.raise_for_status()
                payload = response.json()
                items = payload.get("variantInterpretations", [])
                capped = len(items) >= _EREPO_MATCH_LIMIT
                if gene:
                    items = [
                        i
                        for i in items
                        if _same_gene((i.get("gene") or {}).get("label"), gene)
                    ]

                # Flattening every row and publishing 100 wastes ~0.6ms at the
                # repository's worst case (RUNX1, 1,648 rows), against a ~15s
                # round trip. Slicing first would make `total` count the slice
                # instead of the query, so the list stays whole.
                data = [self._flatten_classification(item) for item in items]

            result = {
                "status": "success",
                **_published(
                    data,
                    "Pass `variant` (a ClinGen CAID, a ClinVar VariationID or an "
                    "HGVS/protein-change string) to retrieve a specific row.",
                    # No gene can fill the cap -- the largest is RUNX1 at 1,648
                    # -- but `hgvs` matches on substring, so a short fragment
                    # can sweep the repository. Reachable, and `total` would be
                    # a floor rather than a count if it were reached.
                    total_is_capped=capped,
                    limit=limit,
                    offset=offset,
                ),
                "source": "ClinGen Evidence Repository",
            }
            # `hgvs` is the catch-all branch, and the repository matches it as
            # a SUBSTRING across every notation it stores, so a fragment without
            # a reference sequence sweeps other genes. Confirmed live:
            # variant="c.743G>A" returns 2 rows, TP53
            # NM_000546.6(TP53):c.743G>A (p.Arg248Gln) AND AIPL1
            # NM_014336.5(AIPL1):c.809G>A (p.Arg270His), whose record stores
            # NM_001285400.3:c.743G>A among its 34 notations. Both rows are
            # legitimate upstream matches, but the caller asked about one
            # variant and got two different ones, and the only note the tool
            # wrote was for an EMPTY result -- so a non-empty cross-gene sweep
            # said nothing at all.
            if (
                data
                and variant_key == "hgvs"
                and ":" not in str(variant_value)
                and len(_gene_labels_of(data)) > 1
            ):
                result["match_note"] = (
                    f"'{variant_value}' has no reference sequence, and the "
                    "Evidence Repository matches an HGVS string as a substring "
                    "across every notation it stores, so these rows are not all "
                    "the same variant: they span "
                    + ", ".join(sorted(_gene_labels_of(data)))
                    + ". Re-run with the full HGVS (e.g. "
                    f"NM_000546.6:{variant_value}) or a CAID to get one variant."
                )

            if data and lookup.get("clinvar_ids"):
                result["note"] = (
                    f"Matched through ClinVar VariationID(s) "
                    f"{', '.join(lookup['clinvar_ids'])}: the Evidence Repository "
                    f"stores this classification without CAid '{variant_value}'."
                )
            elif not data and variant:
                result["note"] = self._empty_variant_note(
                    variant, variant_key, variant_value, gene, lookup
                )
            elif not data:
                result["note"] = (
                    f"No variant classifications found for gene '{gene}'. "
                    "The ClinGen Evidence Repository only contains variants "
                    "curated by Variant Curation Expert Panels (VCEPs), and "
                    "not all genes have an active VCEP. Try "
                    "ClinGen_get_gene_validity for gene-disease validity or "
                    "ClinVar_search_variants for ClinVar classifications."
                )
            elif not result["data"]:
                result["note"] = (
                    f"Requested offset {offset} is beyond the {len(data)} matching "
                    "variant classifications."
                )
            return result
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"HTTP {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _parse_csv(self, csv_text: str) -> List[Dict[str, Any]]:
        """Parse CSV text into list of dictionaries.

        Handles ClinGen's special CSV format which has metadata headers
        before the actual data rows.
        """
        result = []
        try:
            lines = csv_text.strip().split("\n")

            # Find the header row (contains "GENE SYMBOL" or similar)
            header_idx = None
            for i, line in enumerate(lines):
                if "GENE SYMBOL" in line.upper():
                    header_idx = i
                    break

            if header_idx is None:
                # Fallback - try standard CSV parsing
                reader = csv.DictReader(io.StringIO(csv_text))
                for row in reader:
                    cleaned = {k: v for k, v in row.items() if v and k}
                    if cleaned:
                        result.append(cleaned)
                return result

            # Find where actual data starts (skip separator row after header)
            data_start = header_idx + 1
            if data_start < len(lines) and "+++++" in lines[data_start]:
                data_start += 1

            # Build new CSV content: header + data rows
            header_line = lines[header_idx]
            data_lines = [line for line in lines[data_start:] if "+++++" not in line]
            csv_content = header_line + "\n" + "\n".join(data_lines)

            # Use StringIO to read CSV from string
            reader = csv.DictReader(io.StringIO(csv_content))
            for row in reader:
                # Clean up the row - remove empty values
                cleaned = {}
                for k, v in row.items():
                    if v and k:
                        # Strip whitespace
                        k = k.strip()
                        v = v.strip()
                        if v:
                            cleaned[k] = v
                if cleaned and len(cleaned) > 2:  # Must have meaningful data
                    result.append(cleaned)
        except Exception:
            # Log but don't fail
            pass
        return result
