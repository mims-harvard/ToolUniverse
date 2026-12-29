# ebi_taxonomy_tool.py
"""
EBI Taxonomy REST API tool for ToolUniverse.

The EBI Taxonomy service provides access to the NCBI Taxonomy database
through a RESTful interface. It supports lookup by taxonomy ID, scientific
name, common name, and provides name suggestions for search/submission.

API: https://www.ebi.ac.uk/ena/taxonomy/rest
No authentication required.
"""

import re
import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .http_utils import quote_value
from .species_forms import TAXID, species_params
from .tool_registry import register_tool

EBI_TAXONOMY_BASE = "https://www.ebi.ac.uk/ena/taxonomy/rest"


@register_tool("EBITaxonomyTool")
class EBITaxonomyTool(BaseTool):
    """
    Tool for querying the EBI Taxonomy REST API.

    Provides taxonomy lookup by ID, scientific name, common/any name,
    and name suggestion for search or submission. Returns taxonomic
    classification including lineage, rank, division, and genetic codes.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "tax_by_id"
        )

    @species_params(tax_id=TAXID)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the EBI Taxonomy API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"EBI Taxonomy API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to EBI Taxonomy API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"EBI Taxonomy API HTTP error: {e.response.status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying EBI Taxonomy: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to the appropriate EBI Taxonomy endpoint."""
        endpoint_type = self.endpoint_type

        if endpoint_type == "tax_by_id":
            return self._get_by_tax_id(arguments)
        elif endpoint_type == "tax_by_scientific_name":
            return self._get_by_scientific_name(arguments)
        elif endpoint_type == "tax_by_any_name":
            return self._get_by_any_name(arguments)
        elif endpoint_type == "tax_suggest":
            return self._get_suggestions(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown endpoint type: {endpoint_type}",
            }

    def _get_by_tax_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get taxonomy information by NCBI Taxonomy ID."""
        tax_id = arguments.get("tax_id", "")
        if not tax_id:
            return {"status": "error", "error": "tax_id parameter is required"}

        url = f"{EBI_TAXONOMY_BASE}/tax-id/{tax_id}"
        response = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        response.raise_for_status()
        data = response.json()

        return {
            "status": "success",
            "data": {
                "tax_id": data.get("taxId"),
                "scientific_name": data.get("scientificName"),
                "common_name": data.get("commonName"),
                "rank": data.get("rank"),
                "division": data.get("division"),
                "lineage": data.get("lineage"),
                "genetic_code": data.get("geneticCode"),
                "mitochondrial_genetic_code": data.get("mitochondrialGeneticCode"),
                "authority": data.get("authority"),
                "other_names": data.get("otherNames", []),
                "submittable": data.get("submittable"),
                "binomial": data.get("binomial"),
                "formal_name": data.get("formalName"),
                "metagenome": data.get("metagenome"),
            },
            "metadata": {
                "query_tax_id": str(tax_id),
                "source": "EBI Taxonomy REST API",
            },
        }

    def _get_by_scientific_name(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get taxonomy information by scientific name."""
        name = arguments.get("scientific_name", "")
        if not name:
            return {"status": "error", "error": "scientific_name parameter is required"}

        # ENA indexes full binomials only, so the abbreviated genus form
        # clinicians write ("K. pneumoniae") returns an ordinary empty
        # success -- identical to a species that genuinely is not in the
        # database. The genus letter cannot be expanded unambiguously
        # ("K." is Klebsiella, Klebsormidium, Kluyveromyces, ...), so reject
        # it rather than guess.
        abbreviated = re.match(r"^([A-Z])\.\s*(\S.*)$", str(name).strip())
        if abbreviated:
            return {
                "status": "error",
                "error": (
                    f"'{name}' abbreviates the genus to "
                    f"'{abbreviated.group(1)}.'. ENA taxonomy indexes full "
                    f"binomials only, so this matches nothing — re-send it "
                    f"with the genus spelled out (e.g. 'Klebsiella pneumoniae' "
                    f"rather than 'K. pneumoniae'). If you do not know which "
                    f"genus '{abbreviated.group(1)}.' stands for, search on "
                    f"'{abbreviated.group(2)}' with EBITaxonomy_search_by_name "
                    f"or EBITaxonomy_suggest."
                ),
            }

        url = f"{EBI_TAXONOMY_BASE}/scientific-name/{quote_value(name)}"
        response = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        response.raise_for_status()
        data = response.json()

        results = data if isinstance(data, list) else [data]
        items = []
        for item in results:
            items.append(
                {
                    "tax_id": item.get("taxId"),
                    "scientific_name": item.get("scientificName"),
                    "common_name": item.get("commonName"),
                    "rank": item.get("rank"),
                    "division": item.get("division"),
                    "lineage": item.get("lineage"),
                    "genetic_code": item.get("geneticCode"),
                    "mitochondrial_genetic_code": item.get("mitochondrialGeneticCode"),
                    "authority": item.get("authority"),
                    "other_names": item.get("otherNames", []),
                    "submittable": item.get("submittable"),
                    "binomial": item.get("binomial"),
                    "formal_name": item.get("formalName"),
                    "metagenome": item.get("metagenome"),
                }
            )

        return {
            "status": "success",
            "data": items,
            "metadata": {
                "total_results": len(items),
                "query_name": name,
                "source": "EBI Taxonomy REST API",
            },
        }

    def _get_by_any_name(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get taxonomy by any name (scientific, common, synonym)."""
        name = arguments.get("name", "")
        if not name:
            return {"status": "error", "error": "name parameter is required"}

        url = f"{EBI_TAXONOMY_BASE}/any-name/{quote_value(name)}"
        response = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        response.raise_for_status()
        data = response.json()

        results = data if isinstance(data, list) else [data]
        items = []
        for item in results:
            items.append(
                {
                    "tax_id": item.get("taxId"),
                    "scientific_name": item.get("scientificName"),
                    "common_name": item.get("commonName"),
                    "rank": item.get("rank"),
                    "division": item.get("division"),
                    "lineage": item.get("lineage"),
                    "genetic_code": item.get("geneticCode"),
                    "mitochondrial_genetic_code": item.get("mitochondrialGeneticCode"),
                    "authority": item.get("authority"),
                    "other_names": item.get("otherNames", []),
                    "submittable": item.get("submittable"),
                    "binomial": item.get("binomial"),
                    "formal_name": item.get("formalName"),
                    "metagenome": item.get("metagenome"),
                }
            )

        return {
            "status": "success",
            "data": items,
            "metadata": {
                "total_results": len(items),
                "query_name": name,
                "source": "EBI Taxonomy REST API",
            },
        }

    def _get_suggestions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get taxonomy name suggestions for search."""
        query = arguments.get("query", "")
        if not query:
            return {"status": "error", "error": "query parameter is required"}

        url = f"{EBI_TAXONOMY_BASE}/suggest-for-search/{quote_value(query)}"
        response = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        response.raise_for_status()
        data = response.json()

        # The suggest-for-search endpoint answers a narrower record than the
        # tax-id / scientific-name / any-name lookups: it carries authority,
        # otherNames, binomial and the metagenome flag, but no `rank` and no
        # `displayName`. The previous mapping read `rank` and `displayName`
        # (returning null on every suggestion, since the endpoint never sends
        # them) and dropped the synonyms in `otherNames` -- which are exactly
        # what distinguishes one type-ahead candidate from another.
        results = data if isinstance(data, list) else [data]
        items = []
        for item in results:
            items.append(
                {
                    "tax_id": item.get("taxId"),
                    "scientific_name": item.get("scientificName"),
                    "common_name": item.get("commonName"),
                    "authority": item.get("authority"),
                    "other_names": item.get("otherNames", []),
                    "binomial": item.get("binomial"),
                    "metagenome": item.get("metagenome"),
                }
            )

        return {
            "status": "success",
            "data": items,
            "metadata": {
                "total_results": len(items),
                "query": query,
                "source": "EBI Taxonomy REST API",
            },
        }
