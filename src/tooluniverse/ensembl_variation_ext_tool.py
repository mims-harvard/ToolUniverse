# ensembl_variation_ext_tool.py
"""
Ensembl Variation Extended tool for ToolUniverse.

Provides variant population frequency data and detailed variant records
from Ensembl, complementing the existing VEP and basic variation tools.

API: https://rest.ensembl.org
No authentication required.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool
from .http_utils import upstream_reason_suffix

ENSEMBL_BASE_URL = "https://rest.ensembl.org"
ENSEMBL_HEADERS = {"User-Agent": "ToolUniverse/1.0", "Accept": "application/json"}


@register_tool("EnsemblVariationExtTool")
class EnsemblVariationExtTool(BaseTool):
    """
    Tool for querying Ensembl variant population frequencies and detailed variant info.

    Supports:
    - Allele frequency data across gnomAD and 1000 Genomes populations
    - Detailed variant records with consequences, synonyms, and evidence

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 90)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "population_frequencies")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Ensembl Variation API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Ensembl API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to Ensembl REST API"}
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            return {
                "status": "error",
                "error": f"Ensembl API HTTP {status}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "population_frequencies":
            return self._get_population_frequencies(arguments)
        elif self.endpoint == "variant_detail":
            return self._get_variant_detail(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _get_population_frequencies(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get allele frequencies across global populations."""
        variant_id = arguments.get("variant_id", "")
        species = arguments.get("species", "human")

        if not variant_id:
            return {
                "status": "error",
                "error": "variant_id is required (e.g., 'rs429358').",
            }

        url = f"{ENSEMBL_BASE_URL}/variation/{species}/{variant_id}"
        response = requests.get(
            url,
            params={"pops": "1", "content-type": "application/json"},
            headers=ENSEMBL_HEADERS,
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()

        # Extract location info from mappings
        location = {}
        mappings = data.get("mappings", [])
        if mappings:
            m = mappings[0]
            location = {
                "chromosome": m.get("seq_region_name"),
                "start": m.get("start"),
                "allele_string": m.get("allele_string"),
                "assembly": m.get("assembly_name"),
            }

        # No `count` key here: Ensembl publishes no sample size or allele-number
        # denominator, so the one this used to emit was null on every row and
        # read as "measured, size unknown" beside a populated `allele_count`.
        # (rs4244285 probe: 148 entries, `count` present in 0.) `allele_count`
        # stays nullable -- the 2 TOPMed rows that omit it are real missing data.
        populations = []
        for pop in data.get("populations", []):
            populations.append(
                {
                    "population": pop.get("population"),
                    "allele": pop.get("allele"),
                    "frequency": pop.get("frequency"),
                    "allele_count": pop.get("allele_count"),
                }
            )

        # Get unique population names
        unique_pops = set(p.get("population", "") for p in populations)

        return {
            "status": "success",
            "data": {
                "variant_id": data.get("name"),
                "most_severe_consequence": data.get("most_severe_consequence"),
                "source": data.get("source"),
                "location": location,
                "populations": populations,
            },
            "metadata": {
                "source": "Ensembl REST API (rest.ensembl.org)",
                "total_population_entries": len(populations),
                "unique_populations": len(unique_pops),
            },
        }

    def _get_variant_detail(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed variant information."""
        variant_id = arguments.get("variant_id", "")
        species = arguments.get("species", "human")

        if not variant_id:
            return {
                "status": "error",
                "error": "variant_id is required (e.g., 'rs429358').",
            }

        url = f"{ENSEMBL_BASE_URL}/variation/{species}/{variant_id}"
        response = requests.get(
            url,
            params={"content-type": "application/json"},
            headers=ENSEMBL_HEADERS,
            timeout=self.timeout,
        )
        response.raise_for_status()
        data = response.json()

        # Extract mappings. `coord_system` (chromosome/scaffold) and the
        # per-mapping `ancestral_allele` are part of the "allele mappings" the
        # description promises; both were dropped.
        mappings = []
        for m in data.get("mappings", []):
            mappings.append(
                {
                    "seq_region_name": m.get("seq_region_name"),
                    "start": m.get("start"),
                    "end": m.get("end"),
                    "allele_string": m.get("allele_string"),
                    "strand": m.get("strand"),
                    "assembly_name": m.get("assembly_name"),
                    "coord_system": m.get("coord_system"),
                    "ancestral_allele": m.get("ancestral_allele"),
                }
            )

        synonyms = data.get("synonyms", [])

        # Ensembl publishes the ancestral allele per mapping, not at the top
        # level of the variation record. Reading `data["ancestral_allele"]`
        # returned null on every call although the value was present on the
        # mapping, so surface the first mapping that carries one.
        ancestral_allele = next(
            (m["ancestral_allele"] for m in mappings if m.get("ancestral_allele")),
            None,
        )

        return {
            "status": "success",
            "data": {
                "name": data.get("name"),
                "source": data.get("source"),
                "most_severe_consequence": data.get("most_severe_consequence"),
                "var_class": data.get("var_class"),
                "ambiguity": data.get("ambiguity"),
                "ancestral_allele": ancestral_allele,
                "minor_allele": data.get("minor_allele"),
                "MAF": data.get("MAF"),
                "synonyms": synonyms,
                "mappings": mappings,
                "evidence": data.get("evidence", []),
                "clinical_significance": data.get("clinical_significance", []),
            },
            "metadata": {
                "source": "Ensembl REST API (rest.ensembl.org)",
                "total_synonyms": len(synonyms),
                "total_mappings": len(mappings),
            },
        }
