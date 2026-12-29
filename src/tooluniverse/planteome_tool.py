# planteome_tool.py
"""
Planteome tools for ToolUniverse -- plant ontologies and gene annotations.

Planteome (planteome.org), a Global Core Biodata Resource with no prior
ToolUniverse coverage, hosts the Plant Ontology, Plant Trait Ontology,
Plant Stress Ontology, and crop-specific ontologies (e.g. banana,
soybean), plus a GOlr-style search index of gene-to-ontology-term
annotations across plant species. This is distinct from ToolUniverse's
generic GO tools (OLS/QuickGO): Planteome indexes plant-specific trait
and structure ontologies those don't carry, and its annotation search
resolves a specific plant gene (e.g. an Arabidopsis AGI locus code) to
every ontology term it has been annotated with, across GO, PO, TO, and
crop ontologies together.

API: https://browser.planteome.org/api (documented at
planteome.org/web_services)
No authentication required.

The two search endpoints answer with at most 10 rows, report no result total
and take no paging parameter, so `limit` is capped at 10 and every answer says
in `metadata` whether the rows are the whole result set.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

PLANTEOME_API_URL = "https://browser.planteome.org/api"

# Planteome's /api/search/* endpoints answer with exactly 10 rows and nothing
# else: they expose no result total and accept no paging parameter. Measured
# 2026-12-28 against /api/search/ontology and /api/search/annotation -- rows,
# start, limit, size, page, offset, count, n, fl and sort are all ignored (the
# response's own `arguments` echo keeps only `q` and `fq`), and every query,
# broad or narrow, comes back with at most 10 hits. So a caller's `limit` can
# only ever cut those 10 further, never reach past them, and a full page of 10
# may be a cut result set that the service gives no way to measure or continue.
PLANTEOME_SEARCH_MAX_ROWS = 10

_SEARCH_CUT_NOTE = (
    "Planteome's /api/search endpoint returns at most "
    f"{PLANTEOME_SEARCH_MAX_ROWS} rows per query, exposes no result total and "
    "accepts no paging parameter, so this result set may be incomplete and the "
    "remainder cannot be fetched. Narrow the query to surface other matches."
)

# The fields that make up an ontology term. Besides the label, definition
# (`description`), synonyms and obsolete flag, a term lookup carries its
# provenance and identity: `definition_xref` is the citation(s) behind the
# definition (e.g. ['GOC:mtg_plant'] for GO:0009555 -- a definition a reader
# can check vs one they cannot), `alternate_id` is the secondary/merged
# accessions the term absorbed (GO:0009555 absorbed GO:0009564, GO:0048231, so
# a lookup of either lands here), `idspace` is the ontology the accession
# belongs to (GO/PO/TO) and `subset` is the slim/subset membership (e.g.
# ['Gymnosperms', 'Angiosperm'] on PO terms). The rest of a Planteome Solr
# document is `*_closure*`, `*_searchable` and `*_graph_json` ancestor
# expansions that restate the term's own hierarchy and are left out on purpose.
_TERM_FIELDS = (
    "id",
    "annotation_class_label",
    "description",
    "definition_xref",
    "alternate_id",
    "idspace",
    "subset",
    "source",
    "is_obsolete",
    "synonym",
)

# Planteome's annotation index is Solr, so most of a document is ancestor
# expansions (`*_closure*`) that restate the term's own hierarchy and are left
# out on purpose. These are the fields that are not: `assigned_by` is the
# source database the tool's description promises alongside the evidence types,
# `taxon` is the NCBITaxon id behind `taxon_label`, `evidence` and
# `evidence_label` are the ECO term behind the three-letter code, and
# `evidence_with` is what an IEA was actually inferred from -- InterPro:IPR001388
# for VAMP711, which is the difference between a computed annotation a reader
# can check and one they cannot.
_ANNOTATION_FIELDS = (
    "bioentity",
    "bioentity_label",
    "bioentity_name",
    "synonym",
    "annotation_class",
    "annotation_class_label",
    "aspect",
    "taxon",
    "taxon_label",
    "evidence_type",
    "evidence",
    "evidence_label",
    "evidence_with",
    "assigned_by",
    "source",
    "date",
    "reference",
)


def _planteome_get(path: str, params: Dict[str, Any], timeout: int):
    """GET a Planteome endpoint, returning (payload, error_envelope)."""
    try:
        resp = requests.get(
            f"{PLANTEOME_API_URL}{path}", params=params, timeout=timeout
        )
    except requests.exceptions.Timeout:
        return None, {
            "status": "error",
            "error": f"Planteome request timed out after {timeout}s",
        }
    except requests.exceptions.RequestException as e:
        return None, {"status": "error", "error": f"Planteome request failed: {e}"}
    resp.raise_for_status()
    try:
        payload = resp.json()
    except ValueError:
        return None, {
            "status": "error",
            "error": "Planteome returned a non-JSON response.",
        }
    return payload, None


def _summarize(hit: Dict[str, Any], fields) -> Dict[str, Any]:
    return {f: hit.get(f) for f in fields}


@register_tool("PlanteomeTool")
class PlanteomeTool(BaseTool):
    """
    Tool for querying Planteome, dispatched by fields.operation:
      - "search_terms"       : keyword search over plant ontology terms
      - "get_term"            : a single ontology term by its accession ID
      - "search_annotations"  : gene/bioentity to ontology-term annotations

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "search_terms")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        if self.operation == "search_terms":
            return self._search_terms(arguments)
        if self.operation == "get_term":
            return self._get_term(arguments)
        if self.operation == "search_annotations":
            return self._search_annotations(arguments)
        return {"status": "error", "error": f"Unknown operation: {self.operation}"}

    def _limit(
        self, arguments: Dict[str, Any], default: int = PLANTEOME_SEARCH_MAX_ROWS
    ) -> int:
        try:
            return max(
                1,
                min(int(arguments.get("limit") or default), PLANTEOME_SEARCH_MAX_ROWS),
            )
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _search_metadata(
        query: str,
        hits: List[Dict[str, Any]],
        limit: int,
        arguments: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Report what the caller got and what the service would not give.

        The endpoint hands back at most ``PLANTEOME_SEARCH_MAX_ROWS`` rows with
        no total, so a full page means "there may be more and you cannot ask
        for them", and a short page is the whole result set. A `limit` above
        that cap was clamped, which `limit_requested` makes visible.
        """
        received = len(hits)
        capped_by_service = received >= PLANTEOME_SEARCH_MAX_ROWS
        metadata = {
            "query": query,
            "returned": min(received, limit),
            "limit": limit,
            "service_max_rows": PLANTEOME_SEARCH_MAX_ROWS,
            "total_results": None,
            "truncated_by_limit": received > limit,
            "result_set_complete": not capped_by_service and received <= limit,
            "source": "Planteome (planteome.org)",
        }
        requested = arguments.get("limit")
        if isinstance(requested, int) and not isinstance(requested, bool):
            if requested != limit:
                metadata["limit_requested"] = requested
        if not metadata["result_set_complete"]:
            metadata["note"] = _SEARCH_CUT_NOTE
        return metadata

    def _search_terms(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query is required, e.g. 'pollen development'.",
            }

        payload, err = _planteome_get("/search/ontology", {"q": query}, self.timeout)
        if err is not None:
            return err

        hits = payload.get("data") or []
        limit = self._limit(arguments)
        return {
            "status": "success",
            "data": [_summarize(h, _TERM_FIELDS) for h in hits[:limit]],
            "metadata": self._search_metadata(query, hits, limit, arguments),
        }

    def _get_term(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        term_id = (arguments.get("term_id") or "").strip()
        if not term_id:
            return {
                "status": "error",
                "error": "term_id is required, e.g. 'GO:0009555' or 'PO:0025281'.",
            }

        payload, err = _planteome_get(
            "/entity/terms", {"entity": term_id}, self.timeout
        )
        if err is not None:
            return err

        if payload.get("status") != "success" or not payload.get("data"):
            return {
                "status": "error",
                "error": f"No Planteome ontology term found for '{term_id}'.",
            }

        hits = (
            payload["data"]
            if isinstance(payload["data"], list)
            else list(payload["data"].values())
        )
        if not hits:
            return {
                "status": "error",
                "error": f"No Planteome ontology term found for '{term_id}'.",
            }

        return {
            "status": "success",
            "data": _summarize(hits[0], _TERM_FIELDS),
            "metadata": {"term_id": term_id, "source": "Planteome (planteome.org)"},
        }

    def _search_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = (arguments.get("query") or "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query is required, e.g. a gene id like 'AT4G32150'.",
            }

        payload, err = _planteome_get("/search/annotation", {"q": query}, self.timeout)
        if err is not None:
            return err

        hits = payload.get("data") or []
        limit = self._limit(arguments)
        return {
            "status": "success",
            "data": [_summarize(h, _ANNOTATION_FIELDS) for h in hits[:limit]],
            "metadata": self._search_metadata(query, hits, limit, arguments),
        }
