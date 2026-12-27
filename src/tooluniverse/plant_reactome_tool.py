# plant_reactome_tool.py
"""
Plant Reactome (Gramene) REST API tool for ToolUniverse.

Plant Reactome is a free, open-source, curated database of plant metabolic and
regulatory pathways. It is hosted by Gramene and provides pathway data for 140+
plant species including model organisms (Arabidopsis thaliana, Oryza sativa) and
major crop species.

API: https://plantreactome.gramene.org/ContentService/
No authentication required. Free for all use.
"""

import re
import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool

PLANT_REACTOME_BASE_URL = "https://plantreactome.gramene.org/ContentService"


@register_tool("PlantReactomeTool")
class PlantReactomeTool(BaseTool):
    """
    Tool for querying the Plant Reactome pathway database.

    Plant Reactome provides curated plant metabolic and regulatory pathways.
    Supports searching pathways, getting pathway details, and listing available
    species. Covers photosynthesis, carbon fixation, nitrogen metabolism,
    hormone signaling, secondary metabolites, and more.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.action = fields.get("action", "search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Plant Reactome API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Plant Reactome API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Plant Reactome API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else None
            if code == 404:
                # Plant Reactome's ContentService uses 404 (not an empty 200)
                # to signal "no matches" for /search/query, and "not found"
                # for a bad pathway_id/tax_id -- surface the query so a
                # zero-result search doesn't look like a broken request.
                query = arguments.get("query") or arguments.get(
                    "pathway_id", arguments.get("tax_id", "")
                )
                return {
                    "status": "error",
                    "error": f"No Plant Reactome results found for: {query}",
                }
            return {
                "status": "error",
                "error": f"Plant Reactome API HTTP error: {code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Plant Reactome: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate query method."""
        if self.action == "search":
            return self._search(arguments)
        elif self.action == "get_pathway":
            return self._get_pathway(arguments)
        elif self.action == "list_species":
            return self._list_species(arguments)
        elif self.action == "get_participants":
            return self._get_participants(arguments)
        elif self.action == "get_species_tree":
            return self._get_species_tree(arguments)
        else:
            return {"status": "error", "error": f"Unknown action: {self.action}"}

    @staticmethod
    def _strip_html(text: Optional[str]) -> Optional[str]:
        """Remove HTML tags (e.g. the <span class="highlighting"> markup the
        Reactome ContentService search endpoint wraps matched terms in)."""
        if not text:
            return text
        return re.sub(r"<[^>]+>", "", text)

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for plant pathways."""
        query = arguments.get("query", "")
        if not query:
            return {"status": "error", "error": "query parameter is required"}

        species = arguments.get("species")

        params = {
            "query": query,
            "cluster": "true",
        }
        if species:
            params["species"] = species

        url = f"{PLANT_REACTOME_BASE_URL}/search/query"
        try:
            response = requests.get(url, params=params, timeout=self.timeout)
            index_down = response.status_code >= 500
        except requests.exceptions.Timeout:
            index_down = True
        if index_down:
            return self._search_names(query, species)
        response.raise_for_status()

        data = response.json()

        # Flatten the grouped results into a list
        results = []
        groups = data.get("results", [])
        for group in groups:
            for entry in group.get("entries", []):
                results.append(
                    {
                        "stId": entry.get("stId", ""),
                        "name": self._strip_html(entry.get("name", "")),
                        "species": entry.get("species", [None]),
                        "exact_type": entry.get("exactType"),
                        "compartment_names": entry.get("compartmentNames"),
                    }
                )

        total = data.get("numberOfMatches")
        total_is_exact = isinstance(total, int) and not isinstance(total, bool)
        if not total_is_exact:
            total = None
        returned = len(results)
        truncated = total_is_exact and returned < total

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "Plant Reactome (Gramene)",
                "total_results": total,
                "total_results_is_exact": total_is_exact,
                "returned": returned,
                "upstream_row_count": data.get("rowCount"),
                "total_groups": data.get("numberOfGroups", len(groups)),
                "has_more": False,
                "next_page": None,
                "truncated": truncated or not total_is_exact,
                "upstream_truncated": truncated,
                "unreachable_results": total - returned if truncated else 0,
                "result_set_complete": total_is_exact and not truncated,
                "pagination_supported": False,
                "pagination_note": (
                    "Plant Reactome reports numberOfMatches but its search endpoint "
                    "does not honor page, pageSize, start, rows, or limit controls. "
                    "Only the upstream rowCount records are retrievable."
                ),
                "query": query,
            },
        }

    def _search_names(self, query: str, species: Optional[str]) -> Dict[str, Any]:
        """Match the query against pathway names, without the search index.

        The index answers HTTP 500 ("Solr exception") for every query since
        2026-12; the database behind it still lists the pathways of a species.
        """
        # Long words match without their ending: biosynthesis, biosynthetic.
        words = [
            w[:-3] if len(w) > 8 else w
            for w in re.split(r"[^a-z0-9]+", query.lower())
            if w
        ]
        if not words:
            return {
                "status": "error",
                "error": f"No letters or digits to look for in query {query!r}. "
                "Plant Reactome names its pathways in English.",
            }
        wanted = (species or "Oryza sativa").strip()
        response = requests.get(
            f"{PLANT_REACTOME_BASE_URL}/data/species/all", timeout=self.timeout
        )
        response.raise_for_status()
        tax_ids = {
            str(sp.get("displayName", "")).lower(): sp.get("taxId")
            for sp in response.json()
        }
        tax_id = tax_ids.get(wanted.lower())
        if not tax_id:
            return {
                "status": "error",
                "error": f"Plant Reactome has no species '{wanted}'. "
                "PlantReactome_list_species gives the names.",
            }
        response = requests.get(
            f"{PLANT_REACTOME_BASE_URL}/data/schema/Pathway/min",
            params={"species": tax_id, "page": 1, "offset": 20000},
            timeout=self.timeout,
        )
        response.raise_for_status()
        pathways = response.json()
        results = [
            {
                "stId": item.get("stId", ""),
                "name": item.get("displayName", ""),
                "species": [wanted],
                "exact_type": item.get("schemaClass"),
                "compartment_names": None,
            }
            for item in pathways
            if all(w in str(item.get("displayName", "")).lower() for w in words)
        ]
        note = (
            "Plant Reactome's search is out of order, so the words were looked for "
            f"in the names of the {len(pathways)} pathways of {wanted}. A pathway "
            "that mentions them only in its description is not found."
        )
        if not species:
            note += (
                " No species was given: rice is the curated species, and the "
                "pathways of the others carry the same number (R-OSA-1119312, "
                "R-ATH-1119312) where they exist. Give `species` to search another."
            )
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "Plant Reactome (Gramene)",
                "searched": "pathway names",
                "species_searched": wanted,
                "total_results": len(results),
                "total_results_is_exact": True,
                "returned": len(results),
                "has_more": False,
                "next_page": None,
                "truncated": False,
                "query": query,
                "note": note,
            },
        }

    def _get_pathway(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed pathway information."""
        pathway_id = arguments.get("pathway_id", "")
        if not pathway_id:
            return {"status": "error", "error": "pathway_id parameter is required"}

        url = f"{PLANT_REACTOME_BASE_URL}/data/query/{pathway_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()

        data = response.json()

        return {
            "status": "success",
            "data": data,
            "metadata": {
                "source": "Plant Reactome (Gramene)",
                "pathway_id": pathway_id,
            },
        }

    def _list_species(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List all available plant species."""
        url = f"{PLANT_REACTOME_BASE_URL}/data/species/all"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()

        data = response.json()

        species_list = []
        for sp in data:
            species_list.append(
                {
                    "dbId": sp.get("dbId"),
                    "displayName": sp.get("displayName", ""),
                    "taxId": sp.get("taxId"),
                    "abbreviation": sp.get("abbreviation"),
                }
            )

        return {
            "status": "success",
            "data": species_list,
            "metadata": {
                "source": "Plant Reactome (Gramene)",
                "total_species": len(species_list),
            },
        }

    def _get_participants(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List the gene/protein/molecule participants of a pathway or reaction."""
        pathway_id = arguments.get("pathway_id") or arguments.get("event_id") or ""
        pathway_id = pathway_id.strip() if isinstance(pathway_id, str) else ""
        if not pathway_id:
            return {"status": "error", "error": "pathway_id parameter is required"}

        url = f"{PLANT_REACTOME_BASE_URL}/data/participants/{pathway_id}"
        response = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        response.raise_for_status()

        data = response.json()
        if not isinstance(data, list):
            data = []

        participants = []
        for item in data:
            if not isinstance(item, dict):
                continue
            ref_entities = []
            for ref in item.get("refEntities") or []:
                if not isinstance(ref, dict):
                    continue
                ref_entities.append(
                    {
                        "identifier": ref.get("identifier"),
                        "display_name": ref.get("displayName"),
                        "gene_names": ref.get("geneName"),
                        "schema_class": ref.get("schemaClass"),
                        "url": ref.get("url"),
                    }
                )
            participants.append(
                {
                    "pe_db_id": item.get("peDbId"),
                    "display_name": item.get("displayName"),
                    "schema_class": item.get("schemaClass"),
                    "ref_entities": ref_entities,
                }
            )

        return {
            "status": "success",
            "data": participants,
            "metadata": {
                "source": "Plant Reactome (Gramene)",
                "pathway_id": pathway_id,
                "total_participants": len(participants),
            },
        }

    def _get_species_tree(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieve the full hierarchical pathway/event tree for a species by NCBI taxId."""
        tax_id = arguments.get("tax_id")
        if tax_id is None or (isinstance(tax_id, str) and not tax_id.strip()):
            return {
                "status": "error",
                "error": "tax_id parameter is required (NCBI taxonomy id, e.g. 4530 for Oryza sativa)",
            }
        tax_id = str(tax_id).strip()

        url = f"{PLANT_REACTOME_BASE_URL}/data/eventsHierarchy/{tax_id}"
        response = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        response.raise_for_status()

        data = response.json()
        if not isinstance(data, list):
            data = []

        return {
            "status": "success",
            "data": data,
            "metadata": {
                "source": "Plant Reactome (Gramene)",
                "tax_id": tax_id,
                "total_top_level_pathways": len(data),
            },
        }
