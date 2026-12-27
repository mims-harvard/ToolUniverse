"""
T3DB Tool - Toxin and Toxin-Target Database

Provides access to T3DB (www.t3db.ca) for toxin information including
chemical properties, targets, health effects, and mechanisms of toxicity.

API: https://www.t3db.ca/toxins/{id}.xml
No authentication required.

Reference: Wishart et al., Nucleic Acids Res. 2015
"""

import html
import re

import requests
import xmltodict
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool


T3DB_BASE = "https://www.t3db.ca"


def _toxins_in(page_html: str) -> list:
    """Toxins of a search page, each name read from the row of its own id."""
    toxins: Dict[str, Any] = {}
    # Every row starts where a new id is linked, up to the next new id.
    links = list(re.finditer(r'href="/toxins/(T3D\d+)"[^>]*>([^<]*)', page_html))
    first = {}
    for link in links:
        first.setdefault(link[1], link)
    starts = sorted(first.values(), key=lambda link: link.start())
    for link, following in zip(starts, starts[1:] + [None]):
        row = page_html[link.start() : following.start() if following else None]
        cell = re.search(r'<td class="name"[^>]*>(.*?)</td>', row, re.S)
        name = re.sub(r"<[^>]+>", "", cell[1]) if cell else None
        if not (name or "").strip():
            texts = [x[2].strip() for x in links if x[1] == link[1]]
            name = next((t for t in texts if t and t != link[1]), None)
        toxins[link[1]] = html.unescape(name).strip() if name else None
    return [{"id": tid, "name": name} for tid, name in toxins.items()]


@register_tool("T3DBTool")
class T3DBTool(BaseTool):
    """
    Tool for querying the Toxin and Toxin-Target Database (T3DB).

    Supported operations:
    - get_toxin: Get detailed toxin info by T3DB ID
    - search_toxins: Search toxins by name
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = 30
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "get_toxin"
        )
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": "ToolUniverse/1.0", "Accept": "application/xml"}
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if self.endpoint_type == "get_toxin":
                return self._get_toxin(arguments)
            elif self.endpoint_type == "search_toxins":
                return self._search_toxins(arguments)
            return {
                "status": "error",
                "error": f"Unknown endpoint: {self.endpoint_type}",
            }
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "T3DB API request timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to T3DB"}
        except Exception as e:
            return {"status": "error", "error": f"T3DB error: {str(e)}"}

    def _get_toxin(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        toxin_id = arguments.get("toxin_id") or arguments.get("id", "")
        if not toxin_id:
            return {
                "status": "error",
                "error": "toxin_id is required (e.g., 'T3D0001')",
            }

        if not toxin_id.startswith("T3D"):
            toxin_id = f"T3D{toxin_id.zfill(4)}"

        resp = self.session.get(
            f"{T3DB_BASE}/toxins/{toxin_id}.xml", timeout=self.timeout
        )
        if resp.status_code == 404:
            return {"status": "error", "error": f"Toxin {toxin_id} not found"}
        resp.raise_for_status()

        data = xmltodict.parse(resp.text)
        compound = data.get("compound", {})

        # Extract targets — T3DB stores targets as text with embedded UniProt IDs
        targets = []
        target_text = compound.get("target", "")
        if isinstance(target_text, str) and target_text.strip():
            # Parse "Protein Name (UniProt_ID)" patterns
            entries = re.findall(
                r"([^()\n]+?)\s*\(((?:[A-Z][A-Z0-9]{4}|A0A[A-Z0-9]{6})[0-9])\)",
                target_text,
            )
            for name, uniprot in entries:
                targets.append({"name": name.strip(), "uniprot_id": uniprot})
        elif isinstance(target_text, dict):
            targets.append(
                {
                    "name": target_text.get("name"),
                    "uniprot_id": target_text.get("uniprot-id"),
                }
            )

        return {
            "status": "success",
            "data": {
                "id": toxin_id,
                "name": compound.get("common-name"),
                "description": compound.get("description") or "",
                "cas": compound.get("cas"),
                "pubchem_id": compound.get("pubchem-id"),
                "formula": compound.get("chemical-formula"),
                "weight": compound.get("weight"),
                "route_of_exposure": compound.get("route-of-exposure"),
                "mechanism_of_toxicity": compound.get("mechanism-of-toxicity") or "",
                "health_effects": compound.get("health-effects") or "",
                "targets": targets,
            },
            "metadata": {"source": "T3DB", "toxin_id": toxin_id},
        }

    def _search_toxins(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = arguments.get("query") or arguments.get("name", "")
        if not query:
            return {"status": "error", "error": "query is required"}
        page = arguments.get("page") or 1
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return {"status": "error", "error": "page must be a positive integer"}

        # T3DB doesn't have a search API — use the unison search page
        resp = self.session.get(
            f"{T3DB_BASE}/unearth/q",
            params={"query": query, "searcher": "toxins", "button": "", "page": page},
            timeout=self.timeout,
        )

        if resp.status_code != 200:
            return {
                "status": "error",
                "error": f"T3DB search returned HTTP {resp.status_code}. "
                "Try searching by T3DB ID directly (e.g., T3D0001).",
            }

        results = _toxins_in(resp.text)
        next_page = re.search(rf'href="[^"]*[?&;]page={page + 1}\b', resp.text)

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "query": query,
                "returned": len(results),
                "page": page,
                "next_page": page + 1 if next_page else None,
                "source": "T3DB",
                "note": "Use T3DB_get_toxin with the ID for detailed info",
            },
        }
