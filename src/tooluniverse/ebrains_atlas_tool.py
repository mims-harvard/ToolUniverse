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

import json
import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool
from .http_utils import upstream_reason

SIIBRA_BASE_URL = "https://siibra-api-stable.apps.hbp.eu/v3_0"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


def _siibra_reason(response) -> str:
    """The reason siibra-api gave, unwrapped from its nested JSON message.

    An error body is ``{"error": true, "status_code": 404, "message":
    "{\\"detail\\": ..., \\"error\\": \\"...\\"}"}`` -- the useful sentence
    ("'X' could not be decoded under 'Julich-Brain ...'", or the list of
    parcellations that do exist) is inside the quoted message, so quoting
    ``message`` alone yields unreadable JSON.
    """
    body = None
    try:
        body = response.json()
    except Exception:
        body = None
    message = None
    if isinstance(body, dict):
        for key in ("message", "error", "detail"):
            value = body.get(key)
            if isinstance(value, str) and value.strip():
                message = value.strip()
                break
    if message is None:
        # No JSON body worth quoting: fall back to the shared helper, which
        # keeps an HTML error page out of a one-line error.
        return upstream_reason(response)
    return _unwrap_message(message)


def _unwrap_message(message: str) -> str:
    """siibra-api's ``message`` is often a JSON string; return its sentence."""
    message = str(message).strip()
    if message.startswith("{"):
        try:
            inner = json.loads(message)
        except ValueError:
            inner = None
        if isinstance(inner, dict):
            for key in ("error", "detail", "message"):
                value = inner.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()[:300]
    return message[:300]


def _location_note(data: Any, space_id: str) -> Dict[str, Any]:
    """Say whether the region really has a location in the space asked for.

    Asking for a human region's position in the Allen Mouse coordinate
    framework answers HTTP 200 with ``hasAnnotation.bestViewPoint: null``:
    the requested space is simply dropped, and nothing in the answer tells a
    reader whether the space was wrong or the region has no coordinates.
    """
    annotation = {}
    if isinstance(data, dict):
        annotation = data.get("hasAnnotation") or {}
    point = annotation.get("bestViewPoint") if isinstance(annotation, dict) else None
    note: Dict[str, Any] = {
        "space_id_requested": space_id,
        "location_returned": bool(point),
    }
    if not point:
        note["note"] = (
            "siibra-api returned no bestViewPoint for this region in the "
            "requested space, so no coordinate in that space is included. "
            "A region is only located in the spaces its own parcellation is "
            "mapped in (a human parcellation has no position in the Allen "
            "Mouse framework); list them with EBRAINS_atlas_list_parcellations."
        )
        return note
    returned_space = None
    if isinstance(point, dict):
        coordinate_space = point.get("coordinateSpace")
        if isinstance(coordinate_space, dict):
            returned_space = coordinate_space.get("@id")
    note["space_id_returned"] = returned_space
    if returned_space and returned_space != space_id:
        note["note"] = (
            f"The coordinate returned is in space {returned_space}, not the "
            f"requested {space_id}. Do not read it as a coordinate in the "
            "space you asked for."
        )
    return note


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
            # siibra-api says what was wrong -- an unknown region is "'X' could
            # not be decoded under 'Julich-Brain ...'" and an unknown
            # parcellation lists the ones that exist -- and a bare "HTTP 404"
            # or "HTTP 500" made a wrong id indistinguishable from an outage.
            response = e.response
            code = response.status_code if response is not None else "?"
            reason = _siibra_reason(response)
            error = f"HTTP {code}" + (f": {reason}" if reason else "")
            not_found = code == 404 or (
                reason and "could not be decoded" in reason.lower()
            )
            return {
                "status": "error",
                "error": error,
                "error_type": "not_found" if not_found else "service_error",
            }
        except ValueError:
            return {"status": "error", "error": "Invalid JSON in response"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": str(e)}
        if isinstance(data, dict) and data.get("error"):
            msg = _unwrap_message(data.get("message") or "siibra-api error")
            return {"status": "error", "error": msg}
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
        result = self._get(path, params)
        if space_id and result.get("status") == "success":
            result["metadata"] = _location_note(result.get("data"), space_id)
        return result
