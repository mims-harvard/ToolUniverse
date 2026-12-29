# scxa_tool.py
"""
Single Cell Expression Atlas (SCXA) REST API tool for ToolUniverse.

EBI's Single Cell Expression Atlas provides curated single-cell RNA-seq
experiments with cell type annotations, marker genes, and expression data
across 380+ experiments from multiple species.

API: https://www.ebi.ac.uk/gxa/sc/json/
No authentication required.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .http_utils import get_through_server_errors
from .species_forms import SCIENTIFIC, species_params
from .tool_registry import register_tool

SCXA_BASE_URL = "https://www.ebi.ac.uk/gxa/sc/json"

# EBI's edge returns HTTP 403 to the default python-requests User-Agent.
# A browser-like User-Agent is required for programmatic JSON access.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


@register_tool("SCExpressionAtlasTool")
class SCExpressionAtlasTool(BaseTool):
    """
    Tool for querying EBI Single Cell Expression Atlas.

    Supports listing single-cell RNA-seq experiments with metadata
    (species, cell counts, technology, factors) and searching for
    experiments where a gene is expressed at single-cell resolution.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "list_experiments"
        )

    @species_params(species=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the SCXA API call."""
        try:
            if self.operation == "list_experiments":
                return self._list_experiments(arguments)
            elif self.operation == "search_gene":
                return self._search_gene(arguments)
            elif self.operation == "cluster_marker_genes":
                return self._cluster_marker_genes(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"SCXA API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to SCXA API. Check network.",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error querying SCXA: {str(e)}",
            }

    def _list_experiments(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List all single-cell RNA-seq experiments with optional filtering."""
        url = f"{SCXA_BASE_URL}/experiments"
        response = get_through_server_errors(
            requests.get, url, timeout=self.timeout, headers=_HEADERS
        )
        response.raise_for_status()
        raw = response.json()

        experiments = raw.get("experiments", [])

        species_filter = arguments.get("species")
        if species_filter:
            species_lower = species_filter.lower()
            experiments = [
                e for e in experiments if species_lower in e.get("species", "").lower()
            ]

        keyword = arguments.get("keyword")
        if keyword:
            kw_lower = keyword.lower()
            experiments = [
                e
                for e in experiments
                if kw_lower in e.get("experimentDescription", "").lower()
                or kw_lower in " ".join(e.get("experimentalFactors", [])).lower()
            ]

        total = len(experiments)
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 100
        ):
            return {
                "status": "error",
                "error": "limit must be an integer from 1 to 100",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        experiments = experiments[offset : offset + limit]

        results = []
        for exp in experiments:
            results.append(
                {
                    "accession": exp.get("experimentAccession"),
                    "description": exp.get("experimentDescription"),
                    "species": exp.get("species"),
                    "technology": exp.get("technologyType"),
                    "num_cells": exp.get("numberOfAssays"),
                    "experimental_factors": exp.get("experimentalFactors"),
                    "experiment_type": exp.get("rawExperimentType"),
                    "last_updated": exp.get("lastUpdate"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "total_matching": total,
                "returned": len(results),
                "offset": offset,
                "limit": limit,
                "has_more": offset + len(results) < total,
                "next_offset": (
                    offset + len(results) if offset + len(results) < total else None
                ),
                "source": "EBI Single Cell Expression Atlas",
            },
        }

    def _cluster_marker_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get computed marker genes per cell cluster (or per cell type).

        marker_type:

        - "clusters" (default): top marker genes per cell cluster at clustering
          resolution k. Requires `k`. Route: /marker-genes/clusters?k={k}
        - "cell_types": marker genes per inferred cell type for an organism part.
          Requires `organism_part`. Route: /marker-genes/cell-types?organismPart=...
        """
        accession = arguments.get("experiment_accession", "")
        if not accession:
            return {
                "status": "error",
                "error": "experiment_accession is required (e.g., 'E-MTAB-5061'). "
                "Use SCXA_list_experiments to find accessions.",
            }

        marker_type = arguments.get("marker_type", "clusters")

        if marker_type == "cell_types":
            organism_part = arguments.get("organism_part")
            if not organism_part:
                return {
                    "status": "error",
                    "error": "organism_part is required for marker_type='cell_types' "
                    "(e.g., 'pancreas', 'lung').",
                }
            url = f"{SCXA_BASE_URL}/experiments/{accession}/marker-genes/cell-types"
            params = {"organismPart": organism_part}
        else:
            k = arguments.get("k")
            if k is None:
                return {
                    "status": "error",
                    "error": "k (clustering resolution / number of clusters) is "
                    "required for marker_type='clusters' (e.g., 8).",
                }
            url = f"{SCXA_BASE_URL}/experiments/{accession}/marker-genes/clusters"
            params = {"k": k}

        response = get_through_server_errors(
            requests.get,
            url, params=params, timeout=self.timeout, headers=_HEADERS
        )
        response.raise_for_status()
        raw = response.json()

        # The cell-types route returns a dict {"error": ...} when a required
        # param is missing; the clusters route returns a flat list of rows.
        if isinstance(raw, dict) and "error" in raw:
            return {
                "status": "error",
                "error": f"SCXA marker-genes error: {raw.get('error')}",
            }

        rows = raw if isinstance(raw, list) else []
        total = len(rows)
        limit = arguments.get("limit")
        offset = arguments.get("offset", 0)
        if limit is not None and (
            isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0
        ):
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        rows = rows[offset:] if limit is None else rows[offset : offset + limit]

        markers = [
            {
                "gene_name": r.get("geneName"),
                "cell_group_value": r.get("cellGroupValue"),
                "cell_group_value_where_marker": r.get("cellGroupValueWhereMarker"),
                "value": r.get("value"),
                "p_value": r.get("pValue"),
                "expression_unit": r.get("expressionUnit"),
            }
            for r in rows
        ]

        return {
            "status": "success",
            "data": markers,
            "metadata": {
                "source": "EBI Single Cell Expression Atlas",
                "experiment_accession": accession,
                "marker_type": marker_type,
                "k": arguments.get("k") if marker_type != "cell_types" else None,
                "organism_part": arguments.get("organism_part")
                if marker_type == "cell_types"
                else None,
                "num_markers": total,
                "returned": len(markers),
                "offset": offset,
                "limit": limit,
                "has_more": offset + len(markers) < total,
                "next_offset": (
                    offset + len(markers) if offset + len(markers) < total else None
                ),
            },
        }

    def _search_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for SC experiments where a gene is expressed."""
        gene = arguments.get("gene", "")
        if not gene:
            return {
                "status": "error",
                "error": "gene parameter is required (symbol like TP53 or Ensembl ID like ENSG00000141510)",
            }

        params = {}
        if gene.startswith("ENSG") or gene.startswith("ENSMUS"):
            params["ensgene"] = gene
        else:
            params["symbol"] = gene

        species = arguments.get("species")
        if species:
            params["species"] = species

        url = f"{SCXA_BASE_URL}/search"
        response = get_through_server_errors(
            requests.get,
            url, params=params, timeout=self.timeout, headers=_HEADERS
        )
        response.raise_for_status()
        raw = response.json()

        matching_gene_id = raw.get("matchingGeneId", "")

        # `reason` is how /json/search says it did not run the search: for
        # every gene tried on 2026-12-27 -- TP53, ACTB, CD19 and the Ensembl
        # id ENSG00000141510, with and without `species` -- it answered
        # {"results": [], "reason": "Gene unknown"} with HTTP 200, while
        # /json/experiments listed experiments normally. Dropping `reason` and
        # reporting an empty list as a success said "no single-cell experiment
        # expresses this gene", which is not what the service said.
        reason = str(raw.get("reason") or "").strip()
        if reason and not raw.get("results"):
            return {
                "status": "error",
                "error": (
                    f"EBI Single Cell Expression Atlas answered '{reason}' for "
                    f"'{gene}' instead of searching. It answered the same for "
                    "every gene tried on 2026-12-27, including TP53, ACTB, CD19 "
                    "and ENSG00000141510, so this is its gene search not "
                    "answering rather than evidence about this gene. Its "
                    "experiment list still answers: use SCXA_list_experiments, "
                    "then SCXA_get_cluster_marker_genes for an experiment's "
                    "marker genes, or the bulk Expression Atlas tools."
                ),
                "gene_query": gene,
                "upstream_reason": reason,
            }

        results = []
        for r in raw.get("results", []):
            elem = r.get("element", {})
            # The /search element names the experimental factors `factors`
            # (e.g. ["injury"]); the earlier read of `experimentalFactors`
            # (the key used by /experiments) is absent here, so every search
            # hit reported experimental_factors: null. `type` carries the
            # experiment type ("Single-cell RNA-Seq mRNA baseline"), and `url`
            # points at the gene's page in that experiment. The /search
            # endpoint does not carry technologyType; the sequencing platform
            # is available from SCXA_list_experiments.
            results.append(
                {
                    "accession": elem.get("experimentAccession"),
                    "description": elem.get("experimentDescription"),
                    "species": elem.get("species"),
                    "num_cells": elem.get("numberOfAssays"),
                    "technology": elem.get("technologyType"),
                    "experiment_type": elem.get("type"),
                    "experimental_factors": elem.get("factors"),
                    "url": elem.get("url"),
                    "pubmed_ids": elem.get("pubMedIds"),
                    "dois": elem.get("dois"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "gene_query": gene,
                "matching_gene_id": matching_gene_id,
                "total_experiments": len(results),
                "source": "EBI Single Cell Expression Atlas",
            },
        }
