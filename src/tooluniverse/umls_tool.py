import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .http_utils import redact_url_secrets
from .tool_registry import register_tool

UMLS_BASE_URL = "https://uts-ws.nlm.nih.gov/rest"


@register_tool("UMLSRESTTool")
class UMLSRESTTool(BaseTool):
    """Base class for UMLS REST API tools."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        fields = tool_config.get("fields", {})
        self.endpoint_template = fields.get("endpoint", "")
        self.base_url = fields.get("base_url", UMLS_BASE_URL)
        self.default_sabs = fields.get("sabs")

    def _get_api_key(self) -> Optional[str]:
        """Resolve the UMLS key for the active request."""
        api_key = self.credential("UMLS_API_KEY")
        if not api_key:
            return None
        return api_key

    def _supports_page_size(self) -> bool:
        """Whether this tool's endpoint documents a pageSize parameter.

        /search is the only endpoint behind these tools that lists one. The
        content endpoints (/content/current/CUI/{cui}) document apiKey alone
        and return a single concept.
        """
        return self.endpoint_template.startswith("/search")

    def _build_url(self, arguments: Dict[str, Any]) -> str:
        """Build the full URL from endpoint template and arguments."""
        endpoint = self.endpoint_template

        # Replace {cui} placeholder
        if "{cui}" in endpoint:
            cui = arguments.get("cui", "")
            endpoint = endpoint.replace("{cui}", cui)

        return f"{self.base_url}{endpoint}"

    def _make_request(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Make request to UMLS API."""
        api_key = self._get_api_key()
        if not api_key:
            return {
                "status": "error",
                "error": (
                    "UMLS API key required. "
                    "Provide UMLS_API_KEY as a request credential or environment variable. "
                    "Register for a free API key at: "
                    "https://uts.nlm.nih.gov/uts/"
                ),
            }

        url = self._build_url(arguments)

        # Build query parameters
        params = {"apiKey": api_key}

        # Handle search query
        if "query" in arguments:
            params["string"] = arguments["query"]

        # Handle source abbreviations
        if "sabs" in arguments and arguments["sabs"]:
            params["sabs"] = arguments["sabs"]
        elif "version" in arguments:
            # For ICD tools, use version parameter
            params["sabs"] = arguments["version"]
        elif self.default_sabs:
            params["sabs"] = self.default_sabs

        # Paging. NLM's own documentation for /search says "Each search
        # request returns a single page of up to 200 results; pagination is no
        # longer supported", and its parameter table has no pageNumber row:
        # pageSize is listed with valid value 200, default 200, "Fixed value;
        # pagination is not supported". /content/current/CUI/{cui} returns one
        # concept and documents no paging parameter at all. So pageNumber is
        # not sent on either endpoint any more, and pageSize only where it is
        # documented. It used to be capped at 25, which asked the service for
        # an eighth of the page it serves by default.
        ignored = []
        if arguments.get("pageNumber") is not None:
            ignored.append("pageNumber")
        if self._supports_page_size():
            if arguments.get("pageSize") is not None:
                try:
                    params["pageSize"] = max(1, min(int(arguments["pageSize"]), 200))
                except (TypeError, ValueError):
                    return {
                        "status": "error",
                        "error": "pageSize must be a whole number from 1 to 200",
                    }
        elif arguments.get("pageSize") is not None:
            ignored.append("pageSize")

        try:
            resp = requests.get(url, params=params, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            metadata = {
                "source": "UMLS (Unified Medical Language System)",
                "endpoint": url,
                # Only what was really sent: an argument listed in
                # ignored_arguments is absent here rather than echoed as
                # though UMLS had acted on it.
                "query": {k: v for k, v in params.items() if k != "apiKey"},
                "note": (
                    "UMLS provides access to multiple medical terminologies. "
                    "Register for free API key at: https://uts.nlm.nih.gov/uts/"
                ),
            }
            if self._supports_page_size():
                metadata["pagination"] = (
                    "UMLS /search answers with a single page of at most 200 "
                    "results and supports no pagination, so there is no "
                    "further page to fetch. data.result.recCount is how many "
                    "records the query matched in all; narrow the query (sabs, "
                    "a more specific string) to see matches beyond the page."
                )
            if ignored:
                metadata["ignored_arguments"] = ignored
                metadata["ignored_note"] = (
                    f"{', '.join(ignored)} was not sent: this UMLS endpoint "
                    "does not support it, so no paging was applied."
                )
            return {
                "status": "success",
                "data": data,
                "metadata": metadata,
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Request failed: {redact_url_secrets(str(e))}",
            }
        except ValueError as e:
            return {"status": "error", "error": f"Failed to parse JSON: {str(e)}"}

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        return self._make_request(arguments)
