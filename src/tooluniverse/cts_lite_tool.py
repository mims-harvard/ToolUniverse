"""
CTS-Lite (Chemical Translation Service, Lite) tool for ToolUniverse — batch
compound identifier resolution against PubChem for metabolomics annotation.

CTS-Lite (cts-lite.metabolomics.us) is the Fiehn Lab's successor to the original
Chemical Translation Service, which has been permanently retired. It matches a
list of compound queries — names/synonyms, InChIKeys, InChIs, SMILES, PubChem
CIDs, molecular formulas, CAS numbers, or HMDB IDs — against the ~124 million
compounds of PubChem and returns, for each query, the resolved PubChem CID,
InChIKey, InChI, SMILES, molecular formula, exact mass, CAS IDs, HMDB IDs, and
PubChem literature/patent/annotation counts, together with a ``match_level`` that
records exactly how the hit was found (exact, name-variant, first-block, or a
live PubChem fallback).

This is distinct from, and complementary to, the single-compound resolvers TU
already ships: use ``NCICACTUS_resolve`` for one-at-a-time structure
representations (SMILES / IUPAC / formula) from the NCI CACTUS service, or the
``PubChem_*`` tools for direct CID work. Reach for ``CTSLite_match_compounds``
when you need to harmonize a *list* of metabolite identifiers in one call, want
the CAS and HMDB cross-mappings together, or want the match-level/annotation-count
confidence signal for ambiguous names — the canonical metabolomics peak-list
annotation step.

API: POST https://cts-lite.metabolomics.us/match  (public, no authentication)
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

CTS_LITE_BASE = "https://cts-lite.metabolomics.us"
_UA = "ToolUniverse/1.0 (https://github.com/mims-harvard/ToolUniverse)"

# Caps: the service accepts up to 100,000 entries, but name-variant and live
# PubChem fallbacks are slow, so a single synchronous tool call keeps a modest
# ceiling to stay inside the request timeout.
_MAX_QUERIES = 200

# query_type values the server accepts (reported verbatim in its 400 message).
_VALID_QUERY_TYPES = {
    "auto",
    "pubchem_id",
    "inchikey",
    "inchi",
    "smiles",
    "formula",
    "cas",
    "hmdb",
    "name",
}


@register_tool("CTSLiteTool")
class CTSLiteTool(BaseTool):
    """Resolve a batch of compound identifiers against PubChem via CTS-Lite."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {}) or {}
        self.operation = fields.get("operation", "match")
        self.timeout = fields.get("timeout", 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        return self._match(arguments)

    def _match(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        queries = arguments.get("queries")
        if not isinstance(queries, list) or not queries:
            return {
                "status": "error",
                "error": "'queries' is required and must be a non-empty list of "
                "compound identifier strings (e.g. ['caffeine', "
                "'RYYVLZVUVIJVGH-UHFFFAOYSA-N', '2519']).",
            }
        cleaned: List[str] = []
        for item in queries:
            if not isinstance(item, str) or not item.strip():
                return {
                    "status": "error",
                    "error": "Every entry in 'queries' must be a non-empty string.",
                }
            cleaned.append(item.strip())
        if len(cleaned) > _MAX_QUERIES:
            return {
                "status": "error",
                "error": f"Too many queries ({len(cleaned)}); this tool accepts at "
                f"most {_MAX_QUERIES} per call. Split the list into batches.",
            }

        params: Dict[str, Any] = {}

        query_type = arguments.get("query_type")
        if query_type is not None:
            if not isinstance(query_type, str) or query_type not in _VALID_QUERY_TYPES:
                return {
                    "status": "error",
                    "error": "'query_type' must be one of: "
                    + ", ".join(sorted(_VALID_QUERY_TYPES))
                    + ".",
                }
            if query_type != "auto":
                params["query_type"] = query_type

        top_hit_only = arguments.get("top_hit_only")
        if top_hit_only is False:
            params["top_hit_only"] = "false"
        first_block_matches = arguments.get("first_block_matches")
        if first_block_matches is False:
            params["first_block_matches"] = "false"

        try:
            resp = requests.post(
                f"{CTS_LITE_BASE}/match",
                params=params,
                json={"queries": cleaned},
                headers={
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "User-Agent": _UA,
                },
                timeout=self.timeout,
            )
            if resp.status_code == 400:
                return {
                    "status": "error",
                    "error": f"CTS-Lite rejected the request: {resp.text.strip()}",
                }
            resp.raise_for_status()
            results = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"CTS-Lite request timed out after {self.timeout}s. "
                "Try fewer queries or disable name-variant/live PubChem fallbacks.",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"CTS-Lite request failed: {e}"}
        except ValueError:
            return {
                "status": "error",
                "error": "CTS-Lite returned a non-JSON response.",
            }

        if not isinstance(results, list):
            return {
                "status": "error",
                "error": "CTS-Lite returned an unexpected response shape "
                "(expected a JSON array of per-query results).",
            }

        matched = sum(
            1 for r in results if isinstance(r, dict) and r.get("found_match")
        )
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "CTS-Lite (Fiehn Lab Chemical Translation Service), "
                "matched against PubChem",
                "query_count": len(cleaned),
                "matched_count": matched,
                "unmatched_count": len(cleaned) - matched,
            },
        }
