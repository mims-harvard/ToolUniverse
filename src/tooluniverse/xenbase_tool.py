"""
Xenbase Tool - Xenopus (Frog) Model Organism Database

Provides access to Xenopus gene data through the Alliance of Genome Resources
API. Xenbase is the primary database for Xenopus tropicalis and Xenopus laevis
genetics, genomics, and developmental biology.

Note: Xenbase does not have a public REST/JSON API. Data is accessed through
the Alliance of Genome Resources (alliancegenome.org) which aggregates Xenbase
data alongside other model organism databases.

Supported species:
- Xenopus tropicalis (NCBITaxon:8364) - Western clawed frog
- Xenopus laevis (NCBITaxon:8355) - African clawed frog

API: https://www.alliancegenome.org/api
No authentication required.

Reference: Fisher et al., Nucl. Acids Res. 2023 (Xenbase)
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .species_forms import OneOf, species_params
from .tool_registry import register_tool


ALLIANCE_BASE = "https://www.alliancegenome.org/api"
XENOPUS_TAXON_IDS = ["NCBITaxon:8364", "NCBITaxon:8355"]

# Xenbase holds the two frogs and nothing else, so a caller who names the genus
# or asks for both is asking for no filter, not for a species the tool refuses.
BOTH_FROGS = ("both", "all", "Xenopus", "Xenopus sp.", "Xenopus spp.", "frog", "frogs")


@register_tool("XenbaseTool")
class XenbaseTool(BaseTool):
    """
    Tool for querying Xenopus gene data via the Alliance of Genome Resources.

    Supported operations:
    - search_genes: Search Xenopus genes by name/symbol
    - get_gene: Get detailed gene information by Xenbase gene ID
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = 30
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "search_genes"
        )

    @species_params(
        species=OneOf(
            {"Xenopus tropicalis": "tropicalis", "Xenopus laevis": "laevis"},
            "tropicalis",
            "laevis",
            *BOTH_FROGS,
        )
    )
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Xenbase/Alliance API call."""
        try:
            if self.endpoint_type == "search_genes":
                return self._search_genes(arguments)
            elif self.endpoint_type == "get_gene":
                return self._get_gene(arguments)
            else:
                return {
                    "status": "error",
                    "error": f"Unknown endpoint type: {self.endpoint_type}",
                }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Xenbase API request timed out"}
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Alliance API for Xenbase data",
            }
        except Exception as e:
            return {"status": "error", "error": f"Xenbase API error: {str(e)}"}

    def _search_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for Xenopus genes by name or symbol."""
        query = arguments.get("query") or arguments.get("gene_name", "")
        if not query:
            return {"status": "error", "error": "Missing required parameter: query"}

        limit = arguments.get("limit", 10)
        species = arguments.get("species", "")

        # Map species names to taxon IDs
        taxon_filter = None
        if species:
            species_lower = species.lower()
            if "tropicalis" in species_lower or "8364" in species_lower:
                taxon_filter = "NCBITaxon:8364"
            elif "laevis" in species_lower or "8355" in species_lower:
                taxon_filter = "NCBITaxon:8355"

        # The Alliance API no longer honours a `category=gene` query param (it
        # returns zero results) and the gene id is now in `curie` (was
        # `primaryKey`). Fetch unfiltered and keep Xenbase gene hits client-side.
        url = f"{ALLIANCE_BASE}/search"
        params = {"q": query, "limit": max(int(limit) * 5, 25)}

        resp = requests.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()

        results = []
        for r in data.get("results", []):
            if r.get("category") != "gene_search_result":
                continue
            pk = r.get("curie", "")
            sp = r.get("species", "")
            if not pk.startswith("Xenbase:"):
                continue
            if taxon_filter and taxon_filter not in str(r.get("taxonId", "")):
                # Filter by species name in text if taxonId not present
                if taxon_filter == "NCBITaxon:8364" and "tropicalis" not in sp.lower():
                    continue
                if taxon_filter == "NCBITaxon:8355" and "laevis" not in sp.lower():
                    continue

            synonyms = r.get("synonyms") or []
            results.append(
                {
                    "gene_id": pk,
                    "symbol": r.get("symbol"),
                    "name": r.get("name"),
                    "species": sp,
                    "synonyms": synonyms,
                    "synonyms_count": len(synonyms),
                }
            )
            if len(results) >= int(limit):
                break

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "query": query,
                "total_alliance_results": data.get("total", 0),
                "xenbase_results": len(results),
            },
        }

    def _get_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed gene information by Xenbase gene ID."""
        gene_id = arguments.get("gene_id", "")
        if not gene_id:
            return {"status": "error", "error": "Missing required parameter: gene_id"}

        # Ensure Xenbase: prefix
        if not gene_id.startswith("Xenbase:"):
            gene_id = f"Xenbase:{gene_id}"

        url = f"{ALLIANCE_BASE}/gene/{gene_id}"
        resp = requests.get(
            url, headers={"Accept": "application/json"}, timeout=self.timeout
        )
        # Alliance answers an unknown gene with HTTP 400 ("No gene found with ID"),
        # older deployments with 404.
        if resp.status_code in (400, 404):
            return {"status": "error", "error": f"Gene not found: {gene_id}"}
        resp.raise_for_status()
        payload = resp.json()

        # The Alliance API nests the record under "gene" (with displayText-wrapped
        # labels); reading the top level returned every field as null. Fall back to
        # the payload itself in case the older flat schema comes back.
        data = payload.get("gene") or payload

        def text(value):
            if isinstance(value, dict):
                return value.get("displayText") or value.get("formatText")
            return value

        taxon = data.get("taxon") or {}
        species = taxon.get("species") or {}
        provider = data.get("dataProvider")
        if isinstance(provider, dict):
            provider = provider.get("abbreviation")

        location = None
        locations = (
            data.get("geneGenomicLocationAssociations")
            or data.get("genomeLocations")
            or []
        )
        if locations:
            loc = locations[0]
            component = loc.get("geneGenomicLocationAssociationObject") or {}
            location = {
                "chromosome": component.get("name") or loc.get("chromosome"),
                "start": loc.get("start"),
                "end": loc.get("end"),
                "strand": loc.get("strand"),
                "assembly": (species.get("genomeAssembly") or {}).get(
                    "primaryExternalId"
                )
                or loc.get("assembly"),
            }

        xenbase_url = data.get("modCrossRefCompleteUrl")
        cross_references = {}
        raw_refs = data.get("crossReferences")
        if isinstance(raw_refs, list):
            for ref in raw_refs:
                curie = ref.get("referencedCurie") or ""
                prefix, _, local_id = curie.partition(":")
                page = ref.get("resourceDescriptorPage") or {}
                template = page.get("urlTemplate")
                if prefix == "Xenbase" and page.get("name") == "gene" and template:
                    xenbase_url = xenbase_url or template.replace("[%s]", local_id)
                elif prefix and local_id:
                    cross_references.setdefault(prefix, []).append(local_id)
        else:
            cross_references = {
                k: v for k, v in (data.get("crossReferenceMap") or {}).items() if v
            }

        # The functional synopsis is in relatedNotes[].freeText keyed by
        # noteType.name ("automated_gene_description"), not in the
        # geneSynopsis/automatedGeneSynopsis keys this tool used to read: the
        # current Alliance gene record carries neither, so both declared
        # fields came back null for every gene while the description sat
        # unread in the same payload. Read the notes; keep the old flat keys
        # as a fallback for an older schema.
        notes_by_type: Dict[str, str] = {}
        for note in data.get("relatedNotes") or []:
            if not isinstance(note, dict):
                continue
            note_type = (note.get("noteType") or {}).get("name")
            free_text = note.get("freeText")
            if note_type and free_text and note_type not in notes_by_type:
                notes_by_type[note_type] = free_text
        automated_gene_synopsis = data.get(
            "automatedGeneSynopsis"
        ) or notes_by_type.get("automated_gene_description")
        gene_synopsis = (
            data.get("geneSynopsis")
            or notes_by_type.get("gene_description")
            or notes_by_type.get("curated_gene_description")
        )

        gene_type = data.get("geneType") or data.get("soTerm") or {}
        result = {
            "gene_id": data.get("primaryExternalId") or data.get("id"),
            "symbol": text(data.get("geneSymbol")) or data.get("symbol"),
            "name": text(data.get("geneFullName")) or data.get("name"),
            "species": {
                "name": taxon.get("name") or species.get("fullName"),
                "short_name": species.get("displayName")
                or species.get("abbreviation")
                or taxon.get("shortName"),
                "taxon_id": taxon.get("curie") or taxon.get("taxonId"),
                "data_provider": provider,
            },
            "synonyms": [
                text(x)
                for x in (data.get("geneSynonyms") or data.get("synonyms") or [])
            ],
            "gene_synopsis": gene_synopsis,
            "automated_gene_synopsis": automated_gene_synopsis,
            "so_term": gene_type.get("name") if gene_type else None,
            "genomic_location": location,
            "xenbase_url": xenbase_url,
            "cross_references": cross_references,
        }

        return {"status": "success", "data": result}
