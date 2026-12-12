import json
from typing import Any, Dict
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from tooluniverse.gtex_v2_tool import (
    DATASET_GENCODE_VERSION,
    DEFAULT_GENCODE_VERSION,
    GTExGeneResolutionError,
)
from tooluniverse.tool_registry import register_tool


def _http_get(
    url: str,
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    req = Request(url, headers=headers or {})
    with urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        try:
            return json.loads(data.decode("utf-8", errors="ignore"))
        except Exception:
            return {"raw": data.decode("utf-8", errors="ignore")}


def _extract_data_list(api_response: Any) -> list:
    """Extract the data list from a GTEx API response.

    API returns {"data": [...], "paging_info": {...}}.
    Falls back to the response itself if it is a list, or empty list otherwise.
    """
    if isinstance(api_response, dict) and "data" in api_response:
        return api_response.get("data", [])
    return api_response if isinstance(api_response, list) else []


def _resolve_gene_id(
    gene_input: str, base_url: str, timeout: int, dataset_id: str = "gtex_v8"
) -> str:
    """Resolve a gene symbol or unversioned Ensembl ID to a versioned GENCODE ID.

    Queries GTEx /reference/gene for the GENCODE version `dataset_id` is
    annotated against. Resolving against the wrong version yields an empty but
    HTTP 200 response, which reads as "no data for this gene" rather than as an
    ID mismatch, so the dataset drives the version rather than a fixed v26.
    """
    if not isinstance(gene_input, str) or not gene_input.strip():
        raise GTExGeneResolutionError("gene identifier must be a non-empty string")
    gene_input = gene_input.strip()
    gencode_version = DATASET_GENCODE_VERSION.get(dataset_id, DEFAULT_GENCODE_VERSION)
    # Try resolving the input (versioned or not) via the reference API
    query_id = gene_input.split(".")[0] if gene_input.startswith("ENS") else gene_input
    url = (
        f"{base_url}/reference/gene?geneId={query_id}&gencodeVersion={gencode_version}"
    )
    try:
        data = _http_get(url, headers={"Accept": "application/json"}, timeout=timeout)
    except Exception as exc:
        raise GTExGeneResolutionError(
            f"GTEx gene resolution request failed for '{gene_input}': {exc}"
        ) from exc
    genes = data.get("data", []) if isinstance(data, dict) else []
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
    if query_id.upper().startswith("ENSG") and (
        resolved.split(".")[0].upper() != query_id.upper()
    ):
        raise GTExGeneResolutionError(
            "GTEx returned a different gene identity during resolution: "
            f"requested {query_id}, returned {resolved}"
        )
    return resolved


@register_tool(
    "GTExExpressionTool",
    config={
        "name": "GTEx_get_expression_summary",
        "type": "GTExExpressionTool",
        "description": "Get GTEx expression summary for a gene via /expression/geneExpression",
        "parameter": {
            "type": "object",
            "properties": {
                "gene_symbol": {
                    "type": "string",
                    "description": "Gene symbol (e.g., TP53, BRCA1). Auto-resolved to GENCODE ID.",
                },
                "ensembl_gene_id": {
                    "type": "string",
                    "description": "Ensembl gene ID, e.g., ENSG00000141510",
                },
            },
            "required": [],
        },
        "settings": {"base_url": "https://gtexportal.org/api/v2", "timeout": 30},
    },
)
class GTExExpressionTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://gtexportal.org/api/v2"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        # Resolve gene symbol or unversioned Ensembl ID to versioned GENCODE ID
        gene_input = arguments.get("gene_symbol") or arguments.get(
            "ensembl_gene_id", ""
        )
        if not gene_input:
            return {
                "status": "error",
                "error": "Provide gene_symbol (e.g., 'TP53') or ensembl_gene_id (e.g., 'ENSG00000141510').",
            }
        try:
            gencode_id = _resolve_gene_id(gene_input, base, timeout)
        except GTExGeneResolutionError as exc:
            return {
                "status": "error",
                "error": str(exc),
                "source": "GTEx",
                "endpoint": "reference/gene",
            }

        # Feature-80A: /expression/medianGeneExpression now requires tissueSiteDetailId.
        # Use /expression/clusteredMedianGeneExpression which returns all tissues.
        query = {
            "gencodeId": gencode_id,
            "datasetId": "gtex_v8",
        }
        url = f"{base}/expression/clusteredMedianGeneExpression?{urlencode(query)}"
        try:
            api_response = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            # clusteredMedianGeneExpression returns data under 'medianGeneExpression' key
            if isinstance(api_response, dict):
                expression_data = api_response.get("medianGeneExpression", [])
            else:
                expression_data = _extract_data_list(api_response)

            result = {
                "status": "success",
                "source": "GTEx",
                "endpoint": "expression/clusteredMedianGeneExpression",
                "query": query,
                "data": {"geneExpression": expression_data},
            }
            if not expression_data:
                result["note"] = (
                    f"No expression data found for '{gencode_id}'. The GENCODE version "
                    "may not match gtex_v8 (GENCODE v26). Try GTEx_get_median_gene_expression "
                    "with a different version suffix."
                )
            return result
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "GTEx",
                "endpoint": "expression/clusteredMedianGeneExpression",
            }


@register_tool(
    "GTExEQTLTool",
    config={
        "name": "GTEx_query_eqtl",
        "type": "GTExEQTLTool",
        "description": "Query GTEx single-tissue eQTL via /association/singleTissueEqtl",
        "parameter": {
            "type": "object",
            "properties": {
                "gene_symbol": {
                    "type": "string",
                    "description": "Gene symbol (e.g., TP53, BRCA1). Auto-resolved to GENCODE ID.",
                },
                "ensembl_gene_id": {
                    "type": "string",
                    "description": "Ensembl gene ID, e.g., ENSG00000141510",
                },
                "page": {
                    "type": "integer",
                    "default": 1,
                    "minimum": 1,
                    "description": "Page number (1-based)",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                    "description": "Page size (1–100)",
                },
            },
            "required": [],
        },
        "settings": {"base_url": "https://gtexportal.org/api/v2", "timeout": 30},
    },
)
class GTExEQTLTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://gtexportal.org/api/v2"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        # Resolve gene symbol or unversioned Ensembl ID to versioned GENCODE ID
        gene_input = (
            arguments.get("gene_symbol")
            or arguments.get("ensembl_gene_id")
            or arguments.get("gene_id")  # alias: agents pass 'gene_id'
            or arguments.get("gene")
            or arguments.get("gene_input")  # alias: legacy param name
        )
        if not gene_input:
            return {
                "status": "error",
                "error": (
                    "Provide 'gene_symbol' (e.g. 'VKORC1'), 'ensembl_gene_id' "
                    "(e.g. 'ENSG00000197708'), or 'gene' to query eQTLs."
                ),
            }
        dataset_id = arguments.get("dataset_id", "gtex_v8")
        try:
            gencode_id = _resolve_gene_id(gene_input, base, timeout, dataset_id)
        except GTExGeneResolutionError as exc:
            return {
                "status": "error",
                "error": str(exc),
                "source": "GTEx",
                "endpoint": "reference/gene",
            }

        query: Dict[str, Any] = {
            "gencodeId": gencode_id,
            "datasetId": dataset_id,
        }
        # Pass tissue filter if provided (tissueSiteDetailId is case-sensitive, e.g. 'Brain_Cortex')
        tissue = arguments.get("tissue_id") or arguments.get("tissue")
        if tissue:
            query["tissueSiteDetailId"] = tissue
        if "page" in arguments:
            # User-facing page is 1-indexed; GTEx API is 0-indexed
            query["page"] = max(0, int(arguments["page"]) - 1)
        if "size" in arguments:
            # GTEx v2 pages with itemsPerPage; a pageSize parameter is ignored and
            # the API then returns its default page (250) whatever size was asked.
            query["itemsPerPage"] = int(arguments["size"])

        url = f"{base}/association/singleTissueEqtl?{urlencode(query)}"
        try:
            api_response = _http_get(
                url, headers={"Accept": "application/json"}, timeout=timeout
            )
            eqtl_data = _extract_data_list(api_response)

            # GTEx v2 answers paging_info alongside data
            # ({numberOfPages, page (0-based), maxItemsPerPage,
            # totalNumberOfItems}). Dropping it returned one page of eQTLs as
            # if it were the whole set: TP53 has 33 across 7 pages at size 5,
            # and the caller had no total, no has_more and no next page. The
            # sibling GTExV2Tool already surfaces paging_info, so this tool now
            # discloses the same window.
            paging = (
                api_response.get("paging_info", {})
                if isinstance(api_response, dict)
                else {}
            )
            if not isinstance(paging, dict):
                paging = {}
            total = paging.get("totalNumberOfItems")
            total_pages = paging.get("numberOfPages")
            cur_page = paging.get("page")  # 0-based from the API
            items_per_page = paging.get("maxItemsPerPage")
            returned = len(eqtl_data)
            has_more = None
            if isinstance(total_pages, int) and isinstance(cur_page, int):
                has_more = (cur_page + 1) < total_pages
            # Surface the window using 1-based pages, matching this tool's own
            # 1-based `page` input parameter.
            page_one_based = (cur_page + 1) if isinstance(cur_page, int) else None
            next_page = (
                (cur_page + 2) if (has_more and isinstance(cur_page, int)) else None
            )
            result_set_complete = (
                (has_more is False and cur_page == 0)
                if isinstance(cur_page, int)
                else None
            )

            return {
                "status": "success",
                "data": {
                    "singleTissueEqtl": eqtl_data,
                    "returned": returned,
                    "total_results": total,
                    "total_pages": total_pages,
                    "page": page_one_based,
                    "items_per_page": items_per_page,
                    "has_more": has_more,
                    "next_page": next_page,
                    "truncated": bool(has_more),
                    "result_set_complete": result_set_complete,
                    "paging_info": paging,
                },
                "metadata": {
                    "source": "GTEx",
                    "endpoint": "association/singleTissueEqtl",
                    "query": query,
                },
            }
        except Exception as e:
            err = str(e)
            if "422" in err or "Unprocessable" in err:
                err = (
                    f"{err} — GTEx tissue IDs are case-sensitive "
                    "(e.g., 'Brain_Frontal_Cortex_BA9', not 'Brain_Frontal_Cortex_Ba9'). "
                    "Use GTEx_get_expression_summary to discover valid tissue IDs."
                )
            return {"status": "error", "error": err}
