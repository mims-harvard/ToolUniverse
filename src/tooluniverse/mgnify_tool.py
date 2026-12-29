import json
from typing import Any, Callable, Dict, Tuple
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from tooluniverse import mgnify_v2
from tooluniverse.tool_registry import register_tool


def _http_get(
    url: str,
    headers: Dict[str, str] | None = None,
    timeout: int = 30,
) -> Dict[str, Any]:
    req = Request(url, headers=headers or {})
    with urlopen(req, timeout=timeout) as resp:
        data = resp.read()
        try:
            return json.loads(data.decode("utf-8", errors="ignore"))
        except Exception:
            return {"raw": data.decode("utf-8", errors="ignore")}


def _v1_or_v2(
    v1_url: str,
    query: Dict[str, Any],
    timeout: int,
    v2_url: str,
    v2_query: Dict[str, Any],
    convert: Callable[[Dict[str, Any]], Dict[str, Any]],
    not_in_v2: Tuple[str, ...],
    remark: str = "",
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    """Read one page from MGnify v1, or from v2 in the same shape.

    Returns the answer and what to tell the caller about where it came from.
    """
    headers = {"Accept": "application/json"}
    try:
        answer = _http_get(
            f"{v1_url}?{urlencode(query)}", headers=headers, timeout=timeout
        )
        return mgnify_v2.v1_records(answer), {
            "api_version": "v1",
            "note": mgnify_v2.V1_NOTE,
        }
    except Exception:  # slow, failing, moved or turned off: ask its successor
        pass
    answer = _http_get(
        f"{v2_url}?{urlencode(v2_query)}", headers=headers, timeout=timeout
    )
    rows = [convert(item) for item in answer["items"]]
    present = {key for row in rows for key in row["attributes"]}
    return mgnify_v2.page_of(v2_url, v2_query, answer["count"], rows), {
        "api_version": "v2",
        "note": mgnify_v2.V2_NOTE + remark,
        "fields_not_provided": [key for key in not_in_v2 if key not in present],
    }


@register_tool(
    "MGnifyStudiesTool",
    config={
        "name": "MGnify_search_studies",
        "type": "MGnifyStudiesTool",
        "description": "Search MGnify studies via /studies with optional biome/search filters",
        "parameter": {
            "type": "object",
            "properties": {
                "biome": {
                    "type": "string",
                    "description": "Biome lineage identifier, e.g., 'root:Host-associated' or 'root:Host-associated:Human:Digestive system'",
                },
                "search": {
                    "type": "string",
                    "description": "Keyword to search in study title/description",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                },
                "page": {"type": "integer", "default": 1, "minimum": 1},
            },
        },
        "settings": {
            "base_url": "https://www.ebi.ac.uk/metagenomics/api/v1",
            "timeout": 30,
        },
    },
)
class MGnifyStudiesTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://www.ebi.ac.uk/metagenomics/api/v1"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        # The MGnify API (Django REST / JSON:API) filters studies by biome via the
        # `lineage` query param and paginates with `page_size` -- NOT `biome`/`size`.
        # Sending the wrong names returns an unfiltered/empty page silently, so map
        # the friendly argument names onto the API's actual parameters.
        query: Dict[str, Any] = {}
        biome = arguments.get("biome") or arguments.get("lineage")
        if biome:
            query["lineage"] = biome
        if arguments.get("search"):
            query["search"] = arguments["search"]
        size = arguments.get("size")
        query["page_size"] = int(size) if size is not None else 10
        query["page"] = max(int(arguments.get("page", 1)), 1)

        v2_query = {
            "biome_lineage" if key == "lineage" else key: value
            for key, value in query.items()
        }
        try:
            api_response, origin = _v1_or_v2(
                f"{base}/studies",
                query,
                timeout,
                f"{mgnify_v2.V2_URL}/studies/",
                v2_query,
                mgnify_v2.study,
                mgnify_v2.STUDY_FIELDS_NOT_IN_V2,
                mgnify_v2.V2_STUDY_REMARK,
            )
            # {"data": [...], "links": {...}, "meta": {...}}
            data_array = api_response["data"]
            pagination = api_response.get("meta", {}).get("pagination", {})
            links = api_response.get("links", {})
            return {
                "status": "success",
                "source": "MGnify",
                "endpoint": "studies",
                "query": query,
                "data": data_array,
                "metadata": {
                    "total_results": pagination.get("count"),
                    "returned": len(data_array),
                    "page": pagination.get("page", query["page"]),
                    "total_pages": pagination.get("pages"),
                    "page_size": query["page_size"],
                    "has_more": bool(links.get("next")),
                    "truncated": bool(links.get("next")),
                    "next_page": query["page"] + 1 if links.get("next") else None,
                    "links": links,
                    **origin,
                },
                "success": True,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "MGnify",
                "endpoint": "studies",
                "success": False,
            }


@register_tool(
    "MGnifyAnalysesTool",
    config={
        "name": "MGnify_list_analyses",
        "type": "MGnifyAnalysesTool",
        "description": "List MGnify analyses via /analyses for a given study_accession",
        "parameter": {
            "type": "object",
            "properties": {
                "study_accession": {
                    "type": "string",
                    "description": "MGnify study accession, e.g., 'MGYS00000001'",
                },
                "size": {
                    "type": "integer",
                    "default": 10,
                    "minimum": 1,
                    "maximum": 100,
                },
                "page": {"type": "integer", "default": 1, "minimum": 1},
            },
            "required": ["study_accession"],
        },
        "settings": {
            "base_url": "https://www.ebi.ac.uk/metagenomics/api/v1",
            "timeout": 30,
        },
    },
)
class MGnifyAnalysesTool:
    def __init__(self, tool_config=None):
        self.tool_config = tool_config or {}

    def run(self, arguments: Dict[str, Any]):
        base = self.tool_config.get("settings", {}).get(
            "base_url", "https://www.ebi.ac.uk/metagenomics/api/v1"
        )
        timeout = int(self.tool_config.get("settings", {}).get("timeout", 30))

        # MGnify paginates with `page_size`, not `size` (see MGnifyStudiesTool note).
        query: Dict[str, Any] = {
            "study_accession": arguments.get("study_accession"),
        }
        size = arguments.get("size")
        query["page_size"] = int(size) if size is not None else 10
        query["page"] = max(int(arguments.get("page", 1)), 1)

        study = quote(str(query["study_accession"]), safe="")
        try:
            api_response, origin = _v1_or_v2(
                f"{base}/analyses",
                query,
                timeout,
                f"{mgnify_v2.V2_URL}/studies/{study}/analyses/",
                {"page": query["page"], "page_size": query["page_size"]},
                mgnify_v2.analysis,
                mgnify_v2.ANALYSIS_FIELDS_NOT_IN_V2,
            )
            # {"data": [...], "links": {...}, "meta": {...}}
            data_array = api_response["data"]
            pagination = api_response.get("meta", {}).get("pagination", {})
            links = api_response.get("links", {})
            return {
                "status": "success",
                "source": "MGnify",
                "endpoint": "analyses",
                "query": query,
                "data": data_array,
                "metadata": {
                    "total_results": pagination.get("count"),
                    "returned": len(data_array),
                    "page": pagination.get("page", query["page"]),
                    "total_pages": pagination.get("pages"),
                    "page_size": query["page_size"],
                    "has_more": bool(links.get("next")),
                    "truncated": bool(links.get("next")),
                    "next_page": query["page"] + 1 if links.get("next") else None,
                    "links": links,
                    **origin,
                },
                "success": True,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": str(e),
                "source": "MGnify",
                "endpoint": "analyses",
                "success": False,
            }
