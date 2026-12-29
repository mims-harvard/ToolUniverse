"""
GTEx Portal API V2 Tool

This tool provides access to the GTEx Portal API V2 for querying tissue-specific
gene expression and eQTL data. GTEx provides comprehensive gene expression and regulation
data from 54 non-diseased tissue sites across nearly 1,000 individuals.

Latest release: Adult GTEx V11 (January 2026)
"""

from typing import Any, Dict

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import lift_query_fixed_fields

GTEX_BASE_URL = "https://gtexportal.org/api/v2"

# Four of the seven fields on a median-expression row restate the query rather
# than the measurement: a 54-tissue answer for TP53 said "gtex_v8",
# "ENSG00000141510.16", "TP53" and "TPM" 54 times over, 4,752 of its 10,346
# characters of rows. They are lifted into the envelope only when every row of
# the answer agrees, so a query over several genes or datasets keeps them.
# Constant for every call of this tool: it is asked for one dataset, and it
# reports medians in one unit. Lifted on every answer, a single row included,
# so the row shape is the same whatever the caller passed.
#
# `gencodeId` and `geneSymbol` are deliberately NOT here. They are constant
# only when the caller asked about one gene, so lifting them would make the row
# shape depend on the arguments -- and an agent reading one answer can see the
# answer and the schema, not the arguments. They stay on the rows always.
_REQUEST_FIXED_FIELDS = ("datasetId", "unit")

# Each GTEx dataset is annotated against a different GENCODE release, and the
# API only matches gene IDs carrying that release's version suffix. The values
# below are the `gencodeVersion` fields reported by /metadata/dataset.
DATASET_GENCODE_VERSION = {
    "gtex_v7": "v19",
    "gtex_v8": "v26",
    "gtex_v10": "v39",
    "gtex_v11": "v47",
    "gtex_snrnaseq_pilot": "v26",
    "kids_first_harmonization": "v26",
}
DEFAULT_GENCODE_VERSION = "v26"

# Results that one dataset alone holds: the analyses not repeated since V8, and
# the snRNA-seq pilot. For any other dataset the API answers 200 with no rows for
# every gene, which reads as "no independent signal" or "not expressed".
SINGLE_DATASET_OPERATIONS = {
    "get_multi_tissue_eqtls": (
        "gtex_v8",
        "multi-tissue (Metasoft) eQTL results",
    ),
    "get_finemapping_and_independent_eqtl": (
        "gtex_v8",
        "fine-mapping and independent eQTLs",
    ),
    "get_single_nucleus_expression": (
        "gtex_snrnaseq_pilot",
        "single-nucleus expression",
    ),
}


class GTExGeneResolutionError(ValueError):
    """Raised when a gene cannot be mapped to the requested GTEx dataset."""


def _resolve_gencode_ids(gene_inputs: Any, dataset_id: str = "gtex_v8") -> tuple:
    """Resolve each id and say which ones were changed on the way.

    ``_resolve_gencode_id`` strips any version suffix the caller gave and
    re-resolves it against the target dataset's GENCODE release, which is
    right -- asking gtex_v8 for ENSG00000141510.18 returns an empty HTTP 200
    that reads as "no data for this gene". But the substitution was never
    reported: a caller who asked for `.18` was answered about `.16`, and the
    one place that mentioned the id at all echoed the rewritten value back
    under `metadata.query` as though it were what they sent.

    Returns:
        tuple: ``(resolved, substitutions)`` -- the ids to send, and a dict of
        ``asked: used`` for every id the resolver changed. ``substitutions``
        is empty when every id was already the right version.
    """
    resolved = []
    substitutions = {}
    for asked in gene_inputs or []:
        used = _resolve_gencode_id(asked, dataset_id)
        resolved.append(used)
        if used != asked:
            substitutions[asked] = used
    return resolved, substitutions


def _gene_resolution_note(dataset_id: str, substitutions: Dict[str, str]) -> str:
    """One sentence a caller can act on, when an id was not the one they sent."""
    pairs = ", ".join(f"{asked} -> {used}" for asked, used in substitutions.items())
    version = DATASET_GENCODE_VERSION.get(dataset_id, DEFAULT_GENCODE_VERSION)
    return (
        f"{dataset_id} is annotated against GENCODE {version}, so these "
        f"identifiers were re-resolved to the version it holds: {pairs}. "
        "The answer is about the resolved identifier. Asking this dataset for "
        "another version returns an empty result with HTTP 200, which reads "
        "as 'no data for this gene' rather than as a version mismatch."
    )


def _gene_query(
    requested: Any,
    used: Any,
    dataset_id: str,
    substitutions: Dict[str, str],
    **extra: Any,
) -> Dict[str, Any]:
    """The ``metadata`` block that says which gene ids were actually asked for.

    The endpoints that take a list of genes resolved every id against the
    dataset's own GENCODE release and then said nothing about it. Each row
    they return does carry the resolved ``gencodeId``, so the substitution was
    visible while there were rows -- but an answer with none carries no id at
    all, and that is the answer a version mismatch produces: asking gtex_v8
    for ENSG00000141510.18 in Kidney_Medulla came back ``num_eqtls: 0`` with
    nothing to say the question had been about .16.
    """
    query: Dict[str, Any] = {
        "gene_ids_requested": list(requested or []),
        "gene_ids_used": list(used or []),
        "dataset_id": dataset_id,
    }
    query.update(extra)
    if substitutions:
        query["gene_id_resolution"] = _gene_resolution_note(dataset_id, substitutions)
    return {"query": query}


def _with_gene_resolution(
    answer: Dict[str, Any], dataset_id: str, substitution: Dict[str, str]
) -> Dict[str, Any]:
    """Say on the answer that the gene id asked about was not the one sent.

    The three single-gene endpoints re-resolve the identifier the caller gave
    and then answer about the resolved one. Without this the caller reads the
    answer as being about the id they typed. Added only when something was
    substituted, so its presence carries the information by itself.
    """
    if substitution:
        asked, used = next(iter(substitution.items()))
        answer["gene_id_requested"] = asked
        answer["gene_id_used"] = used
        answer["gene_id_resolution"] = _gene_resolution_note(dataset_id, substitution)
    return answer


def _resolve_gencode_id(
    gene_input: str, dataset_id: str = "gtex_v8", timeout: int = 30
) -> str:
    """Resolve a gene symbol or Ensembl ID to the GENCODE ID `dataset_id` uses.

    GTEx requires versioned GENCODE IDs, and the version differs per dataset
    (TP53 is ENSG00000141510.16 in gtex_v8/GENCODE v26 but .18 in
    gtex_v10/GENCODE v39). Resolving against the wrong version makes the API
    return an empty -- but HTTP 200 -- result set, which reads as "no data for
    this gene" rather than as the ID mismatch it actually is. Any version
    suffix on the input is therefore stripped and re-resolved against the
    target dataset's GENCODE release.
    """
    if not isinstance(gene_input, str) or not gene_input.strip():
        raise GTExGeneResolutionError("gene identifier must be a non-empty string")
    gene_input = gene_input.strip()
    gencode_version = DATASET_GENCODE_VERSION.get(dataset_id, DEFAULT_GENCODE_VERSION)
    base_id = gene_input.split(".")[0] if "." in gene_input else gene_input
    url = f"{GTEX_BASE_URL}/reference/gene"
    try:
        resp = requests.get(
            url,
            params={"geneId": base_id, "gencodeVersion": gencode_version},
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise GTExGeneResolutionError(
            f"GTEx gene resolution request failed for '{gene_input}': {exc}"
        ) from exc
    if resp.status_code != 200:
        raise GTExGeneResolutionError(
            f"GTEx gene resolution failed for '{gene_input}' in {dataset_id} "
            f"(GENCODE {gencode_version}): HTTP {resp.status_code}"
        )
    try:
        payload = resp.json()
    except ValueError as exc:
        raise GTExGeneResolutionError(
            f"GTEx gene resolution returned invalid JSON for '{gene_input}'"
        ) from exc
    genes = payload.get("data", []) if isinstance(payload, dict) else []
    if not isinstance(genes, list) or not genes:
        raise GTExGeneResolutionError(
            f"GTEx could not resolve gene '{gene_input}' in {dataset_id} "
            f"(GENCODE {gencode_version})"
        )
    resolved = genes[0].get("gencodeId") if isinstance(genes[0], dict) else None
    if not isinstance(resolved, str) or not resolved:
        raise GTExGeneResolutionError(
            f"GTEx gene resolution omitted gencodeId for '{gene_input}'"
        )
    if base_id.upper().startswith("ENSG") and (
        resolved.split(".")[0].upper() != base_id.upper()
    ):
        raise GTExGeneResolutionError(
            "GTEx returned a different gene identity during resolution: "
            f"requested {base_id}, returned {resolved}"
        )
    return resolved


@register_tool("GTExV2Tool")
class GTExV2Tool(BaseTool):
    """
    GTEx Portal API V2 tool for gene expression and eQTL analysis.

    Provides access to:

    - Gene expression data (median, per-sample)
    - eQTL associations (single-tissue, multi-tissue)
    - Tissue and sample metadata
    - Dataset information
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the GTEx API tool with given arguments."""
        # Validate required parameters
        for param in self.required:
            if param not in arguments or arguments[param] is None:
                return {
                    "status": "error",
                    "error": f"Missing required parameter: {param}",
                }

        if "gencode_id" not in arguments:
            # Only inject when a gene symbol is actually present; injecting None
            # breaks handlers that iterate gencode_id (e.g. variant-only eQTL queries).
            resolved_symbol = arguments.get("gene_symbol") or arguments.get(
                "geneSymbol"
            )
            if resolved_symbol:
                arguments["gencode_id"] = resolved_symbol
        if "dataset_id" not in arguments and "datasetId" in arguments:
            arguments["dataset_id"] = arguments["datasetId"]

        operation = arguments.get("operation") or self.get_schema_const_operation()
        if not operation:
            return {
                "status": "error",
                "error": "Missing required parameter: operation",
            }

        operation_handlers = {
            "get_median_gene_expression": self._get_median_gene_expression,
            "get_gene_expression": self._get_gene_expression,
            "get_tissue_sites": self._get_tissue_sites,
            "get_dataset_info": self._get_dataset_info,
            "get_eqtl_genes": self._get_eqtl_genes,
            "get_single_tissue_eqtls": self._get_single_tissue_eqtls,
            "get_multi_tissue_eqtls": self._get_multi_tissue_eqtls,
            "calculate_eqtl": self._calculate_eqtl,
            "get_sample_info": self._get_sample_info,
            "get_top_expressed_genes": self._get_top_expressed_genes,
            "get_single_tissue_sqtls": self._get_single_tissue_sqtls,
            "get_median_transcript_expression": self._get_median_transcript_expression,
            "get_single_nucleus_expression": self._get_single_nucleus_expression,
            "get_finemapping_and_independent_eqtl": self._get_finemapping_and_independent_eqtl,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
                "available_operations": list(operation_handlers.keys()),
            }

        dataset_id = arguments.get("dataset_id")
        if dataset_id and operation in SINGLE_DATASET_OPERATIONS:
            only, results = SINGLE_DATASET_OPERATIONS[operation]
            if dataset_id != only:
                return {
                    "status": "error",
                    "error": (
                        f"GTEx publishes {results} for {only} only; {dataset_id} "
                        f"has none for any gene. Use dataset_id='{only}'."
                    ),
                }

        try:
            return handler(arguments)
        except Exception as e:
            return {
                "status": "error",
                "error": f"Operation failed: {str(e)}",
                "operation": operation,
            }

    def _get_median_gene_expression(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get median gene expression across tissues."""
        # Accept gene_id as alias for gencode_id
        gencode_ids = arguments.get("gencode_id") or arguments.get("gene_id")
        if not gencode_ids:
            return {
                "status": "error",
                "error": "gencode_id (or gene_symbol) is required. Provide a gene symbol (e.g., 'TP53') or Ensembl ID (e.g., 'ENSG00000141510').",
            }
        if isinstance(gencode_ids, str):
            gencode_ids = [gencode_ids]
        # gtex_v8 stays the default because it is the most widely cited release;
        # gtex_v10 is fully queryable once IDs are resolved against GENCODE v39.
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        # Resolve gene symbols/Ensembl IDs to the GENCODE version this dataset uses
        requested_gene_ids = list(gencode_ids or [])
        gencode_ids, _substitutions = _resolve_gencode_ids(gencode_ids, dataset_id)

        tissue_ids = arguments.get("tissue_site_detail_id")
        if tissue_ids is None:
            tissue_ids = arguments.get("tissue_id") or []

        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]

        params = {
            "gencodeId": gencode_ids,
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        # Feature-80A: /medianGeneExpression now requires tissueSiteDetailId.
        # When no tissue specified, use /clusteredMedianGeneExpression for all tissues.
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids
            url = f"{GTEX_BASE_URL}/expression/medianGeneExpression"
        else:
            url = f"{GTEX_BASE_URL}/expression/clusteredMedianGeneExpression"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            # clusteredMedianGeneExpression returns data under 'medianGeneExpression' key
            results = data.get("data", data.get("medianGeneExpression", []))
            paging_info = data.get("paging_info", {})
            if not tissue_ids:
                # The clustered endpoint returns every tissue in one unpaged
                # response and ignores page/itemsPerPage, so page client-side.
                per_page = max(1, int(params["itemsPerPage"]))
                page = max(0, int(params["page"]))
                total = len(results)
                results = results[page * per_page : (page + 1) * per_page]
                paging_info = {
                    "numberOfPages": -(-total // per_page),
                    "page": page,
                    "maxItemsPerPage": per_page,
                    "totalNumberOfItems": total,
                }
            results, lifted = lift_query_fixed_fields(results, _REQUEST_FIXED_FIELDS)
            metadata: Dict[str, Any] = {
                # The caller asked with a symbol ('TP53') or a versioned id;
                # this answer is the only place that says which versioned
                # GENCODE id the dataset was actually asked about. Reporting
                # the resolved value under the caller's own "query" would tell
                # them they sent something they did not, so the two are
                # separate and a substitution says so in words.
                "query": {
                    "gene_ids_requested": list(requested_gene_ids),
                    "gene_ids_used": gencode_ids,
                    "dataset_id": dataset_id,
                    "tissue_site_detail_ids": list(tissue_ids) or None,
                },
            }
            if _substitutions:
                metadata["query"]["gene_id_resolution"] = _gene_resolution_note(
                    dataset_id, _substitutions
                )
            if lifted:
                metadata["request_fixed_fields"] = lifted
                metadata["fields_reported_once"] = (
                    "One call asks about one dataset and reports one unit, so "
                    "these fields are reported once here instead of on each "
                    "row: " + ", ".join(sorted(lifted)) + ". Every other "
                    "field, the gene included, is on the row."
                )
            return {
                "status": "success",
                "data": results,
                "paging_info": paging_info,
                "num_results": len(results),
                "metadata": metadata,
            }
        elif response.status_code == 422 and tissue_ids:
            return {
                "status": "error",
                "error": (
                    f"GTEx API rejected tissue IDs (HTTP 422). Tissue IDs are case-sensitive. "
                    f"Provided: {tissue_ids}. "
                    "Use exact GTEx tissue IDs, e.g. 'Brain_Frontal_Cortex_BA9' (not 'Ba9'), "
                    "'Brain_Anterior_cingulate_cortex_BA24'. "
                    "Omit tissue_site_detail_id to get all tissues, then pick valid IDs from the response."
                ),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_gene_expression(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get gene expression data at sample level."""
        gencode_ids = arguments.get("gencode_id")
        if isinstance(gencode_ids, str):
            gencode_ids = [gencode_ids]
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        # Resolve gene symbols/Ensembl IDs to the GENCODE version this dataset uses
        requested_gene_ids = list(gencode_ids or [])
        gencode_ids, _substitutions = _resolve_gencode_ids(gencode_ids, dataset_id)

        tissue_ids = arguments.get("tissue_site_detail_id", [])
        attribute_subset = arguments.get("attribute_subset")

        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]

        params = {
            "gencodeId": gencode_ids,
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids
        if attribute_subset:
            params["attributeSubset"] = attribute_subset

        url = f"{GTEX_BASE_URL}/expression/geneExpression"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return {
                "status": "success",
                "data": data.get("data", []),
                "paging_info": data.get("paging_info", {}),
                "num_results": len(data.get("data", [])),
                "metadata": _gene_query(
                    requested_gene_ids,
                    gencode_ids,
                    dataset_id,
                    _substitutions,
                    tissue_site_detail_ids=list(tissue_ids) or None,
                ),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_tissue_sites(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get tissue site information."""
        dataset_id = arguments.get("dataset_id", "gtex_v8")

        params = {
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        url = f"{GTEX_BASE_URL}/dataset/tissueSiteDetail"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return {
                "status": "success",
                "data": data.get("data", []),
                "paging_info": data.get("paging_info", {}),
                "num_tissues": len(data.get("data", [])),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_dataset_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get GTEx dataset information."""
        dataset_id = arguments.get("dataset_id")

        params = {}
        if dataset_id:
            params["datasetId"] = dataset_id

        url = f"{GTEX_BASE_URL}/metadata/dataset"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            api_data = response.json()
            datasets = api_data if isinstance(api_data, list) else [api_data]
            return {
                "status": "success",
                "data": datasets,
                "num_datasets": len(datasets),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_eqtl_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get eQTL genes (eGenes) with significant cis-eQTLs."""
        tissue_ids = arguments.get("tissue_site_detail_id", [])
        # gtex_v8 is the default release; gtex_v10 is also fully queryable here.
        dataset_id = arguments.get("dataset_id", "gtex_v8")

        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]

        params = {
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids

        url = f"{GTEX_BASE_URL}/association/egene"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return {
                "status": "success",
                "data": data.get("data", []),
                "paging_info": data.get("paging_info", {}),
                "num_egenes": len(data.get("data", [])),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_single_tissue_eqtls(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get significant single-tissue eQTLs."""
        # `or []` (not a default arg) so an explicit None never reaches the loops below.
        gencode_ids = arguments.get("gencode_id") or []
        variant_ids = arguments.get("variant_id") or []
        tissue_ids = arguments.get("tissue_site_detail_id") or []
        dataset_id = arguments.get("dataset_id", "gtex_v8")

        if isinstance(gencode_ids, str):
            gencode_ids = [gencode_ids]
        # Resolve gene symbols/Ensembl IDs to the GENCODE version this dataset uses
        requested_gene_ids = list(gencode_ids or [])
        gencode_ids, _substitutions = _resolve_gencode_ids(gencode_ids, dataset_id)
        if isinstance(variant_ids, str):
            variant_ids = [variant_ids]
        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]

        params = {
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        if gencode_ids:
            params["gencodeId"] = gencode_ids
        if variant_ids:
            params["variantId"] = variant_ids
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids

        url = f"{GTEX_BASE_URL}/association/singleTissueEqtl"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return {
                "status": "success",
                "data": data.get("data", []),
                "paging_info": data.get("paging_info", {}),
                "num_eqtls": len(data.get("data", [])),
                "metadata": _gene_query(
                    requested_gene_ids,
                    gencode_ids,
                    dataset_id,
                    _substitutions,
                    variant_ids=list(variant_ids) or None,
                    tissue_site_detail_ids=list(tissue_ids) or None,
                ),
            }
        elif response.status_code == 400:
            return {
                "status": "error",
                "error": "Invalid query parameters",
                "detail": response.text[:500],
                "message": "At least one of gencode_id, variant_id, or tissue_site_detail_id must be provided",
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_multi_tissue_eqtls(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get multi-tissue eQTL Metasoft results."""
        gencode_id = arguments.get("gencode_id")
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        gene_id_asked = gencode_id
        if gencode_id:
            gencode_id = _resolve_gencode_id(gencode_id, dataset_id)
        gene_substitution = (
            {gene_id_asked: gencode_id} if gencode_id != gene_id_asked else {}
        )
        variant_id = arguments.get("variant_id")

        if not gencode_id:
            return {
                "status": "error",
                "error": "gencode_id is required for multi-tissue eQTL query",
            }

        params = {
            "gencodeId": gencode_id,
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        if variant_id:
            params["variantId"] = variant_id

        url = f"{GTEX_BASE_URL}/association/metasoft"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return _with_gene_resolution(
                {
                    "status": "success",
                    "data": data.get("data", []),
                    "paging_info": data.get("paging_info", {}),
                    "num_results": len(data.get("data", [])),
                },
                dataset_id,
                gene_substitution,
            )
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _calculate_eqtl(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Calculate dynamic eQTL for gene-variant pair."""
        gencode_id = arguments.get("gencode_id")
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        gene_id_asked = gencode_id
        if gencode_id:
            gencode_id = _resolve_gencode_id(gencode_id, dataset_id)
        gene_substitution = (
            {gene_id_asked: gencode_id} if gencode_id != gene_id_asked else {}
        )
        variant_id = arguments.get("variant_id")
        tissue_id = arguments.get("tissue_site_detail_id")

        if not all([gencode_id, variant_id, tissue_id]):
            return {
                "status": "error",
                "error": "gencode_id, variant_id, and tissue_site_detail_id are all required",
            }

        params = {
            "gencodeId": gencode_id,
            "variantId": variant_id,
            "tissueSiteDetailId": tissue_id,
            "datasetId": dataset_id,
        }

        url = f"{GTEX_BASE_URL}/association/dyneqtl"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            api_data = response.json()
            return _with_gene_resolution(
                {"status": "success", "data": api_data},
                dataset_id,
                gene_substitution,
            )
        elif response.status_code == 400:
            return {
                "status": "error",
                "error": "Unable to calculate eQTL",
                "detail": response.text[:500],
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_sample_info(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get sample information and metadata."""
        # gtex_v8 is the default release; gtex_v10 is also fully queryable here.
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        sample_ids = arguments.get("sample_id", [])
        subject_ids = arguments.get("subject_id", [])
        tissue_ids = arguments.get("tissue_site_detail_id", [])
        sex = arguments.get("sex")
        age_bracket = arguments.get("age_bracket", [])

        if isinstance(sample_ids, str):
            sample_ids = [sample_ids]
        if isinstance(subject_ids, str):
            subject_ids = [subject_ids]
        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]
        if isinstance(age_bracket, str):
            age_bracket = [age_bracket]

        params = {
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        if sample_ids:
            params["sampleId"] = sample_ids
        if subject_ids:
            params["subjectId"] = subject_ids
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids
        if sex:
            params["sex"] = sex
        if age_bracket:
            params["ageBracket"] = age_bracket

        url = f"{GTEX_BASE_URL}/dataset/sample"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return {
                "status": "success",
                "data": data.get("data", []),
                "paging_info": data.get("paging_info", {}),
                "num_samples": len(data.get("data", [])),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_top_expressed_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get top expressed genes for a tissue."""
        tissue_id = arguments.get("tissue_site_detail_id")
        # gtex_v8 is the default release; gtex_v10 is also fully queryable here.
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        filter_mt = arguments.get("filter_mt_genes", True)

        if not tissue_id:
            return {"status": "error", "error": "tissue_site_detail_id is required"}

        params = {
            "tissueSiteDetailId": tissue_id,
            "datasetId": dataset_id,
            "filterMtGene": filter_mt,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }

        url = f"{GTEX_BASE_URL}/expression/topExpressedGene"
        response = requests.get(url, params=params, timeout=30)

        if response.status_code == 200:
            data = response.json()
            return {
                "status": "success",
                "data": data.get("data", []),
                "paging_info": data.get("paging_info", {}),
                "num_genes": len(data.get("data", [])),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_single_tissue_sqtls(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get single-tissue splicing QTLs (sQTLs) or sGenes.

        Two sub-modes via `result_type`:

        - "sqtl" (default): significant single-tissue sQTL associations for a
          gene/tissue. phenotypeId encodes the LeafCutter intron-excision cluster.
        - "sgene": genes with at least one significant sQTL (sGenes) in a tissue.
        """
        result_type = arguments.get("result_type", "sqtl")
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        tissue_ids = arguments.get("tissue_site_detail_id") or []
        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]

        params = {
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids

        requested_gene_ids: list = []
        gencode_ids: list = []
        _substitutions: Dict[str, str] = {}
        if result_type == "sgene":
            url = f"{GTEX_BASE_URL}/association/sgene"
            count_key = "num_sgenes"
        else:
            gencode_ids = arguments.get("gencode_id") or []
            if isinstance(gencode_ids, str):
                gencode_ids = [gencode_ids]
            requested_gene_ids = list(gencode_ids)
            gencode_ids, _substitutions = _resolve_gencode_ids(gencode_ids, dataset_id)
            variant_ids = arguments.get("variant_id") or []
            if isinstance(variant_ids, str):
                variant_ids = [variant_ids]
            if gencode_ids:
                params["gencodeId"] = gencode_ids
            if variant_ids:
                params["variantId"] = variant_ids
            url = f"{GTEX_BASE_URL}/association/singleTissueSqtl"
            count_key = "num_sqtls"

        response = requests.get(url, params=params, timeout=30)
        if response.status_code == 200:
            data = response.json()
            results = data.get("data", [])
            return {
                "status": "success",
                "data": results,
                "paging_info": data.get("paging_info", {}),
                count_key: len(results),
                "metadata": _gene_query(
                    requested_gene_ids,
                    gencode_ids,
                    dataset_id,
                    _substitutions,
                    result_type=result_type,
                    tissue_site_detail_ids=list(tissue_ids) or None,
                ),
            }
        elif response.status_code == 400:
            return {
                "status": "error",
                "error": "Invalid query parameters",
                "detail": response.text[:500],
                "message": "For sqtl mode provide gencode_id (and/or tissue_site_detail_id, variant_id); for sgene mode tissue_site_detail_id is recommended.",
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_median_transcript_expression(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Get per-transcript (ENST) median expression across tissues."""
        gencode_ids = arguments.get("gencode_id") or arguments.get("gene_id")
        if not gencode_ids:
            return {
                "status": "error",
                "error": "gencode_id (or gene_symbol) is required. Provide a gene symbol (e.g., 'BRCA1') or Ensembl ID (e.g., 'ENSG00000012048').",
            }
        if isinstance(gencode_ids, str):
            gencode_ids = [gencode_ids]
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        requested_gene_ids = list(gencode_ids or [])
        gencode_ids, _substitutions = _resolve_gencode_ids(gencode_ids, dataset_id)

        tissue_ids = arguments.get("tissue_site_detail_id") or []
        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]

        params = {
            "gencodeId": gencode_ids,
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids

        url = f"{GTEX_BASE_URL}/expression/medianTranscriptExpression"
        response = requests.get(url, params=params, timeout=30)
        if response.status_code == 200:
            data = response.json()
            results = data.get("data", [])
            return {
                "status": "success",
                "data": results,
                "paging_info": data.get("paging_info", {}),
                "num_results": len(results),
                "metadata": _gene_query(
                    requested_gene_ids,
                    gencode_ids,
                    dataset_id,
                    _substitutions,
                    tissue_site_detail_ids=list(tissue_ids) or None,
                ),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_single_nucleus_expression(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Get GTEx single-nucleus (snRNA-seq) expression resolved by cell type.

        Two sub-modes via `result_type`:

        - "detail" (default): per-cell-type mean/median (with/without zeros) and
          cell counts for a gene from /singleNucleusGeneExpression.
        - "summary": tissue x cell-type cell-count summary from
          /singleNucleusGeneExpressionSummary.
        """
        gencode_ids = arguments.get("gencode_id") or arguments.get("gene_id")
        if not gencode_ids:
            return {
                "status": "error",
                "error": "gencode_id (or gene_symbol) is required. Provide a gene symbol (e.g., 'BRCA1') or Ensembl ID (e.g., 'ENSG00000012048').",
            }
        if isinstance(gencode_ids, str):
            gencode_ids = [gencode_ids]
        # snRNA-seq data lives only in the pilot dataset.
        dataset_id = arguments.get("dataset_id", "gtex_snrnaseq_pilot")
        requested_gene_ids = list(gencode_ids or [])
        gencode_ids, _substitutions = _resolve_gencode_ids(gencode_ids, dataset_id)

        tissue_ids = arguments.get("tissue_site_detail_id") or []
        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]
        result_type = arguments.get("result_type", "detail")

        params = {
            "gencodeId": gencode_ids,
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids

        if result_type == "summary":
            url = f"{GTEX_BASE_URL}/expression/singleNucleusGeneExpressionSummary"
        else:
            url = f"{GTEX_BASE_URL}/expression/singleNucleusGeneExpression"

        response = requests.get(url, params=params, timeout=30)
        if response.status_code == 200:
            data = response.json()
            results = data.get("data", [])
            return {
                "status": "success",
                "data": results,
                "paging_info": data.get("paging_info", {}),
                "num_results": len(results),
                "metadata": _gene_query(
                    requested_gene_ids,
                    gencode_ids,
                    dataset_id,
                    _substitutions,
                    result_type=result_type,
                    tissue_site_detail_ids=list(tissue_ids) or None,
                ),
            }
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }

    def _get_finemapping_and_independent_eqtl(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Get statistical fine-mapping credible sets or conditionally-independent eQTLs.

        Two sub-modes via `result_type`:

        - "finemapping" (default): DAP-G credible sets with PIP per variant from
          /fineMapping (likely causal variants).
        - "independent": rank-ordered conditionally-independent (secondary) eQTL
          signals from /independentEqtl.
        """
        gencode_id = arguments.get("gencode_id") or arguments.get("gene_id")
        if not gencode_id:
            return {
                "status": "error",
                "error": "gencode_id (or gene_symbol) is required. Provide a gene symbol (e.g., 'ERAP2') or Ensembl ID (e.g., 'ENSG00000164308').",
            }
        if isinstance(gencode_id, list):
            gencode_id = gencode_id[0] if gencode_id else None
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        gene_id_asked = gencode_id
        gencode_id = _resolve_gencode_id(gencode_id, dataset_id)
        gene_substitution = (
            {gene_id_asked: gencode_id} if gencode_id != gene_id_asked else {}
        )

        tissue_ids = arguments.get("tissue_site_detail_id") or []
        if isinstance(tissue_ids, str):
            tissue_ids = [tissue_ids]
        result_type = arguments.get("result_type", "finemapping")

        params = {
            "gencodeId": gencode_id,
            "datasetId": dataset_id,
            "page": arguments.get("page", 0),
            "itemsPerPage": arguments.get("items_per_page", 250),
        }
        if tissue_ids:
            params["tissueSiteDetailId"] = tissue_ids

        if result_type == "independent":
            url = f"{GTEX_BASE_URL}/association/independentEqtl"
        else:
            url = f"{GTEX_BASE_URL}/association/fineMapping"

        response = requests.get(url, params=params, timeout=30)
        if response.status_code == 200:
            data = response.json()
            results = data.get("data", [])
            return _with_gene_resolution(
                {
                    "status": "success",
                    "data": results,
                    "paging_info": data.get("paging_info", {}),
                    "num_results": len(results),
                },
                dataset_id,
                gene_substitution,
            )
        else:
            return {
                "status": "error",
                "error": f"API request failed with status {response.status_code}",
                "detail": response.text[:500],
            }
