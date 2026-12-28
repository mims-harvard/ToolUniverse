"""
PharmGKB API tool for ToolUniverse.

PharmGKB is a comprehensive resource that curates knowledge about the impact
of genetic variation on drug response for clinicians and researchers.

API Documentation: https://api.pharmgkb.org/v1/
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .generic_drug_name import retry_with_generic_name
from .tool_registry import register_tool
from .http_utils import request_with_retry

# Base URL for PharmGKB/ClinPGx REST API
PHARMGKB_BASE_URL = "https://api.clinpgx.org/v1"


@register_tool("PharmGKBTool")
class PharmGKBTool(BaseTool):
    """
    Tool for querying PharmGKB REST API.

    PharmGKB provides pharmacogenomics data:

    - Drug-gene-variant clinical annotations
    - CPIC dosing guidelines
    - Drug and gene details
    - Pharmacogenetic pathways

    No authentication required for most endpoints.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "search_drugs")
        self.session = requests.Session()

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the PharmGKB API call."""
        operation = self.operation

        if operation == "search_drugs":
            return self._search_entity("Chemical", arguments)
        elif operation == "drug_details":
            return self._get_entity_details("Chemical", arguments)
        elif operation == "search_genes":
            return self._search_entity("Gene", arguments)
        elif operation == "gene_details":
            return self._get_entity_details("Gene", arguments)
        elif operation == "clinical_annotations":
            return self._get_clinical_annotations(arguments)
        elif operation == "search_variants":
            return self._search_entity("Variant", arguments)
        elif operation == "dosing_guidelines":
            return self._get_dosing_guidelines(arguments)
        elif operation == "drug_label_annotations":
            return self._get_drug_label_annotations(arguments)
        elif operation == "pathway":
            return self._get_pathway(arguments)
        elif operation == "variant_annotations":
            return self._get_variant_annotations(arguments)
        else:
            return self._error(f"Unknown operation: {operation}")

    def _error(self, message: str) -> Dict[str, Any]:
        return {"status": "error", "error": message}

    def _request_json(
        self, url: str, params: Dict[str, Any]
    ) -> tuple[int, Dict[str, Any], str]:
        try:
            response = request_with_retry(
                self.session,
                "GET",
                url,
                params=params,
                timeout=self.timeout,
                max_attempts=4,
                backoff_seconds=0.75,
            )
        except requests.RequestException as e:
            return 0, {}, f"PharmGKB API request failed: {str(e)}"

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        if response.status_code >= 400:
            detail = (
                payload.get("error")
                if isinstance(payload, dict)
                else response.text[:200]
            )
            return (
                response.status_code,
                payload,
                f"PharmGKB API error {response.status_code}: {detail}",
            )

        if not payload:
            return (
                response.status_code,
                payload,
                "PharmGKB API returned non-JSON or empty response",
            )

        return response.status_code, payload, ""

    def _search_entity(
        self, entity_type: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Search for drugs, genes, or variants."""
        query = (
            arguments.get("query")
            or arguments.get("drug_name")
            or arguments.get("name")
            or arguments.get("drug")
            or ""
        )
        if not query:
            return self._error("query parameter is required")

        params = {"view": "base"}
        if entity_type == "Gene":
            params["symbol"] = query
        else:
            params["name"] = query

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/{entity_type.lower()}",
            params,
        )
        if status_code == 404 and entity_type == "Variant":
            # Gene name passed to variant search — try gene lookup as fallback
            _, gene_resp, gene_err = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/gene",
                {"symbol": query, "view": "base"},
            )
            if not gene_err:
                gene_data = gene_resp.get("data", [])
                if gene_data:
                    gene_id = gene_data[0].get("id", "")
                    return {
                        "status": "success",
                        "data": [],
                        "note": (
                            f"'{query}' is a gene symbol, not a variant rsID. "
                            f"PharmGKB gene found: {gene_id}. "
                            f"Use PharmGKB_get_gene_details with gene_id='{gene_id}' "
                            f"for gene-level pharmacogenomics data, or search with an rsID "
                            f"(e.g., 'rs1065852') for a specific variant."
                        ),
                    }
            return {
                "status": "success",
                "data": [],
                "note": f"No variants found matching '{query}'. Use an rsID (e.g., 'rs1065852') to search for a specific variant.",
            }
        if status_code == 404:
            return {"status": "success", "data": []}

        if error:
            return self._error(error)

        results = api_response.get("data", api_response)
        return {"status": "success", "data": results}

    def _get_entity_details(
        self, entity_type: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Get details for a specific entity by PharmGKB ID."""
        # Handle both chemical_id and drug_id interchangeably
        if entity_type == "Chemical":
            entity_id = (
                arguments.get("chemical_id")
                or arguments.get("drug_id")
                or arguments.get("id")
            )
        else:
            entity_id = arguments.get(f"{entity_type.lower()}_id") or arguments.get(
                "id"
            )

        if not entity_id:
            return self._error(f"{entity_type.lower()}_id parameter is required")

        _, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/{entity_type.lower()}/{entity_id}",
            {"view": "base"},
        )
        if error:
            return self._error(error)

        result = api_response.get("data", api_response)
        return {"status": "success", "data": result}

    def _page(
        self,
        results: list,
        arguments: Dict[str, Any],
        default_limit: int = 50,
        max_limit: int = 500,
    ) -> tuple[list, Dict[str, Any]]:
        """Cut a list of records to one page and say what was cut.

        PharmGKB's list endpoints take no server-side paging -- a `limit`
        query parameter is answered with HTTP 400 "No such property: 'limit'"
        -- so the whole match set arrives in one response and the page is
        taken here.
        """
        try:
            limit = int(arguments.get("limit", default_limit))
        except (TypeError, ValueError):
            limit = default_limit
        limit = max(1, min(limit, max_limit))
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        total = len(results)
        page = results[offset : offset + limit]
        has_more = offset + len(page) < total
        return page, {
            "total_results": total,
            "returned": len(page),
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(page) if has_more else None,
        }

    @staticmethod
    def _gene_filter(gene_symbol: Any, gene_id: Any, prefix: str) -> tuple[str, str]:
        """Pick the filter property for a gene symbol or a PharmGKB accession.

        Both take the value verbatim: `<prefix>.symbol=CYP2C19` and
        `<prefix>.accessionId=PA124` each answer 200, so no symbol-to-PA
        lookup is needed before filtering.
        """
        if gene_id:
            return f"{prefix}.accessionId", str(gene_id)
        return f"{prefix}.symbol", str(gene_symbol)

    def _get_clinical_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get clinical annotations by annotation ID or by gene."""
        annotation_id = arguments.get("annotation_id")
        if annotation_id:
            _, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/clinicalAnnotation/{annotation_id}",
                {"view": "base"},
            )
            if error:
                return self._error(error)
            result = api_response.get("data", api_response)
            return {"status": "success", "data": result}

        gene_symbol = arguments.get("gene") or arguments.get("gene_symbol")
        gene_id = arguments.get("gene_id")

        if gene_symbol or gene_id:
            # A gene-only call is answerable. /data/summaryAnnotation filters
            # on location.genes.symbol (77 annotations for CYP2C19 on
            # 2026-12-28) and on location.genes.accessionId. What rejects a
            # gene filter is /data/clinicalAnnotation, whose list form has no
            # `relatedGenes` property -- an endpoint difference, not an API
            # limit. The ids this listing returns resolve on the
            # /data/clinicalAnnotation/<id> path above.
            param_key, param_value = self._gene_filter(
                gene_symbol, gene_id, "location.genes"
            )
            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/summaryAnnotation",
                {param_key: param_value, "view": "min"},
            )
            if self._is_no_results(status_code):
                return {
                    "status": "success",
                    "data": [],
                    "note": f"No clinical annotations found for {param_key}={param_value}.",
                }
            if error:
                return self._error(error)

            results = api_response.get("data", [])
            if not isinstance(results, list):
                results = [results]
            page, metadata = self._page(results, arguments)
            metadata["view"] = "min"
            # The projection is disclosed rather than discovered: `min` keeps
            # the fields a caller triages on and drops the annotation's prose.
            metadata["omitted_fields"] = [
                "allelePhenotypes",
                "relatedAlleles",
                "relatedDiseases",
                "score",
                "scoreDetails",
                "pediatric",
                "history",
            ]
            return {
                "status": "success",
                "data": page,
                "metadata": metadata,
                "note": (
                    f"Showing {metadata['returned']} of "
                    f"{metadata['total_results']} clinical annotations for "
                    f"{param_key}={param_value}, in PharmGKB's 'min' listing "
                    "view: each entry carries levelOfEvidence, location (with "
                    "its star alleles), relatedChemicals and types, and omits "
                    "the fields in metadata.omitted_fields. Call with "
                    "annotation_id=<id> for the full annotation"
                    + (
                        "; continue the listing with metadata.next_offset."
                        if metadata["has_more"]
                        else "."
                    )
                ),
            }

        return self._error(
            "annotation_id (e.g., '1447954390') or gene (e.g., 'CYP2C19') is required."
        )

    def _get_dosing_guidelines(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get CPIC/DPWG dosing guidelines."""
        guideline_id = arguments.get("guideline_id")
        if guideline_id:
            _, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/guideline/{guideline_id}",
                {"view": "base"},
            )
            if error:
                return self._error(error)
            result = api_response.get("data", api_response)
            return {"status": "success", "data": result}

        gene_symbol = arguments.get("gene") or arguments.get("gene_symbol")
        gene_id = arguments.get("gene_id")
        if gene_symbol or gene_id:
            # Gene-based lookup works on /data/guidelineAnnotation, which
            # filters on relatedGenes.symbol (37 annotations for CYP2C19 on
            # 2026-12-28, of which 12 are CPIC and 20 DPWG) and on
            # relatedGenes.accessionId. The HTTP 400 "No such property:
            # 'relatedGenes'" is from /data/guideline, the single-record
            # endpoint used above -- that endpoint, not the API.
            param_key, param_value = self._gene_filter(
                gene_symbol, gene_id, "relatedGenes"
            )
            params: Dict[str, Any] = {param_key: param_value}
            source = arguments.get("source")
            if source:
                params["source"] = str(source).strip()

            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/guidelineAnnotation",
                params,
            )
            if self._is_no_results(status_code):
                return {
                    "status": "success",
                    "data": [],
                    "note": f"No dosing guidelines found for {param_key}={param_value}"
                    + (f", source='{params['source']}'." if source else "."),
                }
            if error:
                return self._error(error)

            results = api_response.get("data", [])
            if not isinstance(results, list):
                results = [results]
            # A guideline annotation is a big record -- 15-28 KB each,
            # because textMarkdown carries the whole guideline text -- so the
            # default page is small. Nothing inside a record is trimmed: the
            # recommendation is what the caller asked for.
            page, metadata = self._page(
                results, arguments, default_limit=5, max_limit=50
            )
            metadata["source_filter"] = params.get("source")
            metadata["sources_available"] = sorted(
                {str(r.get("source")) for r in results if r.get("source")}
            )
            return {
                "status": "success",
                "data": page,
                "metadata": metadata,
                "note": (
                    f"Showing {metadata['returned']} of "
                    f"{metadata['total_results']} guideline annotations for "
                    f"{param_key}={param_value}"
                    + (f", source='{params['source']}'" if source else "")
                    + ". Each entry is the full annotation, including its "
                    "recommendation and textMarkdown"
                    + (
                        ". Continue with metadata.next_offset, or narrow with "
                        "source=CPIC / source=DPWG."
                        if metadata["has_more"]
                        else "."
                    )
                ),
            }

        return self._error(
            "guideline_id (e.g., 'PA166251465') or gene (e.g., 'CYP2C19') is required."
        )

    @staticmethod
    def _is_no_results(status_code: int) -> bool:
        """HTTP 404 from list endpoints means 'no matches', not a hard failure."""
        return status_code == 404

    def _get_drug_label_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get FDA/EMA/HCSC/PMDA drug-label PGx annotations.

        Two modes:

        - By ID: pass label_id (e.g., 'PA166114907') for a single full annotation.
        - By source: pass source (FDA/EMA/HCSC/PMDA, default FDA) to list
          available label annotations (id + name), capped by limit.
        """
        label_id = arguments.get("label_id") or arguments.get("id")
        if label_id:
            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/label/{label_id}",
                {"view": "base"},
            )
            if self._is_no_results(status_code):
                return {
                    "status": "success",
                    "data": [],
                    "note": f"No drug-label annotation found for id '{label_id}'.",
                }
            if error:
                return self._error(error)
            result = api_response.get("data", api_response)
            return {"status": "success", "data": result}

        source = (arguments.get("source") or "FDA").upper()
        valid_sources = {"FDA", "EMA", "HCSC", "PMDA"}
        if source not in valid_sources:
            return self._error(
                f"Invalid source '{source}'. Use one of: {', '.join(sorted(valid_sources))}."
            )

        # Fix-Round3-004: listing mode had no way to filter by drug —
        # a caller who wanted "the FDA label for imatinib" had to page
        # through up to 500 unlabeled {id, name} entries by hand. The API
        # call already returns the full, unpaginated listing (`total` was
        # already computed from one request), so filtering client-side by
        # a case-insensitive substring match on `name` (e.g. "Annotation of
        # FDA Label for imatinib and ABL1, BCR") is free — no extra request.
        drug_name = arguments.get("drug_name") or arguments.get("drug")

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/label",
            {"source": source, "view": "min"},
        )
        if self._is_no_results(status_code):
            return {
                "status": "success",
                "data": [],
                "note": f"No drug-label annotations found for source '{source}'.",
            }
        if error:
            return self._error(error)

        results = api_response.get("data", [])
        if not isinstance(results, list):
            results = [results]

        if drug_name:
            needle = str(drug_name).lower()
            results = [r for r in results if needle in str(r.get("name", "")).lower()]

        page, metadata = self._page(results, arguments)
        total = metadata["total_results"]
        has_more = metadata["has_more"]
        out: Dict[str, Any] = {
            "status": "success",
            "data": page,
            "metadata": metadata,
        }
        if drug_name and total == 0:
            out["note"] = (
                f"No {source} drug-label annotations matched "
                f"drug_name='{drug_name}'."
            )
        elif has_more:
            out["note"] = (
                f"Showing {len(page)} of {total} {source} drug-label annotations"
                + (f" matching drug_name='{drug_name}'" if drug_name else "")
                + ". Continue with metadata.next_offset or call with label_id=<id> for full details."
            )
        return out

    def _get_pathway(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a pharmacogenomic pathway by PharmGKB pathway ID (e.g., PA145011113)."""
        pathway_id = arguments.get("pathway_id") or arguments.get("id")
        if not pathway_id:
            return self._error(
                "pathway_id is required (e.g., 'PA145011113' for Warfarin Pathway, "
                "Pharmacokinetics). Browse https://www.pharmgkb.org/pathways to find "
                "pathway IDs."
            )

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/pathway/{pathway_id}",
            {"view": "base"},
        )
        if self._is_no_results(status_code):
            return {
                "status": "success",
                "data": [],
                "note": f"No pathway found for id '{pathway_id}'.",
            }
        if error:
            return self._error(error)

        result = api_response.get("data", api_response)
        return {"status": "success", "data": result}

    def _get_variant_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get variant-level literature annotations filtered by gene or chemical.

        Provide exactly one of:

        - gene_id: PharmGKB Gene Accession ID (e.g., 'PA126' for CYP2C9),
          queried via location.genes.accessionId.
        - chemical_id: PharmGKB Chemical ID (e.g., 'PA451906' for warfarin),
          queried via relatedChemicals.accessionId.
        """
        gene_id = arguments.get("gene_id") or arguments.get("gene_accession_id")
        chemical_id = (
            arguments.get("chemical_id")
            or arguments.get("drug_id")
            or arguments.get("chemical_accession_id")
        )

        if gene_id:
            param_key = "location.genes.accessionId"
            param_value = gene_id
        elif chemical_id:
            param_key = "relatedChemicals.accessionId"
            param_value = chemical_id
        else:
            return self._error(
                "gene_id (e.g., 'PA126' for CYP2C9) or chemical_id "
                "(e.g., 'PA451906' for warfarin) is required. Use "
                "PharmGKB_search_genes / PharmGKB_search_drugs to resolve a "
                "name to its PharmGKB Accession ID."
            )

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/variantAnnotation",
            {param_key: param_value, "view": "min"},
        )
        if self._is_no_results(status_code):
            return {
                "status": "success",
                "data": [],
                "note": f"No variant annotations found for {param_key}={param_value}.",
            }
        if error:
            return self._error(error)

        results = api_response.get("data", [])
        if not isinstance(results, list):
            results = [results]
        page, metadata = self._page(results, arguments)
        out: Dict[str, Any] = {
            "status": "success",
            "data": page,
            "metadata": metadata,
        }
        if metadata["has_more"]:
            out["note"] = (
                f"Showing {metadata['returned']} of {metadata['total_results']} "
                f"variant annotations for {param_key}={param_value}. "
                "Continue with metadata.next_offset."
            )
        return out
