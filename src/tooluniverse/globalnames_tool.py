# globalnames_tool.py
"""
Global Names Verifier API tool for ToolUniverse.

The Global Names Verifier reconciles scientific names against more than 100
taxonomic data sources (Catalogue of Life, NCBI, GBIF, ITIS, WoRMS, Open Tree
of Life, Wikispecies, and many others). For each supplied name it reports the
best match, the currently accepted name, the taxonomic status (accepted name
vs. synonym), a full classification path, and the data source the match came
from. This is the standard first step before any comparative or phylogenetic
analysis, where heterogeneous name spellings and outdated synonyms must be
resolved to a single accepted taxonomy.

API: https://verifier.globalnames.org/api/v1/
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

GLOBALNAMES_BASE_URL = "https://verifier.globalnames.org/api/v1"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)
# Cap on the number of alternative matches returned per name when all_matches
# is requested, to keep responses bounded (a single name can match 60+ sources).
_MAX_ALL_MATCHES = 50


@register_tool("GlobalNamesTool")
class GlobalNamesTool(BaseTool):
    """
    Tool for reconciling scientific names with the Global Names Verifier.

    Supports two operations (selected by the ``operation`` config field):
      * ``verify`` - reconcile one or more scientific names against
        taxonomic data sources and return the accepted name, status,
        and classification for each.
      * ``data_sources`` - list the taxonomic data sources the verifier
        indexes, with their numeric IDs (used to restrict ``verify``).

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "verify")
        self.headers = {"User-Agent": _UA, "Accept": "application/json"}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Global Names Verifier API call."""
        try:
            if self.operation == "verify":
                return self._verify(arguments)
            elif self.operation == "data_sources":
                return self._data_sources(arguments)
            else:
                return {
                    "status": "error",
                    "error": f"Unknown operation: {self.operation}",
                }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Global Names API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Global Names Verifier API",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"Global Names API HTTP error: {e.response.status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Global Names: {str(e)}",
            }

    def _verify(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Reconcile scientific names against taxonomic data sources."""
        names_str = arguments.get("names", "")
        if not names_str or not names_str.strip():
            return {"status": "error", "error": "names parameter is required"}

        # Names are pipe-separated; a single name has no pipe. Pipe is used
        # (not comma) because taxonomic authorities contain commas.
        names = [n.strip() for n in names_str.split("|") if n.strip()]
        if not names:
            return {"status": "error", "error": "No valid names provided"}

        all_matches = bool(arguments.get("all_matches", False))
        body: Dict[str, Any] = {
            "nameStrings": names,
            "withCapitalization": True,
            "withAllMatches": all_matches,
        }

        data_sources_arg = arguments.get("data_sources")
        if data_sources_arg:
            try:
                ds_ids = [
                    int(x.strip())
                    for x in str(data_sources_arg).split(",")
                    if x.strip()
                ]
            except ValueError:
                return {
                    "status": "error",
                    "error": "data_sources must be comma-separated integer source IDs",
                }
            if ds_ids:
                body["dataSources"] = ds_ids

        url = f"{GLOBALNAMES_BASE_URL}/verifications"
        response = requests.post(
            url, json=body, headers=self.headers, timeout=self.timeout
        )
        response.raise_for_status()
        data = response.json()

        results = []
        for entry in data.get("names", []):
            matches = entry.get("results") or []
            # With withAllMatches the API drops `bestResult` entirely and
            # returns only `results` (sorted best-first), and it also omits
            # `dataSourcesNum`. Reading `bestResult` alone then leaves every
            # primary field null on a `status: success` response. Fall back to
            # the top-scored result so the best match is reported either way.
            best = entry.get("bestResult") or (matches[0] if matches else {})
            record = {
                "query_name": entry.get("name"),
                "match_type": entry.get("matchType") or best.get("matchType"),
                "matched_name": best.get("matchedName"),
                "matched_canonical": best.get("matchedCanonicalFull"),
                "current_name": best.get("currentName"),
                "current_canonical": best.get("currentCanonicalFull"),
                "taxonomic_status": best.get("taxonomicStatus"),
                "is_synonym": best.get("isSynonym"),
                "data_source_id": best.get("dataSourceId"),
                "data_source": best.get("dataSourceTitleShort"),
                "record_id": best.get("recordId"),
                "outlink": best.get("outlink"),
                "classification_path": best.get("classificationPath"),
                "classification_ranks": best.get("classificationRanks"),
                # The numeric ids running parallel to classification_path and
                # classification_ranks: the handles to each rank in the match's
                # own data source, dropped while the names beside them were kept.
                "classification_ids": best.get("classificationIds"),
                "edit_distance": best.get("editDistance"),
                "num_data_sources": (
                    entry.get("dataSourcesNum")
                    if entry.get("dataSourcesNum") is not None
                    else (len(matches) if matches else None)
                ),
            }
            if all_matches:
                record["all_matches"] = [
                    {
                        "data_source_id": m.get("dataSourceId"),
                        "data_source": m.get("dataSourceTitleShort"),
                        "matched_canonical": m.get("matchedCanonicalFull"),
                        "current_canonical": m.get("currentCanonicalFull"),
                        "taxonomic_status": m.get("taxonomicStatus"),
                    }
                    for m in matches[:_MAX_ALL_MATCHES]
                ]
            results.append(record)

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "Global Names Verifier",
                "names_number": data.get("metadata", {}).get("namesNumber"),
                "restricted_data_sources": body.get("dataSources"),
                "all_matches": all_matches,
            },
        }

    def _data_sources(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List the taxonomic data sources the verifier indexes."""
        url = f"{GLOBALNAMES_BASE_URL}/data_sources"
        response = requests.get(url, headers=self.headers, timeout=self.timeout)
        response.raise_for_status()
        sources = response.json()

        query = arguments.get("query")
        if query and str(query).strip():
            q = str(query).strip().lower()
            # Match either the full title or the short title. The short title
            # ("ITIS") is what GlobalNames_verify reports as the match source,
            # so a caller who holds that string could otherwise never find the
            # source whose full title is "Integrated Taxonomic Information
            # SystemITIS".
            sources = [
                s
                for s in sources
                if q in str(s.get("title", "")).lower()
                or q in str(s.get("titleShort", "")).lower()
            ]

        results = [
            {
                "id": s.get("id"),
                "title": s.get("title"),
                # The short title is how GlobalNames_verify names the source a
                # match came from (`data_source`), so it is the key that joins a
                # verify result back to this list; it differs from `title`
                # ("ITIS" vs "Integrated Taxonomic Information SystemITIS").
                "title_short": s.get("titleShort"),
                "record_count": s.get("recordCount"),
                "curation": s.get("curation"),
                "is_outlink_ready": s.get("isOutlinkReady"),
                "updated_at": s.get("updatedAt"),
            }
            for s in sources
        ]

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "Global Names Verifier",
                "total_sources": len(results),
                "query": query,
            },
        }
