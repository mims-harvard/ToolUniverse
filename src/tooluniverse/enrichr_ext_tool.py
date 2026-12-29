"""
Extended Enrichr API tools for ToolUniverse.

Enrichr is a comprehensive gene set enrichment analysis tool developed by
the Ma'ayan Lab. These extended tools provide direct access to enrichment
results, library listing, and gene set lookup.

API: https://maayanlab.cloud/Enrichr/
No authentication required.
"""

import requests
from requests.adapters import HTTPAdapter
from typing import Any, Dict, List
from .base_tool import BaseTool
from .bounded_retry import BoundedRetry
from .species_forms import OneOf, species_params
from .tool_registry import register_tool

ENRICHR_BASE = "https://maayanlab.cloud/Enrichr"

# Enrichr runs one instance per organism, all sharing the same API shape.
# The gene set libraries differ, so callers must pick the matching species.
ENRICHR_SPECIES_HOSTS = {
    "human": "https://maayanlab.cloud/Enrichr",
    "mouse": "https://maayanlab.cloud/Enrichr",
    "fly": "https://maayanlab.cloud/FlyEnrichr",
    "worm": "https://maayanlab.cloud/WormEnrichr",
    "yeast": "https://maayanlab.cloud/YeastEnrichr",
    "fish": "https://maayanlab.cloud/FishEnrichr",
}


# Gene sets listed per library unless the caller asks for another number.
GENESETS_PER_LIBRARY = 20


def _base_for(params: Dict[str, Any]) -> str:
    """Resolve the Enrichr instance for the requested species.

    Human and mouse share the main instance; Enrichr distinguishes them by
    library rather than by host.
    """
    species = (params.get("species") or "human").lower()
    return ENRICHR_SPECIES_HOSTS.get(species, ENRICHR_BASE)


def _unknown_library(library: str) -> str:
    """Enrichr answers `{}` for a library it does not have, and `[]` for no hit."""
    return (
        f"Enrichr has no library '{library}' for this organism, so nothing was "
        "tested. Names are case-sensitive and versioned (e.g. 'KEGG_2021_Human'); "
        "Enrichr_list_libraries lists them."
    )


@register_tool("EnrichrExtTool")
class EnrichrExtTool(BaseTool):
    """
    Extended Enrichr tools for gene set enrichment analysis.

    Operations:
    - list_libraries: List all available gene set libraries with statistics
    - enrich: Submit a gene list and get enrichment results for a library
    - get_top_enriched: Submit genes and return top enriched terms across libraries
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout: int = tool_config.get("timeout", 30)
        self.parameter = tool_config.get("parameter", {})
        # Enrichr returns HTTP 429 under load on both addList (POST) and enrich
        # (GET); retry those, including POST, with backoff.
        self.session = requests.Session()
        _retry = BoundedRetry(
            total=3,
            status_forcelist=[429, 500, 502, 503, 504],
            backoff_factor=0.5,
            allowed_methods=frozenset(["GET", "POST"]),
            raise_on_status=False,
        )
        _adapter = HTTPAdapter(max_retries=_retry)
        self.session.mount("https://", _adapter)
        self.session.mount("http://", _adapter)

    @species_params(
        species=OneOf(
            {
                "human": "human",
                "mouse": "mouse",
                "fruit fly": "fly",
                "worm": "worm",
                "yeast": "yeast",
                "zebrafish": "fish",
            }
        )
    )
    def run(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Route to the appropriate operation."""
        operation = params.get("operation", "")
        if not operation:
            operation = self.get_schema_const_operation()
        dispatch = {
            "list_libraries": self._list_libraries,
            "enrich": self._enrich,
            "get_top_enriched": self._get_top_enriched,
            "gene_to_genesets": self._gene_to_genesets,
        }
        handler = dispatch.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}. Valid: {list(dispatch.keys())}",
            }
        return handler(params)

    def _list_libraries(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """List all available Enrichr gene set libraries with statistics."""
        category = params.get("category")
        try:
            resp = self.session.get(
                f"{_base_for(params)}/datasetStatistics",
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            libraries = data.get("statistics", [])
            # datasetStatistics also answers a `categories` list mapping each
            # categoryId to its human-readable name (1 -> "Transcription",
            # 2 -> "Pathways", ...). Returning the bare category_id left the
            # caller an opaque integer with the resolver dropped from the same
            # response; surface the name beside it.
            category_names = {
                c.get("categoryId"): c.get("name")
                for c in data.get("categories", [])
                if isinstance(c, dict)
            }
            total = len(libraries)
            # The parameter is named `category`, every row reports a
            # `category_name`, and the filter looked only at the library's
            # name -- so asking for a category Enrichr itself publishes found
            # nothing: "Diseases/Drugs" returned 0 of its 52 libraries,
            # "Cell Types" 0 of 28, "Ontologies" 0 of 13, and "Pathways" the 9
            # whose name happens to contain the word, not the 33 filed under
            # it. The category name is matched as well as the library name.
            by_name = by_category = 0
            if category:
                cat_lower = category.lower()
                kept = []
                for lib in libraries:
                    in_name = cat_lower in (lib.get("libraryName") or "").lower()
                    in_category = (
                        cat_lower
                        in (category_names.get(lib.get("categoryId")) or "").lower()
                    )
                    if in_name or in_category:
                        kept.append(lib)
                        by_name += bool(in_name)
                        by_category += bool(in_category)
                libraries = kept
            result = []
            for lib in libraries:
                result.append(
                    {
                        "library_name": lib.get("libraryName"),
                        "num_terms": lib.get("numTerms"),
                        "gene_coverage": lib.get("geneCoverage"),
                        "genes_per_term": lib.get("genesPerTerm"),
                        "category_id": lib.get("categoryId"),
                        "category_name": category_names.get(lib.get("categoryId")),
                        # The library's source/download URL -- its provenance.
                        # Enrichr answers it per library and it was dropped.
                        "source_url": lib.get("link") or None,
                    }
                )
            counts: Dict[str, int] = {}
            for lib in data.get("statistics", []):
                name = category_names.get(lib.get("categoryId"))
                if name:
                    counts[name] = counts.get(name, 0) + 1
            metadata: Dict[str, Any] = {
                # Without the total, a filtered answer of 9 libraries reads
                # as the whole of Enrichr.
                "total_libraries": total,
                "returned": len(result),
                "categories": [
                    {"category_name": name, "library_count": counts[name]}
                    for name in sorted(counts)
                ],
            }
            if category:
                metadata["filter"] = {
                    "category": category,
                    "matched_by_library_name": by_name,
                    "matched_by_category_name": by_category,
                    "note": (
                        "The text is matched against both the library name and "
                        "the category name Enrichr files it under; "
                        "'categories' lists every category name and how many "
                        "libraries each holds."
                    ),
                }
            return {"status": "success", "data": result, "metadata": metadata}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}

    def _submit_genes(
        self, gene_list: List[str], base: str = ENRICHR_BASE
    ) -> Dict[str, Any]:
        """Submit a gene list to an Enrichr instance and return its list ID."""
        gene_str = "\n".join(gene_list)
        resp = self.session.post(
            f"{base}/addList",
            files={
                "list": (None, gene_str),
                "description": (None, "ToolUniverse enrichment query"),
            },
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    def _enrich(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Submit gene list and get enrichment results for a specific library."""
        gene_list = params.get("gene_list", [])
        library = params.get("library", "GO_Biological_Process_2023")
        top_n = params.get("top_n", 10)
        if not gene_list:
            return {"status": "error", "error": "gene_list is required."}
        try:
            submit_resp = self._submit_genes(gene_list, _base_for(params))
            user_list_id = submit_resp.get("userListId")
            if not user_list_id:
                return {"status": "error", "error": "Failed to submit gene list."}
            resp = self.session.get(
                f"{_base_for(params)}/enrich",
                params={"userListId": user_list_id, "backgroundType": library},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            if library not in data:
                return {"status": "error", "error": _unknown_library(library)}
            raw_results = data[library]
            enriched = []
            for r in raw_results[:top_n]:
                enriched.append(
                    {
                        "rank": r[0],
                        "term": r[1],
                        "p_value": r[2],
                        "z_score": r[3],
                        "combined_score": r[4],
                        "overlapping_genes": r[5],
                        "adjusted_p_value": r[6],
                        "overlap_count": len(r[5]),
                    }
                )
            return {
                "status": "success",
                "data": {
                    "library": library,
                    "gene_count": len(gene_list),
                    "total_terms": len(raw_results),
                    "enriched_terms": enriched,
                },
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}

    def _get_top_enriched(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Get top enriched terms across multiple libraries."""
        gene_list = params.get("gene_list", [])
        libraries = params.get(
            "libraries",
            [
                "GO_Biological_Process_2023",
                "KEGG_2021_Human",
                "Reactome_2022",
                "WikiPathways_2024_Human",
            ],
        )
        top_n = params.get("top_n", 5)
        if not gene_list:
            return {"status": "error", "error": "gene_list is required."}
        try:
            submit_resp = self._submit_genes(gene_list, _base_for(params))
            user_list_id = submit_resp.get("userListId")
            if not user_list_id:
                return {"status": "error", "error": "Failed to submit gene list."}
            all_results: Dict[str, Any] = {}
            for library in libraries:
                resp = self.session.get(
                    f"{_base_for(params)}/enrich",
                    params={
                        "userListId": user_list_id,
                        "backgroundType": library,
                    },
                    timeout=self.timeout,
                )
                if resp.status_code != 200:
                    all_results[library] = {"error": f"HTTP {resp.status_code}"}
                    continue
                data = resp.json()
                if library not in data:
                    all_results[library] = {"error": _unknown_library(library)}
                    continue
                raw_results = data[library]
                enriched = []
                for r in raw_results[:top_n]:
                    enriched.append(
                        {
                            "term": r[1],
                            "p_value": r[2],
                            "combined_score": r[4],
                            "overlapping_genes": r[5],
                            "adjusted_p_value": r[6],
                        }
                    )
                all_results[library] = {
                    "total_terms": len(raw_results),
                    "top_terms": enriched,
                }
            return {
                "status": "success",
                "data": {
                    "gene_count": len(gene_list),
                    "results_by_library": all_results,
                },
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}

    def _gene_to_genesets(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Reverse lookup: list every Enrichr term/gene-set that contains a gene.

        Uses Enrichr's ``genemap`` endpoint which, given a single gene symbol,
        returns the specific term/gene-set names containing that gene broken
        down across all ~243 Enrichr libraries. This is the inverse of forward
        enrichment: it answers "what known programs/signatures is gene X a
        member of?" without submitting a gene list.
        """
        gene = params.get("gene")
        if not gene or not str(gene).strip():
            return {
                "status": "error",
                "error": "gene is required (a single gene symbol, e.g. 'STAT3').",
            }
        gene = str(gene).strip()
        include_metadata = bool(params.get("include_metadata", False))
        max_terms = params.get("max_terms_per_library")
        try:
            max_terms = int(max_terms)
        except (TypeError, ValueError):
            max_terms = GENESETS_PER_LIBRARY

        query: Dict[str, Any] = {"gene": gene, "json": "true"}
        if include_metadata:
            query["setup"] = "true"
        try:
            resp = self.session.get(
                f"{_base_for(params)}/genemap",
                params=query,
                timeout=self.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {str(e)}"}
        except ValueError as e:
            return {
                "status": "error",
                "error": f"Failed to parse Enrichr response: {str(e)}",
            }

        gene_map = data.get("gene")
        if not isinstance(gene_map, dict):
            return {
                "status": "error",
                "error": (
                    f"No gene-set membership returned for '{gene}'. "
                    "Check the gene symbol (use an official HGNC symbol)."
                ),
            }

        if not gene_map:
            return {
                "status": "error",
                "error": (
                    f"Enrichr has no gene set with '{gene}'. Check the symbol: it "
                    "must be the official one, of the organism in `species`."
                ),
            }

        libraries: Dict[str, Any] = {}
        shortened: Dict[str, int] = {}
        total_terms = 0
        for library, terms in gene_map.items():
            if not isinstance(terms, list):
                continue
            total_terms += len(terms)
            if max_terms > 0:
                libraries[library] = terms[:max_terms]
                if len(terms) > max_terms:
                    shortened[library] = len(terms)
            else:
                libraries[library] = terms

        result: Dict[str, Any] = {
            "gene": gene,
            "num_libraries": len(libraries),
            "total_gene_sets": total_terms,
            "libraries": libraries,
            "truncated": bool(shortened),
        }
        if shortened:
            result["truncated_libraries"] = shortened
            result["note"] = (
                f"Only the first {max_terms} gene sets of each library are listed; "
                "truncated_libraries gives the full number for those cut. "
                "max_terms_per_library=0 returns all (1.2 MB for STAT3)."
            )

        if include_metadata:
            descriptions = data.get("descriptions")
            if isinstance(descriptions, list):
                result["descriptions"] = descriptions
            categories = data.get("categories")
            if categories is not None:
                result["categories"] = categories

        return {"status": "success", "data": result}
