# ebrains_atlas_tool.py
"""
EBRAINS Human Brain Atlas (siibra-api) tool for ToolUniverse.

siibra-api is the public REST service behind the EBRAINS multilevel brain
atlas. It exposes brain reference atlases for several species (human
Julich-Brain cytoarchitecture, Allen Mouse CCF, Waxholm rat, macaque,
marmoset), the parcellation maps defined on them, and the hierarchy of
brain regions those maps contain.

API base: https://siibra-api-stable.apps.hbp.eu/v3_0
No authentication required.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

SIIBRA_BASE_URL = "https://siibra-api-stable.apps.hbp.eu/v3_0"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("EBRAINSAtlasTool")
class EBRAINSAtlasTool(BaseTool):
    """
    Query the EBRAINS multilevel brain atlas via the public siibra-api.

    Operations (selected per JSON entry via ``fields.operation``):
    - list_parcellations: brain parcellation maps available across atlases
    - search_regions: brain regions within a parcellation, optionally
      filtered by a name substring
    - get_region: detailed record for one brain region
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.operation
        if not operation:
            return {"status": "error", "error": "Missing: operation"}
        if operation == "list_parcellations":
            return self._list_parcellations(arguments)
        if operation == "search_regions":
            return self._search_regions(arguments)
        if operation == "get_region":
            return self._get_region(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _get(self, path: str, params: Dict[str, Any]) -> Dict[str, Any]:
        try:
            response = requests.get(
                f"{SIIBRA_BASE_URL}{path}",
                params=params,
                headers={"User-Agent": _UA, "Accept": "application/json"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "Timeout after 30s"}
        except requests.exceptions.HTTPError as e:
            code = e.response.status_code if e.response is not None else "?"
            return {"status": "error", "error": f"HTTP {code}"}
        except ValueError:
            return {"status": "error", "error": "Invalid JSON in response"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": str(e)}
        if isinstance(data, dict) and data.get("error"):
            msg = data.get("message", "siibra-api error")
            return {"status": "error", "error": str(msg)}
        return {"status": "success", "data": data}

    def _list_parcellations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        params: Dict[str, Any] = {}
        size = arguments.get("size")
        if size is not None:
            params["size"] = size
        page = arguments.get("page")
        if page is not None:
            params["page"] = page
        result = self._get("/parcellations", params)
        data = result.get("data")
        if not isinstance(data, dict):
            return result
        # Each version carries the id of every region: 1.6 MB for 30 maps.
        # EBRAINS_atlas_search_regions lists the regions of one map with names.
        omitted = False
        for item in data.get("items") or []:
            for version in item.get("brainAtlasVersions") or []:
                terms = version.get("hasTerminologyVersion")
                if isinstance(terms, dict) and "hasEntityVersion" in terms:
                    terms["region_count"] = len(terms.pop("hasEntityVersion") or [])
                    omitted = True
        if omitted:
            result["metadata"] = {
                "omitted": "The region ids of each parcellation "
                "(brainAtlasVersions[].hasTerminologyVersion.hasEntityVersion); "
                "region_count says how many. List them with "
                "EBRAINS_atlas_search_regions."
            }
        return result

    def _search_regions(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        parcellation_id = arguments.get("parcellation_id")
        if not parcellation_id:
            return {"status": "error", "error": "Missing: parcellation_id"}
        params: Dict[str, Any] = {"parcellation_id": parcellation_id}
        find = arguments.get("find")
        if find:
            params["find"] = find
        size = arguments.get("size")
        if size is not None:
            params["size"] = size
        page = arguments.get("page")
        if page is not None:
            params["page"] = page
        return self._get("/regions", params)

    def _get_region(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        parcellation_id = arguments.get("parcellation_id")
        region_id = arguments.get("region_id")
        if not parcellation_id:
            return {"status": "error", "error": "Missing: parcellation_id"}
        if not region_id:
            return {"status": "error", "error": "Missing: region_id"}
        params: Dict[str, Any] = {"parcellation_id": parcellation_id}
        space_id = arguments.get("space_id")
        if space_id:
            params["space_id"] = space_id
        # region_id is a path segment; requests encodes it when passed via
        # the URL, so build the path with a quoted segment.
        from urllib.parse import quote

        path = f"/regions/{quote(str(region_id), safe='')}"
        return self._get(path, params)
