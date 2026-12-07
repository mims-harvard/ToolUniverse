# eggnog_tool.py
"""
eggNOG orthology / functional gene-family tool for ToolUniverse.

eggNOG (http://eggnog5.embl.de) is a database of orthologous groups (OGs)
and their functional annotation, built across thousands of genomes at many
taxonomic levels. It is the source of the COG / KOG / arCOG families and of
precomputed GO, KEGG and Pfam annotation summarised per orthologous group.

This wraps the public eggNOG 5.0 web API at eggnogapi5.embl.de. The API is
over plain HTTP, serves JSON, and needs no authentication.

Covered here (per-OG lookup by eggNOG group identifier):
  * meta_search  -> group overview: functional category, member/species
                    counts, sample members, one row per taxonomic level.
  * nog_data     -> GO terms, KEGG orthologs/pathways and Pfam domains
                    enriched across the members of the group.

Not covered: the eggNOG-mapper sequence-annotation service, which requires
uploading sequences and polling an asynchronous job rather than a simple
lookup. The free-text / sequence-id search of the website is also not wrapped
because that endpoint returns a server error for non-identifier queries.
"""

from typing import Dict, Any
import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

EGGNOG_BASE_URL = "http://eggnogapi5.embl.de"

# Browser-like UA; the embl.de hosts answer automated clients but we present a
# normal User-Agent for consistency with the other HTTP tools.
_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("EggNOGTool")
class EggNOGTool(BaseTool):
    """Look up an eggNOG orthologous group by its identifier.

    One class, two operations selected by ``fields.operation`` in the tool
    config (callers never pass ``operation``):

    * ``get_og_summary``     -> POST /meta_search
    * ``get_og_annotations`` -> GET  /nog_data/json/go_terms,kegg,domains/<og>
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "get_og_summary")
        self.headers = {"User-Agent": _USER_AGENT}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the eggNOG API call, returning an error dict on any failure."""
        try:
            if self.operation == "get_og_summary":
                return self._get_og_summary(arguments)
            elif self.operation == "get_og_annotations":
                return self._get_og_annotations(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"eggNOG API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to eggNOG API (eggnogapi5.embl.de).",
            }
        except Exception as e:  # noqa: BLE001 - surface as error dict, never raise
            return {
                "status": "error",
                "error": f"Unexpected error querying eggNOG: {str(e)}",
            }

    @staticmethod
    def _clean_og_id(arguments: Dict[str, Any]) -> str:
        return str(arguments.get("og_id", "")).strip()

    def _get_og_summary(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Group overview via /meta_search, one match per taxonomic level."""
        og_id = self._clean_og_id(arguments)
        if not og_id:
            return {"status": "error", "error": "Missing required parameter: og_id"}

        payload = {
            "desc": "",
            "seqid": "",
            "target_species": "",
            "level": "",
            "nognames": og_id,
            "page": 1,
        }
        response = requests.post(
            f"{EGGNOG_BASE_URL}/meta_search",
            json=payload,
            headers=self.headers,
            timeout=self.timeout,
        )
        if response.status_code != 200:
            return {
                "status": "error",
                "error": (
                    f"eggNOG group '{og_id}' not found or server error "
                    f"(HTTP {response.status_code}). Provide a valid eggNOG OG "
                    f"id such as COG0001, KOG0001, arCOG00001 or ENOG502QPQT."
                ),
            }
        try:
            data = response.json()
        except ValueError:
            return {
                "status": "error",
                "error": f"eggNOG returned a non-JSON response for '{og_id}'.",
            }

        matches = data.get("matches", [])
        if not matches:
            return {
                "status": "error",
                "error": f"No eggNOG orthologous group matched id '{og_id}'.",
            }
        return {
            "status": "success",
            "og_id": og_id,
            "num_levels": len(matches),
            "matches": matches,
        }

    def _get_og_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """GO / KEGG / Pfam annotation of a group via /nog_data."""
        og_id = self._clean_og_id(arguments)
        if not og_id:
            return {"status": "error", "error": "Missing required parameter: og_id"}

        response = requests.get(
            f"{EGGNOG_BASE_URL}/nog_data/json/go_terms,kegg,domains/{og_id}",
            headers=self.headers,
            timeout=self.timeout,
        )
        if response.status_code != 200:
            return {
                "status": "error",
                "error": (
                    f"eggNOG group '{og_id}' not found or server error "
                    f"(HTTP {response.status_code}). Provide a valid eggNOG OG "
                    f"id such as COG0001, KOG0001, arCOG00001 or ENOG502QPQT."
                ),
            }
        try:
            data = response.json()
        except ValueError:
            return {
                "status": "error",
                "error": f"eggNOG returned a non-JSON response for '{og_id}'.",
            }

        return {
            "status": "success",
            "og_id": og_id,
            "go_terms": data.get("go_terms", {}),
            "go_header": data.get("go_header", []),
            "kegg_pathways": data.get("kegg_pathways", []),
            "kegg_header": data.get("kegg_header", []),
            "domains": data.get("domains", {}),
            "dom_header": data.get("dom_header", []),
        }
