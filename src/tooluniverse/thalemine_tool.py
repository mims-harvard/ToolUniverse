# thalemine_tool.py
"""
ThaleMine (TAIR / Araport) tools for ToolUniverse.

ThaleMine (https://bar.utoronto.ca/thalemine) is the InterMine data
warehouse for Arabidopsis thaliana, built on TAIR/Araport curation and
hosted by the BAR (a Global Core Biodata Resource). Unlike the BAR
``/api`` endpoints already wrapped in ToolUniverse (bar_tool.py), which
return only gene position, strand, aliases and the protein-family
annotation line, ThaleMine's InterMine web service exposes TAIR's
hand-curated gene knowledge: the curator summary of gene function and
the curated literature attached to each locus.

This wraps the public, unauthenticated InterMine query service with two
read operations:

  - "get_gene"              : TAIR-curated gene record (symbol, full
                              name, curator summary, aliases, location)
  - "get_gene_publications" : curated publications for a gene (PMID,
                              title, year, first author, journal)

API: https://bar.utoronto.ca/thalemine/service
No authentication required.
"""

from typing import Any, Dict, List, Optional, Tuple
from xml.sax.saxutils import quoteattr

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

THALEMINE_SERVICE_URL = "https://bar.utoronto.ca/thalemine/service"
_USER_AGENT = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"

# view path -> friendly key, in the order columns are requested/returned.
_GENE_VIEW = [
    ("Gene.primaryIdentifier", "locus"),
    ("Gene.symbol", "symbol"),
    ("Gene.name", "name"),
    ("Gene.briefDescription", "brief_description"),
    ("Gene.tairShortDescription", "tair_short_description"),
    ("Gene.tairCuratorSummary", "tair_curator_summary"),
    ("Gene.tairComputationalDescription", "tair_computational_description"),
    ("Gene.tairAliases", "tair_aliases"),
    ("Gene.chromosome.primaryIdentifier", "chromosome"),
    ("Gene.chromosomeLocation.start", "start"),
    ("Gene.chromosomeLocation.end", "end"),
    ("Gene.chromosomeLocation.strand", "strand"),
    ("Gene.organism.name", "organism"),
]

_PUBLICATION_VIEW = [
    ("Gene.publications.pubMedId", "pubmed_id"),
    ("Gene.publications.title", "title"),
    ("Gene.publications.year", "year"),
    ("Gene.publications.firstAuthor", "first_author"),
    ("Gene.publications.journal", "journal"),
]


def _build_query(
    view: List[Tuple[str, str]],
    gene: str,
    organism: str,
    sort_order: Optional[str] = None,
) -> str:
    """Build an InterMine PathQuery XML string.

    The gene is matched with a LOOKUP constraint, so a locus id
    (AT4G18960), a symbol (AG) or a synonym all resolve, scoped to the
    requested organism via LOOKUP's extraValue.
    """
    view_attr = quoteattr(" ".join(path for path, _ in view))
    gene_attr = quoteattr(gene)
    org_attr = quoteattr(organism)
    sort_attr = f" sortOrder={quoteattr(sort_order)}" if sort_order else ""
    return (
        f'<query model="genomic" view={view_attr}{sort_attr}>'
        f'<constraint path="Gene" op="LOOKUP" value={gene_attr} '
        f"extraValue={org_attr}/>"
        f"</query>"
    )


def _thalemine_query(
    query_xml: str, size: int, timeout: int
) -> Tuple[Optional[List[List[Any]]], Optional[Dict[str, Any]]]:
    """Run an InterMine query, returning (rows, error_envelope).

    Exactly one of the two is non-None. The error envelope is the
    standard {"status": "error", ...} dict so callers never raise.
    """
    params = {
        "query": query_xml,
        "format": "json",
        "size": str(size),
        "start": "0",
    }
    try:
        resp = requests.get(
            f"{THALEMINE_SERVICE_URL}/query/results",
            params=params,
            headers={"User-Agent": _USER_AGENT},
            timeout=timeout,
        )
    except requests.exceptions.Timeout:
        return None, {
            "status": "error",
            "error": f"ThaleMine request timed out after {timeout}s",
        }
    except requests.exceptions.RequestException as e:
        return None, {"status": "error", "error": f"ThaleMine request failed: {e}"}

    try:
        resp.raise_for_status()
    except requests.exceptions.HTTPError:
        return None, {
            "status": "error",
            "error": f"ThaleMine returned HTTP {resp.status_code}",
        }

    try:
        payload = resp.json()
    except ValueError:
        return None, {
            "status": "error",
            "error": "ThaleMine returned a non-JSON response.",
        }

    if not payload.get("wasSuccessful", True):
        return None, {
            "status": "error",
            "error": payload.get("error")
            or "ThaleMine reported an unsuccessful query.",
        }

    return payload.get("results", []) or [], None


def _row_to_dict(view: List[Tuple[str, str]], row: List[Any]) -> Dict[str, Any]:
    """Map a positional InterMine result row onto the view's friendly keys."""
    return {key: row[i] if i < len(row) else None for i, (_, key) in enumerate(view)}


@register_tool("ThaleMineTool")
class ThaleMineTool(BaseTool):
    """
    Tool for querying ThaleMine (the Arabidopsis InterMine at the BAR),
    dispatched by fields.operation:

      - "get_gene"              : TAIR-curated gene record
      - "get_gene_publications" : curated publications for a gene

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "get_gene")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self.operation == "get_gene":
            return self._get_gene(arguments)
        if self.operation == "get_gene_publications":
            return self._get_gene_publications(arguments)
        return {"status": "error", "error": f"Unknown operation: {self.operation}"}

    def _get_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene = (arguments.get("gene") or "").strip()
        if not gene:
            return {
                "status": "error",
                "error": "gene is required, e.g. 'AT4G18960' or 'AG'.",
            }
        organism = (arguments.get("organism") or "A. thaliana").strip()

        query_xml = _build_query(_GENE_VIEW, gene, organism)
        rows, err = _thalemine_query(query_xml, size=25, timeout=self.timeout)
        if err is not None:
            return err

        genes = [_row_to_dict(_GENE_VIEW, row) for row in rows]
        if not genes:
            return {
                "status": "error",
                "error": f"No ThaleMine gene found for '{gene}' in organism '{organism}'.",
            }

        return {
            "status": "success",
            "data": genes,
            "metadata": {
                "gene": gene,
                "organism": organism,
                "match_count": len(genes),
                "source": "ThaleMine (bar.utoronto.ca/thalemine)",
            },
        }

    def _get_gene_publications(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene = (arguments.get("gene") or "").strip()
        if not gene:
            return {
                "status": "error",
                "error": "gene is required, e.g. 'AT4G18960' or 'AG'.",
            }
        organism = (arguments.get("organism") or "A. thaliana").strip()
        limit = arguments.get("limit")
        if limit is None:
            limit = 50
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "limit must be an integer between 1 and 200.",
            }
        if limit < 1 or limit > 200:
            return {"status": "error", "error": "limit must be between 1 and 200."}

        query_xml = _build_query(
            _PUBLICATION_VIEW,
            gene,
            organism,
            sort_order="Gene.publications.year desc",
        )
        rows, err = _thalemine_query(query_xml, size=limit, timeout=self.timeout)
        if err is not None:
            return err

        publications = [_row_to_dict(_PUBLICATION_VIEW, row) for row in rows]
        return {
            "status": "success",
            "data": publications,
            "metadata": {
                "gene": gene,
                "organism": organism,
                "publication_count": len(publications),
                "source": "ThaleMine (bar.utoronto.ca/thalemine)",
            },
        }
