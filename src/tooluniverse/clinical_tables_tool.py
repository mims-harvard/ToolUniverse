"""NCBI/NLM Clinical Table Search Service tools (non-ICD, non-LOINC endpoints).

Covers the Clinical Tables endpoints not already wrapped by ICDTool/LOINCTool:
  - rxterms        → drug-name autocomplete with strengths/forms + RxCUIs
  - conditions     → patient problem-list autocomplete with ICD-10-CM/ICD-9 crosswalk
  - disease_names  → disease-name autocomplete with UMLS CUI
  - hcpcs          → US procedure/durable-medical-equipment billing codes
  - star_alleles   → pharmacogenomic star alleles (e.g. CYP2D6*4), pairs
                     with the existing CPIC tools
  - npi_idv/npi_org → NPPES registry of every US healthcare provider and
                     organization; pairs with CMSOpenPaymentsTool, whose
                     records are keyed by NPI with no way to resolve who
                     that NPI actually is

ICD-11 is intentionally not added here even though this same service hosts
an icd11_codes table: ICDTool already covers ICD-11 via the authoritative
WHO API, so adding it through this backend would just duplicate that
capability under a different, less authoritative source.

API: https://clinicaltables.nlm.nih.gov/api/<table>/v3/search
Response shape: [total_count, codes, extra_fields_hash_or_null, display_arrays]
"""

import requests
from typing import Any, Dict, List
from urllib.parse import urljoin

from .base_tool import BaseTool
from .tool_registry import register_tool

CLINICAL_TABLES_BASE_URL = "https://clinicaltables.nlm.nih.gov/api/"


@register_tool("ClinicalTablesTool")
class ClinicalTablesTool(BaseTool):
    """Autocomplete/search over NLM Clinical Tables (drugs, conditions, diseases)."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = CLINICAL_TABLES_BASE_URL
        self.timeout = 30

    def _make_request(self, endpoint: str, params: Dict[str, Any]) -> Any:
        url = urljoin(self.base_url, endpoint)
        try:
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to query Clinical Tables API: {e}",
                "endpoint": endpoint,
            }
        except ValueError as e:
            return {
                "status": "error",
                "error": f"Invalid JSON from Clinical Tables API: {e}",
                "endpoint": endpoint,
            }

    @staticmethod
    def _is_api_error(api_response: Any) -> bool:
        return isinstance(api_response, dict) and "error" in api_response

    def _parse(
        self,
        api_response: Any,
        display_fields: List[str],
        extra_fields: List[str],
    ) -> Dict[str, Any]:
        """Parse [total, codes, extra_hash, display_arrays] into row dicts."""
        if not isinstance(api_response, list) or len(api_response) < 4:
            return {
                "status": "error",
                "error": "Invalid API response format",
                "raw_response": api_response,
            }

        total_count = api_response[0]
        codes = api_response[1] or []
        extra_hash = api_response[2] if isinstance(api_response[2], dict) else {}
        display_arrays = api_response[3] or []

        results = []
        for i, code in enumerate(codes):
            row: Dict[str, Any] = {"code": code}
            if i < len(display_arrays) and display_arrays[i]:
                for field_name, value in zip(display_fields, display_arrays[i]):
                    row[field_name] = value
            for field_name in extra_fields:
                values = extra_hash.get(field_name)
                if isinstance(values, list) and i < len(values):
                    row[field_name] = values[i]
            results.append(row)

        return {"total_count": total_count, "count": len(results), "results": results}

    @staticmethod
    def _validate_pagination(arguments: Dict[str, Any], max_cap: int):
        """Validate official count/offset controls and the 7,500-result window."""
        max_results = arguments.get("max_results", 20)
        offset = arguments.get("offset", 0)
        if (
            isinstance(max_results, bool)
            or not isinstance(max_results, int)
            or not 1 <= max_results <= max_cap
        ):
            return {
                "status": "error",
                "error": f"max_results must be an integer between 1 and {max_cap}",
                "parameter": "max_results",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
                "parameter": "offset",
            }
        if offset + max_results > 7500:
            return {
                "status": "error",
                "error": (
                    "offset + max_results must not exceed the Clinical Tables "
                    "retrieval limit of 7500"
                ),
                "parameter": "offset",
            }
        return offset, max_results

    @staticmethod
    def _pagination_metadata(parsed, offset: int, max_results: int):
        """Expose exact page continuation and upstream window truncation."""
        try:
            total = int(parsed.get("total_count", 0))
        except (TypeError, ValueError):
            total = parsed.get("count", 0)
        returned_count = parsed.get("count", 0)
        accessible = min(total, 7500)
        has_more = offset + returned_count < accessible
        upstream_truncated = total > accessible
        return {
            "total_results": total,
            "accessible_results": accessible,
            "upstream_truncated": upstream_truncated,
            "returned_count": returned_count,
            "offset": offset,
            "max_results": max_results,
            "has_more": has_more,
            "next_offset": offset + returned_count
            if returned_count and has_more
            else None,
            "truncated": has_more or upstream_truncated,
            "result_set_complete": not has_more and not upstream_truncated,
            "warning": (
                "NLM Clinical Tables limits retrieval to the first 7500 matches; "
                "refine the search to reach records outside that window."
                if upstream_truncated
                else None
            ),
        }

    def _search(
        self,
        endpoint: str,
        arguments: Dict[str, Any],
        display_fields: List[str],
        extra_fields: List[str],
        send_df: bool = True,
        max_cap: int = 500,
    ) -> Dict[str, Any]:
        terms = str(arguments.get("terms", "")).strip()
        if not terms:
            return {"status": "error", "error": "terms parameter is required"}

        pagination_args = self._validate_pagination(arguments, max_cap)
        if isinstance(pagination_args, dict):
            return pagination_args
        offset, max_results = pagination_args
        params: Dict[str, Any] = {
            "terms": terms,
            "count": max_results,
            "offset": offset,
        }
        # Some tables (e.g. disease_names) only populate their name via the default
        # display column and return blanks when an explicit df is requested; for
        # those we omit df and label the default column with display_fields[0].
        if send_df:
            params["df"] = ",".join(display_fields)
        if extra_fields:
            params["ef"] = ",".join(extra_fields)

        api_response = self._make_request(f"{endpoint}/v3/search", params)
        if self._is_api_error(api_response):
            return api_response

        parsed = self._parse(api_response, display_fields, extra_fields)
        if parsed.get("status") == "error":
            return parsed
        parsed["search_terms"] = terms
        return {
            "status": "success",
            "data": parsed,
            "metadata": self._pagination_metadata(parsed, offset, max_results),
        }

    def _search_rxterms(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Drug-name autocomplete with available strengths/forms and RxCUIs."""
        return self._search(
            "rxterms",
            arguments,
            display_fields=["DISPLAY_NAME", "STRENGTHS_AND_FORMS"],
            extra_fields=["STRENGTHS_AND_FORMS", "RXCUIS"],
        )

    def _search_conditions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Patient problem-list autocomplete with ICD-10-CM/ICD-9 crosswalk.

        The crosswalk is the named purpose, so it carries the readable target
        of each mapping and not only the opaque code: ``icd10cm`` is the
        structured [{code, name}] list the endpoint answers alongside the flat
        ``icd10cm_codes`` (e.g. J45.909 -> "Unspecified asthma, uncomplicated"),
        and ``term_icd9_text`` is the ICD-9 descriptor beside ``term_icd9_code``.
        Without them a caller gets a bare code and cannot tell which condition
        it maps to without a second lookup.
        """
        return self._search(
            "conditions",
            arguments,
            display_fields=["primary_name", "consumer_name"],
            extra_fields=[
                "icd10cm",
                "icd10cm_codes",
                "term_icd9_code",
                "term_icd9_text",
            ],
        )

    def _search_disease_names(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Disease-name autocomplete; the code field is the UMLS CUI."""
        return self._search(
            "disease_names",
            arguments,
            display_fields=["primary_name"],
            extra_fields=[],
            send_df=False,
        )

    def _search_hcpcs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """US procedure/durable-medical-equipment billing code autocomplete.

        The default ``display`` column is an abbreviated short descriptor
        (e.g. "Inj daptomycin (xellia)"); the endpoint also answers
        ``long_desc``, the official full HCPCS descriptor that disambiguates
        the code ("Injection, daptomycin (xellia), not therapeutically
        equivalent to j0878 or j0872, 1 mg"), and ``obsolete``, which says
        whether the code is still valid for billing. Both are surfaced so a
        caller is not left with a cryptic abbreviation of unknown currency.
        """
        return self._search(
            "hcpcs",
            arguments,
            display_fields=["code", "display"],
            extra_fields=["long_desc", "obsolete"],
        )

    def _search_star_alleles(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Pharmacogenomic star allele autocomplete (e.g. CYP2D6*4).

        The table's second default column is always empty in every sample
        checked; labeled 'unused' rather than a guessed name.
        """
        return self._search(
            "star_alleles",
            arguments,
            display_fields=[
                "allele",
                "unused",
                "nucleotide_change",
                "alternate_name",
                "protein_change",
            ],
            extra_fields=[],
            send_df=False,
        )

    def _search_npi(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """NPPES registry search for a US healthcare provider or organization."""
        is_org = bool(arguments.get("organization"))
        table = "npi_org" if is_org else "npi_idv"
        extra_fields = ["name.full", "NPI", "provider_type", "addr_practice.full"]
        result = self._search(
            table,
            arguments,
            display_fields=[],
            extra_fields=extra_fields,
            send_df=False,
        )
        # `is_organization` is declared in clinical_tables_tools.json and is
        # the only thing in a row that says which registry answered -- an
        # individual and an organisation come back with the same keys
        # otherwise. #824 moved the payload under `data`, so this condition
        # ("results" at the top level) stopped matching and the field was
        # silently never stamped: declared, documented, and absent from every
        # NPIProvider_search reply since. The only test that checked it lives
        # in tests/tools/, which runs on workflow_dispatch alone, so nothing
        # reported it.
        payload = result.get("data") if isinstance(result, dict) else None
        if not isinstance(payload, dict):
            payload = result if isinstance(result, dict) else {}
        rows = payload.get("results")
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict):
                    row["is_organization"] = is_org
        return result

    _OPERATION_MAP = {
        "RxTerms_search": "_search_rxterms",
        "HealthConditions_search": "_search_conditions",
        "DiseaseNames_search": "_search_disease_names",
        "HCPCS_search": "_search_hcpcs",
        "StarAlleles_search": "_search_star_alleles",
        "NPIProvider_search": "_search_npi",
    }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        tool_name = self.tool_config.get("name", "")
        for key, method_name in self._OPERATION_MAP.items():
            if key in tool_name:
                return getattr(self, method_name)(arguments)
        return {"status": "error", "error": f"Unknown operation for tool: {tool_name}"}
