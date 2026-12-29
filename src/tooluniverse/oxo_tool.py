# oxo_tool.py
"""
EBI OxO (Ontology Xref Service) tool for ToolUniverse.

Provides cross-reference mappings between ontology terms across biomedical
databases including Disease Ontology, HPO, MeSH, SNOMED-CT, UMLS, OMIM,
ICD-10, NCIt, Gene Ontology, ChEBI, and many more.

API: https://www.ebi.ac.uk/spot/oxo/
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool


OXO_BASE_URL = "https://www.ebi.ac.uk/spot/oxo/api"

# OxO's ``size`` query parameter pages the *search results* -- one per queried
# id -- and not the mappings inside each result. Confirmed live on 2026-12-29:
# /search?ids=DOID:9352&distance=3&size=1 answers page {size:1, totalElements:1}
# and still carries all 13 mappings, and HP:0001250 at distance 3 returns 40
# mappings for every size between 1 and 100. A caller's "maximum number of
# mappings" therefore has to be applied here, over the list OxO sends.
_MAX_MAPPINGS = 100

# OxO names SNOMED CT ``SCTID`` -- HP:0001250 maps to SCTID:91175000 -- so a
# caller filtering on "SNOMEDCT", the name this tool's own parameter
# documentation offers as an example, matched nothing at all. The key is the
# normalized spelling (see _normalize_prefix); the value is OxO's own prefix.
_TARGET_PREFIX_ALIASES = {
    "snomed": "sctid",
    "snomedct": "sctid",
    "snomedctus": "sctid",
    "sct": "sctid",
}


def _normalize_prefix(value: str) -> str:
    """Case, hyphens, underscores and spaces removed, for prefix comparison."""
    return str(value).strip().lower().replace("-", "").replace("_", "").replace(" ", "")


class OxOTool(BaseTool):
    """
    Tool for EBI OxO (Ontology Xref Service) API providing cross-reference
    mappings between ontology terms across biomedical databases.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "get_mappings")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the OxO API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"OxO API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to EBI OxO API"}
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"OxO API HTTP error: {code}"}
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying OxO API: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "get_mappings":
            return self._get_mappings(arguments)
        elif self.endpoint == "search_mappings":
            return self._search_mappings(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _get_mappings(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get cross-reference mappings for a single ontology term."""
        term_id = arguments.get("term_id", "")
        if not term_id:
            return {
                "status": "error",
                "error": "term_id parameter is required (e.g., 'HP:0001250')",
            }

        distance = min(arguments.get("distance", 1), 3)
        size = max(1, min(int(arguments.get("size", 20) or 20), _MAX_MAPPINGS))

        url = f"{OXO_BASE_URL}/search"
        params = {
            "ids": term_id,
            "distance": distance,
            # One queried id means one search result; ask for a page big enough
            # to hold it. `size` is NOT the mapping cap -- see _MAX_MAPPINGS.
            "size": 1,
        }
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        embedded = data.get("_embedded", {})
        search_results = embedded.get("searchResults", [])

        if not search_results:
            return {
                "status": "success",
                "data": {
                    "query_id": term_id,
                    "query_label": None,
                    "total_mappings": 0,
                    "mappings": [],
                },
                "metadata": {
                    "source": "EBI OxO (Ontology Xref Service)",
                    "term_id": term_id,
                    "distance": distance,
                    "size": size,
                    "returned": 0,
                    "truncated": False,
                },
            }

        result = search_results[0]
        mapping_list = result.get("mappingResponseList", [])

        mappings = [self._mapping_row(m) for m in mapping_list]
        total = len(mappings)
        returned = mappings[:size]

        metadata = {
            "source": "EBI OxO (Ontology Xref Service)",
            "term_id": term_id,
            "distance": distance,
            "size": size,
            "returned": len(returned),
            "truncated": total > size,
        }
        if total > size:
            metadata["truncation_note"] = (
                f"OxO returned {total} mappings for {term_id} at distance "
                f"{distance}; only the first {size} are listed. Raise `size` "
                f"(maximum {_MAX_MAPPINGS}) to see the rest."
            )

        return {
            "status": "success",
            "data": {
                "query_id": result.get("queryId", term_id),
                # OxO /search puts the queried term's human-readable label at the
                # top level of the search result; querySource is only the prefix
                # string (e.g. "HP"), so reading a label from it is always null.
                "query_label": result.get("label"),
                # The number OxO holds, not the number listed below: `size` caps
                # the list, and a count read off the capped list would report a
                # 40-mapping term as having 20.
                "total_mappings": total,
                "returned": len(returned),
                "mappings": returned,
            },
            "metadata": metadata,
        }

    @staticmethod
    def _mapping_row(m: Dict[str, Any]) -> Dict[str, Any]:
        """One OxO mappingResponseList entry, in this tool's shape."""
        return {
            "curie": m.get("curie", ""),
            "label": m.get("label"),
            "prefix": m.get("targetPrefix", ""),
            "distance": m.get("distance", 1),
            "source_prefixes": m.get("sourcePrefixes", []),
        }

    def _search_mappings(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search mappings for multiple terms at once."""
        term_ids_str = arguments.get("term_ids", "")
        if not term_ids_str:
            return {
                "status": "error",
                "error": "term_ids parameter is required (comma-separated list)",
            }

        term_ids = [t.strip() for t in term_ids_str.split(",") if t.strip()]
        distance = min(arguments.get("distance", 1), 3)
        target_prefix = arguments.get("target_prefix")
        wanted = _normalize_prefix(target_prefix) if target_prefix else ""
        resolved_prefix = _TARGET_PREFIX_ALIASES.get(wanted, wanted)

        all_results = []
        for term_id in term_ids:
            url = f"{OXO_BASE_URL}/search"
            params = {
                "ids": term_id,
                "distance": distance,
                # One id per request: `size` pages the result set, not the
                # mappings inside it (see _MAX_MAPPINGS).
                "size": 1,
            }
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()

            embedded = data.get("_embedded", {})
            search_results = embedded.get("searchResults", [])

            mapping_list = (
                search_results[0].get("mappingResponseList", [])
                if search_results
                else []
            )
            available = sorted(
                {
                    m.get("targetPrefix", "")
                    for m in mapping_list
                    if m.get("targetPrefix")
                }
            )
            mappings = [
                self._mapping_row(m)
                for m in mapping_list
                if not resolved_prefix
                or resolved_prefix in _normalize_prefix(m.get("targetPrefix", ""))
            ]

            row = {
                "query_id": term_id,
                "query_label": search_results[0].get("label")
                if search_results
                else None,
                "mappings_count": len(mappings),
                "mappings": mappings,
            }
            if resolved_prefix:
                # A filter that matched nothing is not the same answer as a term
                # with no mappings, and the difference decides whether the caller
                # retries with another prefix. OxO's own prefixes are the only
                # ones that can match, so list them.
                row["total_mappings_before_filter"] = len(mapping_list)
                row["available_target_prefixes"] = available
                if mapping_list and not mappings:
                    row["filter_note"] = (
                        f"OxO holds {len(mapping_list)} mappings for {term_id}, "
                        f"none of them under target_prefix "
                        f"'{target_prefix}'. OxO's own prefixes for this term "
                        f"are: {', '.join(available) or 'none'}."
                    )
            all_results.append(row)

        metadata = {
            "source": "EBI OxO (Ontology Xref Service)",
            "term_ids": term_ids,
            "distance": distance,
            "target_prefix": target_prefix,
        }
        if target_prefix and resolved_prefix != wanted:
            # SNOMEDCT is the name this tool documents; SCTID is the prefix OxO
            # answers with. Say which one was actually matched.
            metadata["target_prefix_resolved_to"] = _TARGET_PREFIX_ALIASES[wanted]
            metadata["target_prefix_note"] = (
                f"'{target_prefix}' was matched against OxO's prefix "
                f"'{_TARGET_PREFIX_ALIASES[wanted].upper()}'."
            )
        return {
            "status": "success",
            "data": {
                "queries": len(term_ids),
                "results": all_results,
            },
            "metadata": metadata,
        }
