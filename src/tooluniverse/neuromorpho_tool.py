# neuromorpho_tool.py
"""
NeuroMorpho.Org REST API tool for ToolUniverse.

NeuroMorpho.Org is the largest collection of publicly accessible 3D neuronal
reconstructions, containing over 270,000 digitally reconstructed neurons from
hundreds of species, brain regions, and cell types.

API Documentation: https://neuromorpho.org/apiReference.html
No authentication required.
"""

import re

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

NEUROMORPHO_BASE_URL = "https://neuromorpho.org/api"


@register_tool("NeuroMorphoTool")
class NeuroMorphoTool(BaseTool):
    """
    Tool for querying NeuroMorpho.Org neuron morphology database.

    Provides access to:
    - Neuron metadata (species, brain region, cell type, etc.)
    - Morphometric measurements (surface area, volume, branch count)
    - Associated literature
    - Search/filtering by multiple neuron attributes

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "neuron"
        )
        self.query_mode = tool_config.get("fields", {}).get("query_mode", "id")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the NeuroMorpho API call."""
        try:
            endpoint = self.endpoint_type
            mode = self.query_mode

            if endpoint == "neuron" and mode == "id":
                return self._get_neuron_by_id(arguments)
            elif endpoint == "neuron" and mode == "search":
                return self._search_neurons(arguments)
            elif endpoint == "morphometry":
                return self._get_morphometry(arguments)
            elif endpoint == "neuron" and mode == "fields":
                return self._get_field_values(arguments)
            elif endpoint == "literature" and mode == "search":
                return self._search_literature(arguments)
            elif endpoint == "literature" and mode == "id":
                return self._get_literature_by_id(arguments)
            elif endpoint == "pvec":
                return self._get_persistence_vector(arguments)
            else:
                return {
                    "status": "error",
                    "error": f"Unknown endpoint/mode: {endpoint}/{mode}",
                }

        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"NeuroMorpho API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to NeuroMorpho API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            # `bool(e.response)` is `requests.Response.ok`, which is False for
            # every 4xx/5xx response -- so `e.response else "unknown"` always
            # discarded the real status code on an actual HTTP error. Use an
            # explicit None check, and surface the upstream JSON body's own
            # "message" field (e.g. "Requested neuron not found") when present.
            status = e.response.status_code if e.response is not None else "unknown"
            detail = None
            if e.response is not None:
                try:
                    detail = e.response.json().get("message")
                except ValueError:
                    pass
            base = f"NeuroMorpho API HTTP error: {status}"
            return {
                "status": "error",
                "error": f"{base} ({detail})" if detail else base,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying NeuroMorpho: {str(e)}",
            }

    def _valid_fields(self, kind: str) -> Any:
        """The field names NeuroMorpho will search, from its own /fields route.

        ``kind`` is 'neuron' or 'literature'; the two use different spellings
        for the same thing ('brain_region' against 'brainRegion'). Returns None
        when the list cannot be read, so a rejection is still reported.
        """
        cached = getattr(self, "_field_cache", None)
        if cached is None:
            cached = self._field_cache = {}
        if kind not in cached:
            try:
                response = requests.get(
                    f"{NEUROMORPHO_BASE_URL}/{kind}/fields", timeout=self.timeout
                )
                response.raise_for_status()
                body = response.json()
            except Exception:
                return None
            names = None
            if isinstance(body, dict):
                for value in body.values():
                    if isinstance(value, list):
                        names = [str(item) for item in value]
                        break
            cached[kind] = names
        return cached[kind]

    def _rejected_query(self, data: Any, kind: str, fields: Dict[str, Any]):
        """An error NeuroMorpho answers with HTTP 200, or None.

        A query naming a field the index does not have comes back as
        ``{"status": 500, "error": ..., "message": "... undefined field
        brain_region ..."}`` with HTTP 200 and no ``_embedded`` block, so
        reading the rows alone reported 'success, 0 results' for a query the
        service had refused.
        """
        if not isinstance(data, dict) or "message" not in data:
            return None
        if "_embedded" in data or "fields" in data or "page" in data:
            return None
        message = str(data.get("message") or "").strip()
        detail = message.split(";")[0][:300] or "query refused"
        # Two shapes carry the same cause: "undefined field X" from a search,
        # and a Solr stats URL carrying stats.field=X from the /fields route.
        undefined = re.search(r"undefined field (\S+)", message)
        if undefined is None:
            undefined = re.search(r"stats\.field=([^&\s]+)", message)
        if undefined is not None:
            detail = f"the index has no field '{undefined.group(1)}'"
        parameter = None
        valid = self._valid_fields(kind)
        if valid is not None:
            for name, value in fields.items():
                if value and str(value) not in valid:
                    parameter = name
                    break
        error = f"NeuroMorpho refused the query: {detail}"
        if valid is not None:
            error += (
                f". The searchable {kind} fields are: {', '.join(valid)}."
                " NeuroMorpho spells neuron and publication fields differently"
                " (brain_region against brainRegion)."
            )
        result = {"status": "error", "error": error}
        if parameter:
            result["parameter"] = parameter
        return result

    def _get_neuron_by_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a neuron by its numeric ID or name."""
        neuron_id = arguments.get("neuron_id")
        neuron_name = arguments.get("neuron_name")

        if neuron_id is not None:
            url = f"{NEUROMORPHO_BASE_URL}/neuron/id/{neuron_id}"
        elif neuron_name:
            url = f"{NEUROMORPHO_BASE_URL}/neuron/name/{neuron_name}"
        else:
            return {
                "status": "error",
                "error": "Either neuron_id or neuron_name is required",
            }

        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        return {
            "status": "success",
            "data": data,
            "metadata": {"total_results": 1},
        }

    @staticmethod
    def _lucene_term(value: Any) -> str:
        """Quote a multi-word query value so it stays a single search term.

        Fix-R4A-4: NeuroMorpho's Solr-style endpoint splits an unquoted
        multi-word value on whitespace and matches only the trailing token, so
        query_value="entorhinal cortex" was executed as "cortex". Confirmed
        live that it returned the identical 872 hits as query_value="cortex"
        -- topped by zebra-finch song-nucleus neurons -- while the quoted form
        returns the correct 3431 entorhinal-cortex reconstructions.
        """
        text = str(value).strip()
        if not text or (text.startswith('"') and text.endswith('"')):
            return text
        return f'"{text}"' if any(c.isspace() for c in text) else text

    @staticmethod
    def _page_controls(arguments: Dict[str, Any], default_size: int):
        page = arguments.get("page", 0)
        if isinstance(page, bool) or not isinstance(page, int) or page < 0:
            return {
                "status": "error",
                "error": "page must be a non-negative integer",
                "parameter": "page",
            }
        size = arguments.get("size", default_size)
        if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 500:
            return {
                "status": "error",
                "error": "size must be an integer between 1 and 500",
                "parameter": "size",
            }
        return page, size

    @staticmethod
    def _page_metadata(page_info, page, size, returned):
        total = page_info.get("totalElements", returned)
        total_pages = page_info.get("totalPages", 1)
        current = page_info.get("number", page)
        actual_size = page_info.get("size", size)
        has_more = current + 1 < total_pages
        truncated = current > 0 or has_more
        return {
            "total_results": total,
            "total_pages": total_pages,
            "current_page": current,
            "page_size": actual_size,
            "returned": returned,
            "has_more": has_more,
            "next_page": current + 1 if has_more else None,
            "truncated": truncated,
            "result_set_complete": not truncated,
        }

    def _search_neurons(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search neurons by field criteria."""
        query_field = arguments.get("query_field", "species")
        query_value = arguments.get("query_value", "")
        filter_field = arguments.get("filter_field")
        filter_value = arguments.get("filter_value")
        controls = self._page_controls(arguments, default_size=20)
        if isinstance(controls, dict):
            return controls
        page, size = controls

        if not isinstance(query_value, str) or not query_value.strip():
            return {
                "status": "error",
                "error": "query_value must be a non-empty string",
                "parameter": "query_value",
            }
        query_value = query_value.strip()

        if bool(filter_field) != bool(filter_value):
            missing = "filter_value" if filter_field else "filter_field"
            return {
                "status": "error",
                "error": "filter_field and filter_value must be provided together",
                "parameter": missing,
            }
        if filter_field is not None and (
            not isinstance(filter_field, str)
            or not isinstance(filter_value, str)
            or not filter_field.strip()
            or not filter_value.strip()
        ):
            return {
                "status": "error",
                "error": "filter_field and filter_value must be non-empty strings",
                "parameter": "filter_field",
            }

        url = f"{NEUROMORPHO_BASE_URL}/neuron/select"
        params = {
            "q": f"{query_field}:{self._lucene_term(query_value)}",
            "page": page,
            "size": size,
        }

        # Add filter query if specified
        if filter_field and filter_value:
            params["fq"] = f"{filter_field}:{self._lucene_term(filter_value)}"

        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        refused = self._rejected_query(
            data,
            "neuron",
            {"query_field": query_field, "filter_field": filter_field},
        )
        if refused:
            return refused

        neurons = data.get("_embedded", {}).get("neuronResources", [])
        page_info = data.get("page", {})

        return {
            "status": "success",
            "data": neurons,
            "metadata": self._page_metadata(page_info, page, size, len(neurons)),
        }

    def _get_morphometry(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get morphometric measurements for a neuron."""
        neuron_id = arguments.get("neuron_id")
        neuron_name = arguments.get("neuron_name")

        if neuron_id is not None:
            url = f"{NEUROMORPHO_BASE_URL}/morphometry/id/{neuron_id}"
        elif neuron_name:
            url = f"{NEUROMORPHO_BASE_URL}/morphometry/name/{neuron_name}"
        else:
            return {
                "status": "error",
                "error": "Either neuron_id or neuron_name is required",
            }

        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        return {
            "status": "success",
            "data": data,
            "metadata": {"total_results": 1},
        }

    def _search_literature(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search source-publication (literature) records by field criteria.

        Searchable fields include neuroscience-specific ones such as
        brainRegion, cellType, tracingSystem, species, journal, doi, pmid.
        """
        query_field = arguments.get("query_field", "brainRegion")
        query_value = arguments.get("query_value", "")
        controls = self._page_controls(arguments, default_size=20)
        if isinstance(controls, dict):
            return controls
        page, size = controls

        if not isinstance(query_value, str) or not query_value.strip():
            return {
                "status": "error",
                "error": "query_value must be a non-empty string",
                "parameter": "query_value",
            }
        query_value = query_value.strip()

        url = f"{NEUROMORPHO_BASE_URL}/literature/select"
        params = {
            "q": f"{query_field}:{self._lucene_term(query_value)}",
            "page": page,
            "size": size,
        }

        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        refused = self._rejected_query(data, "literature", {"query_field": query_field})
        if refused:
            return refused

        articles = data.get("_embedded", {}).get("publicationResources", [])
        page_info = data.get("page", {})

        return {
            "status": "success",
            "data": articles,
            "metadata": self._page_metadata(page_info, page, size, len(articles)),
        }

    def _get_literature_by_id(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a single source-publication record by NeuroMorpho article_id."""
        article_id = arguments.get("article_id")
        if not article_id:
            return {"status": "error", "error": "article_id is required"}

        url = f"{NEUROMORPHO_BASE_URL}/literature/id/{article_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        return {
            "status": "success",
            "data": data,
            "metadata": {"total_results": 1},
        }

    def _get_persistence_vector(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get the persistence vector (TMD signature) for a neuron.

        The persistence vector is a 100-coefficient Topological Morphology
        Descriptor shape signature with a scaling factor, used for ML
        clustering/classification of dendritic morphology.
        """
        neuron_id = arguments.get("neuron_id")
        if neuron_id is None:
            return {"status": "error", "error": "neuron_id is required"}

        url = f"{NEUROMORPHO_BASE_URL}/pvec/id/{neuron_id}"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        coefficients = data.get("coefficients") or []
        return {
            "status": "success",
            "data": data,
            "metadata": {
                "total_results": 1,
                "neuron_id": data.get("neuron_id", neuron_id),
                "num_coefficients": len(coefficients),
            },
        }

    def _get_field_values(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get available values for a neuron metadata field."""
        field_name = arguments.get("field_name", "species")
        if not isinstance(field_name, str) or not field_name.strip():
            return {
                "status": "error",
                "error": "field_name must be a non-empty string",
                "parameter": "field_name",
            }
        controls = self._page_controls(arguments, default_size=500)
        if isinstance(controls, dict):
            return controls
        page, size = controls
        field_name = field_name.strip()

        url = f"{NEUROMORPHO_BASE_URL}/neuron/fields/{field_name}"
        params = {"page": page, "size": size}

        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        refused = self._rejected_query(data, "neuron", {"field_name": field_name})
        if refused:
            return refused

        fields = data.get("fields", [])
        page_info = data.get("page", {})

        return {
            "status": "success",
            "data": fields,
            "metadata": {
                "field_name": field_name,
                **self._page_metadata(page_info, page, size, len(fields)),
            },
        }
