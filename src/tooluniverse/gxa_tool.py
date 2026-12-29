# gxa_tool.py
"""
EBI Gene Expression Atlas (GxA) API tool for ToolUniverse.

Provides access to the Expression Atlas API, which hosts baseline and
differential gene expression data across species, tissues, and experimental
conditions. Contains 4,500+ experiments covering hundreds of species.

API: https://www.ebi.ac.uk/gxa/
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .expression_atlas_tool import SERVER_ERROR, ATTEMPTS
from .http_utils import get_through_server_errors
from .species_forms import SCIENTIFIC, species_params


GXA_BASE_URL = "https://www.ebi.ac.uk/gxa/json"

# EBI's edge returns HTTP 403 to the default python-requests User-Agent.
# A browser-like User-Agent is required for programmatic JSON access.
_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def _column(col: dict) -> dict:
    """One assay group: the condition, and which factor it varies.

    `factor_value` alone names the condition but not which factor it varies:
    E-MTAB-2836's g1 is "adipose tissue" under `organism part`, with
    `developmental stage`, `organism` and `sex` held fixed (FACTOR vs
    SAMPLE in contrastPropertyType). Without the properties a caller cannot
    tell the varied factor from the held-fixed sample annotation.
    """
    summary = col.get("assayGroupSummary") or {}
    return {
        "assay_group_id": col.get("assayGroupId"),
        "factor_value": col.get("factorValue"),
        "ontology_term_id": col.get("factorValueOntologyTermId"),
        "replicates": summary.get("replicates"),
        "properties": [
            {
                "property_name": prop.get("propertyName"),
                "value": prop.get("testValue"),
                "property_type": prop.get("contrastPropertyType"),
            }
            for prop in (summary.get("properties") or [])
        ],
    }


class GxATool(BaseTool):
    """
    Tool for EBI Gene Expression Atlas API providing access to baseline
    and differential gene expression experiments across tissues and conditions.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "list_experiments")

    @species_params(species=SCIENTIFIC)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the GxA API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Expression Atlas API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Expression Atlas API",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            if code == 404:
                return {
                    "status": "error",
                    "error": f"Experiment not found: {arguments.get('experiment_accession', '')}",
                }
            if isinstance(code, int) and code >= 500:
                return {
                    "status": "error",
                    "error": SERVER_ERROR.format(code=code, tries=ATTEMPTS),
                    "error_details": {
                        "type": "UpstreamServerError",
                        "http_status": code,
                        "retriable": True,
                    },
                }
            return {
                "status": "error",
                "error": f"Expression Atlas API HTTP error: {code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Expression Atlas: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "list_experiments":
            return self._list_experiments(arguments)
        elif self.endpoint == "get_experiment_expression":
            return self._get_experiment_expression(arguments)
        elif self.endpoint == "get_experiment_info":
            return self._get_experiment_info(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _list_experiments(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List/search gene expression experiments."""
        species = arguments.get("species", "")
        experiment_type = arguments.get("experiment_type", "")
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

        url = f"{GXA_BASE_URL}/experiments"
        params = {}
        if species:
            params["species"] = species

        response = get_through_server_errors(
            requests.get,
            url, params=params, timeout=self.timeout, headers=_HEADERS
        )
        response.raise_for_status()
        data = response.json()

        experiments = data.get("experiments", [])

        # Filter by species (API param may not work, so filter client-side)
        if species:
            species_lower = species.lower()
            experiments = [
                e
                for e in experiments
                if species_lower in str(e.get("species", "")).lower()
            ]

        # Filter by type if specified
        if experiment_type:
            et_lower = experiment_type.lower()
            experiments = [
                e
                for e in experiments
                if et_lower in e.get("rawExperimentType", "").lower()
            ]

        # Limit results
        total = len(experiments)
        experiments = experiments[offset : offset + limit]

        results = []
        for exp in experiments:
            results.append(
                {
                    "accession": exp.get("experimentAccession"),
                    "description": exp.get("experimentDescription"),
                    "species": exp.get("species"),
                    # animals / plants / fungi / protists, on all 4562
                    # experiments. A cross-kingdom atlas that answers only
                    # the species name makes "are there plant experiments"
                    # a question about 1026 rows the caller cannot see.
                    "kingdom": exp.get("kingdom"),
                    "experiment_type": exp.get("rawExperimentType"),
                    "technology_type": exp.get("technologyType"),
                    "number_of_assays": exp.get("numberOfAssays"),
                    "experimental_factors": exp.get("experimentalFactors"),
                    "load_date": exp.get("loadDate"),
                    "last_update": exp.get("lastUpdate"),
                }
            )

        return {
            "status": "success",
            "data": {
                "total_experiments": total,
                "returned": len(results),
                "offset": offset,
                "limit": limit,
                "has_more": offset + len(results) < total,
                "next_offset": (
                    offset + len(results) if offset + len(results) < total else None
                ),
                "experiments": results,
            },
            "metadata": {
                "source": "EBI Gene Expression Atlas",
                "species_filter": species or "all",
                "type_filter": experiment_type or "all",
            },
        }

    def _get_experiment_expression(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get gene expression data for a specific experiment."""
        accession = arguments.get("experiment_accession", "")
        if not accession:
            return {
                "status": "error",
                "error": "experiment_accession is required (e.g., 'E-MTAB-2836')",
            }

        gene_id = arguments.get("gene_id", "")
        limit = max(1, min(int(arguments.get("limit", 50)), 500))
        offset = max(0, int(arguments.get("offset", 0)))

        url = f"{GXA_BASE_URL}/experiments/{accession}"
        # Feature-69A-003: the GxA /experiments/{accession} endpoint does NOT support
        # geneId filtering — the parameter is silently ignored. Apply client-side filter.
        response = get_through_server_errors(
            requests.get, url, timeout=self.timeout, headers=_HEADERS
        )
        response.raise_for_status()
        data = response.json()

        # Extract experiment metadata
        exp_info = data.get("experiment", {})

        # Extract column headers (tissues/conditions)
        column_headers = data.get("columnHeaders", [])
        columns = []
        for col in column_headers:
            columns.append(_column(col))

        # Build tissue name lookup by position
        tissue_names = [
            col.get("factorValue", f"condition_{i}")
            for i, col in enumerate(column_headers)
        ]

        # Extract gene expression profiles (apply gene_id filter client-side)
        profiles = data.get("profiles", {})
        raw_rows = profiles.get("rows", [])

        # Feature-69A-004: the upstream endpoint only ever returns a small,
        # arbitrary default sample of the experiment's genes (confirmed live:
        # E-MTAB-2836 has searchResultTotal=9570 but only ~29 rows are ever
        # returned, regardless of any geneQuery/geneId parameter we send).
        # Disclose that sample size vs. the true total so `total_gene_profiles`
        # (which reflects only what we searched) is never mistaken for the
        # experiment's actual gene count.
        profiles_returned_by_upstream = len(raw_rows)
        try:
            # Upstream sometimes serializes this as a numeric string.
            profiles_available_upstream = int(
                profiles.get("searchResultTotal", profiles_returned_by_upstream)
            )
        except (TypeError, ValueError):
            profiles_available_upstream = profiles_returned_by_upstream

        # Apply client-side gene_id filter (API ignores geneId parameter)
        rows = raw_rows
        coverage_warning = None
        if gene_id:
            gene_id_upper = gene_id.upper()
            rows = [r for r in raw_rows if self._gene_id_matches(r, gene_id_upper)]
            if not rows:
                coverage_warning = (
                    "The upstream Expression Atlas endpoint returned only a default "
                    f"sample of {profiles_returned_by_upstream} of "
                    f"{profiles_available_upstream} genes in this experiment, and it "
                    "ignores every gene-filter parameter we can send it (verified "
                    f"directly against the API). The requested gene '{gene_id}' was "
                    "not present in that sample. An empty result here is NOT evidence "
                    "that the gene is unexpressed or absent from the experiment -- it "
                    "only means the requested gene fell outside the small sample the "
                    "upstream API happened to return."
                )

        total_gene_profiles = len(rows)
        page_rows = rows[offset : offset + limit]
        gene_profiles = []
        for row in page_rows:
            expressions = []
            row_exprs = row.get("expressions", [])
            for i, expr in enumerate(row_exprs):
                val = expr.get("value")
                if val is not None and val != "N/A":
                    tissue = (
                        tissue_names[i] if i < len(tissue_names) else f"condition_{i}"
                    )
                    expressions.append(
                        {
                            "tissue": tissue,
                            "value": val,
                        }
                    )
            if expressions:
                gene_profiles.append(
                    {
                        "gene_id": row.get("id"),
                        "gene_name": row.get("name"),
                        # A bare 381.0 is not an expression level. Upstream
                        # answers `expressionUnit` per row -- "tpms" for
                        # E-MTAB-2836 -- and without it the number cannot be
                        # compared to anything, including the other rows of
                        # this same response when an experiment mixes units.
                        "expression_unit": row.get("expressionUnit"),
                        "expressions": expressions,
                    }
                )

        return {
            "status": "success",
            "data": {
                "experiment_accession": accession,
                "experiment_description": exp_info.get("description", ""),
                "columns": columns,
                "total_gene_profiles": total_gene_profiles,
                "offset": offset,
                "limit": limit,
                "returned": len(gene_profiles),
                "rows_scanned": len(page_rows),
                "has_more": offset + len(page_rows) < total_gene_profiles,
                "next_offset": (
                    offset + len(page_rows)
                    if offset + len(page_rows) < total_gene_profiles
                    else None
                ),
                "gene_profiles": gene_profiles,
                "expression_units": sorted(
                    {
                        profile["expression_unit"]
                        for profile in gene_profiles
                        if profile.get("expression_unit")
                    }
                ),
                "profiles_returned_by_upstream": profiles_returned_by_upstream,
                "profiles_available_upstream": profiles_available_upstream,
                "coverage_warning": coverage_warning,
            },
            "metadata": {
                "source": "EBI Gene Expression Atlas",
                "experiment": accession,
                "gene_filter": gene_id or "all",
            },
        }

    def _get_experiment_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get experiment metadata and factor information."""
        accession = arguments.get("experiment_accession", "")
        if not accession:
            return {
                "status": "error",
                "error": "experiment_accession is required (e.g., 'E-MTAB-2836')",
            }

        url = f"{GXA_BASE_URL}/experiments/{accession}"
        response = get_through_server_errors(
            requests.get, url, timeout=self.timeout, headers=_HEADERS
        )
        response.raise_for_status()
        data = response.json()

        exp = data.get("experiment", {})
        config = data.get("config", {})

        # Get column groupings for understanding experimental design
        groupings = data.get("columnGroupings", [])

        # Get anatomogram info if available
        anatomogram = data.get("anatomogram", {})

        return {
            "status": "success",
            "data": {
                "accession": exp.get("accession", accession),
                "description": exp.get("description"),
                "species": anatomogram.get("species") if anatomogram else None,
                "total_genes": len(data.get("profiles", {}).get("rows", [])),
                "total_conditions": len(data.get("columnHeaders", [])),
                # This tool's own description promises "factor information",
                # and it reported the conditions as a count: 29 for
                # E-MTAB-2836, with columnGroupings empty. The conditions
                # and the factor each varies were in the same reply, read by
                # the sibling expression handler and dropped here.
                "conditions": [_column(col) for col in data.get("columnHeaders", [])],
                "column_groupings": groupings,
                "config": {
                    "disclaimer": config.get("disclaimer"),
                    "resources": config.get("resources"),
                },
            },
            "metadata": {
                "source": "EBI Gene Expression Atlas",
                "experiment": accession,
            },
        }

    @staticmethod
    def _gene_id_matches(row: dict, gene_id_upper: str) -> bool:
        """Check if a row matches the gene_id, handling versioned Ensembl IDs."""
        row_id = str(row.get("id", "")).upper()
        row_name = str(row.get("name", "")).upper()
        if row_id == gene_id_upper or row_name == gene_id_upper:
            return True
        # Handle versioned Ensembl IDs: ENSG00000142192.15 matches ENSG00000142192
        if gene_id_upper.startswith("ENS") and "." in row_id:
            return row_id.split(".")[0] == gene_id_upper
        if row_id.startswith("ENS") and "." not in gene_id_upper:
            return row_id.split(".")[0] == gene_id_upper
        return False
