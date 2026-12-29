"""MIBiG biosynthetic gene cluster repository.

The repository endpoint answers with its whole catalogue (about 880 kB; 3,234
clusters when measured on 2026-12-28, and it grows with every release) and
takes no query parameters, so every filter and page has to be applied here.
The size is reported per call as metadata.total_in_repository rather than
written into the tool's description, where it would go stale.
`MIBiG_list_clusters` declared a `search_term` and never used it: the same
880 kB came back whatever was asked for.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

MIBIG_REPOSITORY = "https://mibig.secondarymetabolites.org/api/v1/repository"


def _matches(entry: Dict[str, Any], term: str) -> bool:
    """Is `term` in the cluster's accession, product, class or organism?"""
    if term in (entry.get("accession") or "").lower():
        return True
    if term in (entry.get("organism") or "").lower():
        return True
    for key in ("products", "classes"):
        for item in entry.get(key) or []:
            if isinstance(item, dict) and term in (item.get("name") or "").lower():
                return True
    return False


@register_tool("MIBiGRepositoryTool")
class MIBiGRepositoryTool(BaseTool):
    """List MIBiG clusters, filtered and paged locally."""

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}
        limit = arguments.get("limit", 50)
        offset = arguments.get("offset", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 1000
        ):
            return {
                "status": "error",
                "error": "limit must be an integer from 1 to 1000",
            }
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {"status": "error", "error": "offset must be a non-negative integer"}
        try:
            response = requests.get(MIBIG_REPOSITORY, timeout=self.timeout)
            response.raise_for_status()
            entries = response.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"MIBiG did not answer within {self.timeout}s",
            }
        except requests.RequestException as exc:
            return {"status": "error", "error": f"MIBiG request failed: {exc}"}
        except ValueError:
            return {
                "status": "error",
                "error": "MIBiG returned a non-JSON response",
                "response_snippet": (response.text or "")[:200],
            }
        if isinstance(entries, dict):
            entries = entries.get("entries")
        if not isinstance(entries, list):
            return {
                "status": "error",
                "error": "MIBiG returned an unexpected repository shape",
            }

        total_in_repository = len(entries)
        search_term = (arguments.get("search_term") or "").strip()
        matched: List[Dict[str, Any]] = entries
        if search_term:
            term = search_term.lower()
            matched = [
                entry
                for entry in entries
                if isinstance(entry, dict) and _matches(entry, term)
            ]
        page = matched[offset : offset + limit]
        has_more = offset + len(page) < len(matched)
        metadata = {
            "source": "MIBiG (mibig.secondarymetabolites.org)",
            "search_term": search_term or None,
            "search_fields": ["accession", "products", "classes", "organism"],
            "total_in_repository": total_in_repository,
            "total_results": len(matched),
            "returned": len(page),
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + len(page) if has_more else None,
            "result_set_complete": offset == 0 and not has_more,
        }
        if search_term and not matched:
            metadata["note"] = (
                f"No cluster matches '{search_term}'. MIBiG matches literal text in "
                "the accession, product names, biosynthetic classes and organism, so "
                "try a shorter term ('erythromycin' rather than 'erythromycin A "
                "biosynthesis') or a genus."
            )
        return {
            "status": "success",
            "data": page,
            "count": len(page),
            "metadata": metadata,
        }
