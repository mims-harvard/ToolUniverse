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

        # Paging. NLM's documentation for /search says "Each search request
        # returns a single page of up to 200 results; pagination is no longer
        # supported", and its parameter table has no pageNumber row. The live
        # service disagrees: measured 2026-12-28 for string=diabetes with
        # pageSize=25, pageNumber 1, 2, 3 and 40 each answered with a different
        # page of 25 (first CUI C0011849, C0271641, C0856885, C6108994) out of
        # recCount 3859, and pageNumber=200 answered with an empty page. So the
        # page number is still sent -- dropping it would leave a caller with
        # the first page and no way past it, and silently, since the service
        # answers page one for a parameter it ignores. pageSize is sent where
        # it is documented, and no longer capped at 25, an eighth of the page
        # the service serves by default. /content/current/CUI/{cui} returns one
        # concept and documents neither parameter.
        ignored = []
        for name, highest in (("pageSize", 200), ("pageNumber", None)):
            value = arguments.get(name)
            if value is None:
                continue
            if not self._supports_page_size():
                ignored.append(name)
                continue
            try:
                number = int(value)
            except (TypeError, ValueError):
                number = 0
            if number < 1 or (highest is not None and number > highest):
                return {
                    "status": "error",
                    "error": f"{name} must be a whole number from 1"
                    + (f" to {highest}" if highest else "")
                    + ".",
                    "parameter": name,
                }
            params[name] = number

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
                    "data.result.recCount is how many records the query matched "
                    "in all. A page holds at most 200; pageNumber walks the "
                    "pages and still worked when last measured, although NLM's "
                    "documentation says /search no longer paginates, so a "
                    "caller who needs every record should also narrow the "
                    "query (sabs, a more specific string)."
                )
            if ignored:
                metadata["ignored_arguments"] = ignored
                metadata["ignored_note"] = (
                    f"{', '.join(ignored)} was not sent: this UMLS endpoint "
                    "answers with one concept and documents no paging, so no "
                    "paging was applied."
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
