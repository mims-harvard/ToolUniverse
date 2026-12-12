# pharos_tool.py
"""
Pharos/TCRD (Target Central Resource Database) API tool for ToolUniverse.

Pharos is the NIH Illuminating the Druggable Genome (IDG) portal providing
comprehensive information about understudied proteins and drug targets.

Key features:
- Target Development Level (TDL): Tclin, Tchem, Tbio, Tdark classification
- Druggability assessments for the human proteome
- Integration of 80+ data sources

API Documentation: https://pharos.nih.gov/api
GraphQL Endpoint: https://pharos-api.ncats.io/graphql
"""

import requests
from typing import Dict, Any, List, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool

# Base URL for Pharos GraphQL API
PHAROS_GRAPHQL_URL = "https://pharos-api.ncats.io/graphql"


def _apply_top(targets, top, count):
    """Return (targets truncated to ``top``, note or None).

    Pharos' GraphQL API currently ignores ``top`` and ``skip`` and answers every
    ``targets`` query with a fixed page of 10, so a larger ``top`` cannot be
    honoured (checked live: top 2/5/50 and skip 0/3/10 all returned the same 10).
    Truncating covers a smaller ``top``; the note covers the shortfall.
    """
    shown = list(targets)[: max(1, int(top))]
    note = None
    if len(shown) < min(int(top), count or 0):
        note = (
            f"Pharos returned {len(shown)} of {count} matching targets: its API "
            "currently ignores top/skip and returns at most 10 per request. Narrow "
            "the query (search term, disease or Target Development Level) to reach "
            "the others."
        )
    return shown, note


# How many associated diseases / ligands a single-target lookup samples. The
# full totals always travel alongside as diseaseCounts / ligandCounts, so this
# only bounds response size, never the reported counts.
_TARGET_DETAIL_TOP = 10


@register_tool("PharosTool")
class PharosTool(BaseTool):
    """
    Tool for querying Pharos/TCRD GraphQL API.

    Pharos provides drug target information including:
    - Target Development Level (Tdark, Tbio, Tchem, Tclin)
    - Druggability assessments
    - Protein family classifications
    - Disease associations
    - Ligand/drug information

    No authentication required. Free for academic/research use.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)  # Longer timeout for Pharos
        self.operation = tool_config.get("fields", {}).get("operation", "get_target")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Pharos API call."""
        operation = self.operation

        if operation == "get_target":
            return self._get_target(arguments)
        elif operation == "search_targets":
            return self._search_targets(arguments)
        elif operation == "get_tdl_summary":
            return self._get_tdl_summary(arguments)
        elif operation == "get_disease_targets":
            return self._get_disease_targets(arguments)
        elif operation == "get_target_ligands":
            return self._get_target_ligands(arguments)
        elif operation == "get_ligand_targets":
            return self._get_ligand_targets(arguments)
        elif operation == "get_target_expression":
            return self._get_target_expression(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _execute_graphql(
        self, query: str, variables: Optional[Dict] = None
    ) -> Dict[str, Any]:
        """Execute a GraphQL query against Pharos API."""
        try:
            payload = {"query": query}
            if variables:
                payload["variables"] = variables

            response = requests.post(
                PHAROS_GRAPHQL_URL,
                json=payload,
                headers={"Content-Type": "application/json"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            result = response.json()

            if "errors" in result:
                return {
                    "status": "error",
                    "error": result["errors"][0].get("message", "GraphQL error"),
                    "errors": result["errors"],
                }

            return {"status": "success", "data": result.get("data", {})}
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Pharos API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Pharos API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    @staticmethod
    def _pagination_args(arguments: Dict[str, Any], default_top: int, maximum: int):
        """Validate Pharos' native zero-based ``skip`` / ``top`` window."""
        top = arguments.get("top", default_top)
        skip = arguments.get("skip", 0)
        if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= maximum:
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": f"top must be an integer between 1 and {maximum}",
                },
            )
        if isinstance(skip, bool) or not isinstance(skip, int) or skip < 0:
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": "skip must be a non-negative integer",
                },
            )
        return top, skip, None

    @staticmethod
    def _add_offset_metadata(
        result: Dict[str, Any], returned: int, total: Any, skip: int, top: int
    ) -> None:
        total_is_exact = isinstance(total, int) and not isinstance(total, bool)
        has_more = bool(total_is_exact and returned and skip + returned < total)
        result["metadata"] = {
            "returned": returned,
            "total_results": total if total_is_exact else None,
            "total_results_is_exact": total_is_exact,
            "skip": skip,
            "top": top,
            "has_more": has_more,
            "next_skip": skip + returned if has_more else None,
            "truncated": skip > 0 or has_more,
            "result_set_complete": bool(
                total_is_exact and skip == 0 and returned == total
            ),
            "pagination_scope": "pharos_graphql_skip_top",
        }

    @staticmethod
    def _ranked_window_metadata(
        result: Dict[str, Any], raw_returned: int, returned: int, total: Any, top: int
    ) -> None:
        total_is_exact = isinstance(total, int) and not isinstance(total, bool)
        accessible = min(total, raw_returned) if total_is_exact else raw_returned
        upstream_truncated = bool(total_is_exact and accessible < total)
        result["metadata"] = {
            "returned": returned,
            "requested_top": top,
            "total_results": total if total_is_exact else None,
            "total_results_is_exact": total_is_exact,
            "accessible_results": accessible,
            "upstream_truncated": upstream_truncated,
            "top_n_truncated": returned < accessible,
            "pagination_supported": False,
            "has_more": False,
            "next_skip": None,
            "result_set_complete": bool(
                total_is_exact and returned == total and not upstream_truncated
            ),
            "pagination_scope": "pharos_fixed_ranked_window",
            "warning": (
                "Pharos exposes top/skip in GraphQL introspection but currently ignores both for targets and returns the same first 10 ranked records. Narrow the query or apply a facet filter to reach records outside accessible_results."
                if upstream_truncated
                else (
                    "Increase top up to 10 to retrieve all accessible matches."
                    if returned < accessible
                    else None
                )
            ),
        }

    def _get_target(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get detailed target information by gene symbol or UniProt ID.

        Returns TDL classification (Pharos' druggability assessment), protein
        family, disease associations, and ligand/drug counts plus a sample of
        the target's ligands.
        """
        q, label = self._resolve_target_q(arguments)
        if q is None:
            return {"status": "error", "error": label}

        # Field names verified against the live schema by introspecting the
        # Pharos GraphQL "Target" type (diseaseCounts/diseases: IntProp/Disease,
        # ligandCounts/ligands: IntProp/Ligand; diseases and ligands both take a
        # "top" argument) and by running this exact selection for FOLH1.
        query = """
        query GetTarget($q: ITarget!, $top: Int!) {
            target(q: $q) {
                name
                sym
                uniprot
                tdl
                fam
                novelty
                description
                publicationCount
                diseaseCounts { name value }
                diseases(top: $top) { name associationCount mondoID }
                ligandCounts { name value }
                ligands(top: $top) { ligid name isdrug }
            }
        }
        """
        result = self._execute_graphql(query, {"q": q, "top": _TARGET_DETAIL_TOP})

        if result["status"] == "success":
            target = result["data"].get("target")
            if not target:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"No target found for {label}",
                }
            # diseaseCounts/ligandCounts are whole-target totals; the diseases and
            # ligands lists are only the top _TARGET_DETAIL_TOP entries, so say so
            # rather than letting a caller read the sample as the full set.
            target["disease_count"] = len(target.get("diseaseCounts") or [])
            target["ligands_note"] = (
                f"'diseases' and 'ligands' list at most {_TARGET_DETAIL_TOP} "
                "entries; 'diseaseCounts'/'ligandCounts' give the full totals. "
                "Use Pharos_get_target_ligands for ligand bioactivity values."
            )
            result["data"] = target

        return result

    def _search_targets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search targets by query string.

        Returns targets matching the search term with TDL classification.
        """
        query_term = arguments.get("query")
        top = arguments.get("top", 10)
        if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= 10:
            return {
                "status": "error",
                "error": "top must be an integer between 1 and 10",
            }
        tdl = arguments.get("tdl")

        if not query_term:
            return {"status": "error", "error": "query parameter is required"}

        # Simple term-based search. Pharos' IFilter input has no direct
        # "tdl" scalar field -- TDL filtering is expressed through its
        # generic facets mechanism instead (confirmed live via GraphQL
        # introspection: IFilter.facets: [IFilterFacet], and the "Target
        # Development Level" facet on the targets query returns exactly
        # Tclin/Tchem/Tbio/Tdark). Passing tdl straight into the filter
        # object (or ignoring it, as before) both silently fail to filter.
        query = """
        query SearchTargets($term: String!, $top: Int!, $facets: [IFilterFacet!]) {
            targets(filter: {term: $term, facets: $facets}, top: $top) {
                count
                targets {
                    name
                    sym
                    uniprot
                    tdl
                    fam
                    novelty
                    description
                }
            }
        }
        """

        facets = (
            [{"facet": "Target Development Level", "values": [tdl]}] if tdl else None
        )
        variables = {
            "term": query_term,
            "top": 10,
            "facets": facets,
        }

        result = self._execute_graphql(query, variables)

        if result["status"] == "success":
            targets_data = result["data"].get("targets", {})
            raw_targets = targets_data.get("targets", [])
            if not isinstance(raw_targets, list):
                raw_targets = []
            shown, note = _apply_top(raw_targets, top, targets_data.get("count", 0))
            result["data"] = {"count": targets_data.get("count", 0), "targets": shown}
            if note:
                result["data"]["note"] = note
            self._ranked_window_metadata(
                result,
                len(raw_targets),
                len(result["data"]["targets"]),
                result["data"]["count"],
                top,
            )

        return result

    def _get_tdl_summary(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get Target Development Level summary statistics.

        Returns counts of targets at each TDL level:
        - Tclin: Targets with approved drugs
        - Tchem: Targets with small molecule activities
        - Tbio: Targets with biological annotations
        - Tdark: Understudied targets with minimal information
        """
        # An unfiltered targets query's own facet breakdown gives exact,
        # whole-proteome TDL counts in a single request (confirmed live:
        # {Tbio: 12303, Tdark: 5501, Tchem: 1904, Tclin: 704}). Pharos'
        # IFilter has no way to request only the "Target Development
        # Level" facet, so a minimal top:1 targets query is used purely to
        # reach its facets field -- the single returned target itself is
        # discarded.
        query = """
        query {
            dbVersion
            targets(top: 1) {
                facets {
                    facet
                    values { name value }
                }
            }
        }
        """

        result = self._execute_graphql(query)

        if result["status"] == "success":
            counts = {"Tclin": 0, "Tchem": 0, "Tbio": 0, "Tdark": 0}
            facets = result["data"].get("targets", {}).get("facets", [])
            for facet in facets:
                if facet.get("facet") == "Target Development Level":
                    for v in facet.get("values", []):
                        if v.get("name") in counts:
                            counts[v["name"]] = v.get("value", 0)
                    break

            result["data"] = {
                "tdl_levels": ["Tclin", "Tchem", "Tbio", "Tdark"],
                "description": {
                    "Tclin": "Targets with approved drugs",
                    "Tchem": "Targets with small molecule activities (IC50 < 30nM)",
                    "Tbio": "Targets with GO annotations, OMIM phenotypes, or publications",
                    "Tdark": "Understudied targets with minimal information",
                },
                "counts": counts,
                "total_targets": sum(counts.values()),
                "db_version": result["data"].get("dbVersion"),
            }

        return result

    def _get_disease_targets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get targets associated with a disease.

        Returns targets with TDL classification for drug discovery prioritization.
        """
        disease = arguments.get("disease")
        top = arguments.get("top", 10)
        if isinstance(top, bool) or not isinstance(top, int) or not 1 <= top <= 10:
            return {
                "status": "error",
                "error": "top must be an integer between 1 and 10",
            }
        tdl = arguments.get("tdl")

        if not disease:
            return {"status": "error", "error": "disease parameter is required"}

        # Use associatedDisease filter
        query = """
        query GetDiseaseTargets($disease: String!, $top: Int!, $facets: [IFilterFacet!]) {
            targets(filter: {associatedDisease: $disease, facets: $facets}, top: $top) {
                count
                targets {
                    name
                    sym
                    uniprot
                    tdl
                    fam
                    novelty
                }
            }
        }
        """

        facets = (
            [{"facet": "Target Development Level", "values": [tdl]}] if tdl else None
        )
        variables = {
            "disease": disease,
            "top": 10,
            "facets": facets,
        }

        result = self._execute_graphql(query, variables)

        if result["status"] == "success":
            targets_data = result["data"].get("targets", {})
            raw_targets = targets_data.get("targets", [])
            if not isinstance(raw_targets, list):
                raw_targets = []
            shown, note = _apply_top(raw_targets, top, targets_data.get("count", 0))
            result["data"] = {
                "disease": disease,
                "count": targets_data.get("count", 0),
                "targets": shown,
            }
            if note:
                result["data"]["note"] = note
            self._ranked_window_metadata(
                result,
                len(raw_targets),
                len(result["data"]["targets"]),
                result["data"]["count"],
                top,
            )

        return result

    def _resolve_target_q(self, arguments: Dict[str, Any]):
        """Build the ITarget input filter ({sym} or {uniprot}) from arguments.

        Returns (q_dict, label) on success or (None, error_message) when neither
        a gene symbol nor a UniProt accession is provided.
        """
        gene = arguments.get("gene") or arguments.get("sym")
        uniprot = arguments.get("uniprot")
        if uniprot:
            return {"uniprot": uniprot}, f"UniProt {uniprot}"
        if gene:
            return {"sym": gene}, f"gene {gene}"
        return None, "Either 'gene' or 'uniprot' parameter is required"

    def _get_target_ligands(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get per-target ligand/drug bioactivities for a drug target.

        Returns ligandCounts (total ligand and drug counts) plus the top
        ligands with their synonyms and bioactivities (type IC50/Ki/EC50,
        value, and mechanism of action).
        """
        q, label = self._resolve_target_q(arguments)
        if q is None:
            return {"status": "error", "error": label}

        top, skip, page_error = self._pagination_args(arguments, 3, 50)
        if page_error:
            return page_error

        # Fix-SF: each LigandActivity carries its literature provenance
        # (``reference`` citation string and ``pubs.pmid``) and these were
        # never requested, so every measured bioactivity came back with no way
        # to trace it (verified live for EGFR: e.g. staurosporine Kd references
        # Nat. Biotechnol. 2011, pmid 22037378). ``ligid`` is added so a ligand
        # here can be fed to Pharos_get_ligand_targets.
        query = """
        query TargetLigands($q: ITarget!, $top: Int!, $skip: Int!) {
            target(q: $q) {
                sym
                tdl
                fam
                ligandCounts { name value }
                ligands(top: $top, skip: $skip) {
                    ligid
                    name
                    isdrug
                    synonyms { name value }
                    activities { type moa value reference pubs { pmid } }
                }
            }
        }
        """
        result = self._execute_graphql(query, {"q": q, "top": top, "skip": skip})

        if result["status"] == "success":
            target = result["data"].get("target")
            if not target:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"No target found for {label}",
                }
            result["data"] = target
            ligand_total = next(
                (
                    item.get("value")
                    for item in target.get("ligandCounts", [])
                    if isinstance(item, dict) and item.get("name") == "ligand"
                ),
                None,
            )
            self._add_offset_metadata(
                result,
                len(target.get("ligands") or []),
                ligand_total,
                skip,
                top,
            )

        return result

    def _get_ligand_targets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get all protein targets for a drug/ligand (reverse polypharmacology).

        Returns the ligand's targetCount plus every recorded activity with its
        target (sym, tdl, fam), activity type, value, and mechanism of action.
        """
        ligid = (
            arguments.get("ligid") or arguments.get("ligand") or arguments.get("name")
        )
        if not ligid:
            return {
                "status": "error",
                "error": "ligid parameter is required (ligand name or Pharos ligand ID)",
            }

        # Fix-SF: each recorded activity carries its literature provenance
        # (``reference`` citation string and ``pubs.pmid``), dropped by the
        # original selection; without it a bioactivity value cannot be cited.
        query = """
        query LigandTargets($ligid: String!) {
            ligand(ligid: $ligid) {
                name
                isdrug
                smiles
                targetCount
                activities {
                    target { sym tdl fam }
                    type
                    value
                    moa
                    reference
                    pubs { pmid }
                }
            }
        }
        """
        result = self._execute_graphql(query, {"ligid": ligid})

        if result["status"] == "success":
            ligand = result["data"].get("ligand")
            if not ligand:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"No ligand found for '{ligid}'",
                }
            result["data"] = ligand

        return result

    def _get_target_expression(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get GTEx baseline tissue expression (per-tissue TPM) for a target.

        Returns one record per GTEx tissue with tissue name, TPM value, and
        gender stratification (when available).
        """
        q, label = self._resolve_target_q(arguments)
        if q is None:
            return {"status": "error", "error": label}

        query = """
        query TargetExpression($q: ITarget!) {
            target(q: $q) {
                sym
                gtex { tissue tpm gender }
            }
        }
        """
        result = self._execute_graphql(query, {"q": q})

        if result["status"] == "success":
            target = result["data"].get("target")
            if not target:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"No target found for {label}",
                }
            result["data"] = {
                "sym": target.get("sym"),
                "count": len(target.get("gtex") or []),
                "gtex": target.get("gtex") or [],
            }

        return result
