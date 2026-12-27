"""Web search tools for ToolUniverse using DDGS plus opt-in hosted backends
(Parallel Search MCP, SerpBase, Firecrawl Search, Context Search, Outcrawl Search,
Sofya Search, Keenable Search, SpecStream Search API, SearchApi)."""

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from html import unescape
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

import requests

from .base_tool import BaseTool
from .extras import install_hint
from .tool_registry import register_tool


def BaseMCPClient(*args: Any, **kwargs: Any) -> Any:
    """Create the MCP client, importing the MCP library only at that moment.

    Only the optional Parallel service speaks MCP; importing the client at the
    top of this file made every web search load the whole library. The name is
    that of the class because tests replace ``web_search_tool.BaseMCPClient``.
    """
    from .mcp_client_tool import BaseMCPClient as client_class

    return client_class(*args, **kwargs)


PARALLEL_SEARCH_MCP_URL = "https://search.parallel.ai/mcp"
PARALLEL_PROVIDER_NOTICE = (
    "Query sent to Parallel's hosted third-party Search MCP service at "
    f"{PARALLEL_SEARCH_MCP_URL}. ToolUniverse region and safesearch controls "
    "are not applied by this backend; do not submit sensitive or "
    "patient-identifying information."
)

SERPBASE_SEARCH_URL = "https://api.serpbase.dev/google/search"
SERPBASE_PROVIDER_NOTICE = (
    "Query sent to SerpBase's hosted third-party Google-SERP API at "
    f"{SERPBASE_SEARCH_URL} (billed per request). ToolUniverse safesearch "
    "control is not applied by this backend; do not submit sensitive or "
    "patient-identifying information."
)

FIRECRAWL_SEARCH_URL = "https://api.firecrawl.dev/v2/search"
FIRECRAWL_PROVIDER_NOTICE = (
    "Query sent to Firecrawl's hosted third-party Search API at "
    f"{FIRECRAWL_SEARCH_URL}. ToolUniverse region is applied as a country "
    "code only and safesearch as a two-state filter by this backend; do not "
    "submit sensitive or patient-identifying information."
)
CONTEXT_SEARCH_URL = "https://api.context.dev/v1/search"
CONTEXT_PROVIDER_NOTICE = (
    "Query sent to Context.dev's hosted third-party Search API at "
    f"{CONTEXT_SEARCH_URL} (billed against the account's credits). "
    "ToolUniverse region and safesearch controls are not applied by this "
    "backend; do not submit sensitive or patient-identifying information."
)
_CONTEXT_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
KEENABLE_PUBLIC_SEARCH_URL = "https://api.keenable.ai/v1/search/public"
KEENABLE_SEARCH_URL = "https://api.keenable.ai/v1/search"
KEENABLE_PROVIDER_NOTICE = (
    "Query sent to Keenable's hosted third-party Search API at "
    "https://api.keenable.ai. ToolUniverse region and safesearch controls are "
    "not applied by this backend; do not submit sensitive or "
    "patient-identifying information."
)
# Keenable's ``snippet`` can be a long page excerpt; its ``description`` is
# the short summary. Fall back to a truncated snippet when there is none.
_KEENABLE_SNIPPET_MAX_CHARS = 500
# Region prefixes in the web_search enum that are not ISO 3166-1 alpha-2
# country codes ("uk-en" is the United Kingdom; "ja-jp" is Japan).
_COUNTRY_CODE_OVERRIDES = {"uk": "GB", "ja": "JP"}

OUTCRAWL_SEARCH_URL = "https://api.outcrawl.ai/v1/search"
OUTCRAWL_PROVIDER_NOTICE = (
    "Query sent to Outcrawl's hosted third-party Search API at "
    f"{OUTCRAWL_SEARCH_URL} (billed in credits against the account). "
    "ToolUniverse region and safesearch controls are not applied by this "
    "backend; do not submit sensitive or patient-identifying information."
)
# Outcrawl returns at most 20 hits per request.
_OUTCRAWL_MAX_LIMIT = 20

SOFYA_SEARCH_URL = "https://sofya.co/v1/search"
SOFYA_PROVIDER_NOTICE = (
    "Query sent to Sofya's hosted third-party Search API at "
    f"{SOFYA_SEARCH_URL} (billed in credits against the account). "
    "ToolUniverse region and safesearch controls are not applied by this "
    "backend; do not submit sensitive or patient-identifying information."
)
# Sofya accepts max_results from 1 to 20.
_SOFYA_MAX_RESULTS = 20

SPECSTREAM_SEARCH_URL = "https://api.specstream.ai/v1/web-search"
SPECSTREAM_PROVIDER_NOTICE = (
    "Query sent to SpecStream's hosted third-party Search API at "
    f"{SPECSTREAM_SEARCH_URL} (billed per search against the account's "
    "balance). ToolUniverse region is applied as a country code only by this "
    "backend; do not submit sensitive or patient-identifying information."
)
# ToolUniverse safesearch levels mapped to SpecStream's ``safe`` values.
_SPECSTREAM_SAFE_LEVELS = {"on": "strict", "moderate": "moderate", "off": "off"}
# SpecStream accepts ``num`` from 1 to 100.
_SPECSTREAM_MAX_NUM = 100

SEARCHAPI_SEARCH_URL = "https://www.searchapi.io/api/v1/search"
SEARCHAPI_PROVIDER_NOTICE = (
    "Query sent to SearchApi's hosted third-party Google Search API at "
    f"{SEARCHAPI_SEARCH_URL}; do not submit sensitive or patient-identifying "
    "information."
)
# ToolUniverse regions mapped to Google's ``gl`` (country) and ``hl`` (language).
# "cn-zh" needs a full Chinese locale, and "ja-jp" lists the language first.
_SEARCHAPI_REGIONS = {
    "us-en": ("us", "en"),
    "cn-zh": ("cn", "zh-cn"),
    "uk-en": ("uk", "en"),
    "de-de": ("de", "de"),
    "fr-fr": ("fr", "fr"),
    "ja-jp": ("jp", "ja"),
}
# ToolUniverse safesearch levels mapped to Google SafeSearch settings.
_SEARCHAPI_SAFE_LEVELS = {"on": "active", "moderate": "blur", "off": "off"}
# A search without results is an HTTP 200 with this ``error``.
_SEARCHAPI_NO_RESULTS = "Google didn't return any results."
# Seconds a search may take in total, resolving Google redirects included. Kept
# below the 60-second request timeout that some MCP clients use, so that slow
# links cost their URL and not the whole search.
_SEARCHAPI_TOTAL_BUDGET = 55


def _country_code_from_region(region: str) -> str:
    """Map a DDGS-style region such as ``uk-en`` to an ISO country code.

    Firecrawl and SpecStream both take only an ISO 3166-1 alpha-2 country code
    as ``country``; the language half of the ToolUniverse region has no
    equivalent and is not sent.
    """
    country, _, _ = (region or "").partition("-")
    country = country.strip().lower()
    if not country:
        return "US"
    return _COUNTRY_CODE_OVERRIDES.get(country, country.upper())


@register_tool("WebSearchTool")
class WebSearchTool(BaseTool):
    """
    Web search tool using DDGS library.

    This tool performs web searches using the DDGS library which supports
    multiple search engines including Google, Bing, Brave, Yahoo, DuckDuckGo, etc.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        # DDGS instance will be created per request to avoid session issues

    def _search_with_ddgs(
        self,
        query: str,
        max_results: int = 10,
        backend: str = "auto",
        region: str = "us-en",
        safesearch: str = "moderate",
    ) -> List[Dict[str, Any]]:
        """
        Perform a web search using DDGS library and return formatted results.

        Args:
            query: Search query string
            max_results: Maximum number of results to return
            backend: Search engine backend (auto, google, bing, brave, etc.)
            region: Search region (e.g., 'us-en', 'cn-zh')
            safesearch: Safe search level ('on', 'moderate', 'off')

        Returns:
            List of search results with title, url, and snippet
        """
        # Run DDGS in a subprocess so native-library panics cannot crash the
        # current ToolUniverse process.
        payload = {
            "query": query,
            "max_results": max_results,
            "backend": backend,
            "region": region,
            "safesearch": safesearch,
        }
        ddgs_script = """
import json
import sys
from ddgs import DDGS

args = json.loads(sys.argv[1])
results = list(
    DDGS().text(
        query=args["query"],
        max_results=args["max_results"],
        backend=args["backend"],
        region=args["region"],
        safesearch=args["safesearch"],
    )
)
print(json.dumps(results))
"""

        # The script above imports ddgs, and it runs under this interpreter, so
        # find_spec here predicts the child exactly. Checking first turns
        # "DDGS subprocess failed with exit code 1: ModuleNotFoundError: No
        # module named 'ddgs'" into something the caller can act on.
        if importlib.util.find_spec("ddgs") is None:
            raise RuntimeError(
                f"ddgs is required for web search. {install_hint('websearch', 'ddgs')}"
            )

        completed = subprocess.run(
            [sys.executable, "-c", ddgs_script, json.dumps(payload)],
            capture_output=True,
            text=True,
            timeout=30,
        )

        if completed.returncode != 0:
            stderr_preview = (completed.stderr or "").strip()[:300]
            stdout_preview = (completed.stdout or "").strip()[:300]
            detail = stderr_preview or stdout_preview or "Unknown subprocess failure"
            raise RuntimeError(
                f"DDGS subprocess failed with exit code {completed.returncode}: {detail}"
            )

        try:
            search_results = json.loads(completed.stdout or "[]")
        except json.JSONDecodeError as error:
            raise RuntimeError(
                f"DDGS subprocess returned invalid JSON: {str(error)}"
            ) from error

        # Convert DDGS results to our expected format
        results = []
        for i, result in enumerate(search_results):
            results.append(
                {
                    "title": result.get("title", ""),
                    "url": result.get("href", ""),
                    "snippet": result.get("body", ""),
                    "rank": i + 1,
                }
            )

        return results

    def _search_with_parallel(
        self, query: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Search with Parallel Search MCP and normalize its structured results."""
        client = BaseMCPClient(PARALLEL_SEARCH_MCP_URL, transport="http", timeout=30)
        response = client._run_with_cleanup(
            lambda: client._make_mcp_request(
                "tools/call",
                {
                    "name": "web_search",
                    "arguments": {
                        "objective": query,
                        "search_queries": [query],
                    },
                },
            )
        )

        if response.get("isError"):
            raise RuntimeError("Parallel Search MCP returned an error")

        structured_content = response.get("structuredContent") or response.get(
            "structured_content"
        )
        if not isinstance(structured_content, dict):
            raise RuntimeError(
                "Parallel Search MCP response did not include structured content"
            )

        search_results = structured_content.get("results")
        if not isinstance(search_results, list):
            raise RuntimeError(
                "Parallel Search MCP structured content did not include results"
            )

        results = []
        for result in search_results:
            if not isinstance(result, dict):
                continue

            url = result.get("url")
            if not isinstance(url, str) or not url:
                continue

            title = result.get("title")
            excerpts = result.get("excerpts")
            if isinstance(excerpts, list):
                snippet = "\n\n".join(
                    excerpt for excerpt in excerpts if isinstance(excerpt, str)
                )
            else:
                snippet = ""

            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": url,
                    "snippet": snippet,
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_serpbase(
        self, query: str, max_results: int, region: str = "us-en"
    ) -> List[Dict[str, Any]]:
        """Search with SerpBase's real Google-SERP API and normalize its results.

        Requires SERPBASE_API_KEY. SerpBase returns HTTP 200 even for
        authentication/quota errors, with the failure indicated in the JSON
        body's ``error`` field rather than the status code, so that field is
        checked explicitly rather than relying on ``raise_for_status()`` alone.
        """
        api_key = self.credential("SERPBASE_API_KEY") or ""
        if not api_key:
            raise RuntimeError(
                "SERPBASE_API_KEY environment variable is not set. "
                "Request a key at https://serpbase.dev."
            )

        country, _, language = region.partition("-")
        payload = {"q": query, "gl": country or "us", "hl": language or "en"}

        response = requests.post(
            SERPBASE_SEARCH_URL,
            json=payload,
            headers={"X-API-Key": api_key},
            timeout=30,
        )
        response.raise_for_status()
        data = response.json()

        if data.get("error"):
            raise RuntimeError(f"SerpBase API error: {data['error']}")

        organic = data.get("organic")
        if not isinstance(organic, list):
            raise RuntimeError("SerpBase response did not include organic results")

        results = []
        for item in organic:
            if not isinstance(item, dict):
                continue
            link = item.get("link") or item.get("url")
            if not isinstance(link, str) or not link:
                continue
            title = item.get("title")
            snippet = item.get("snippet")
            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": link,
                    "snippet": snippet if isinstance(snippet, str) else "",
                    "rank": item.get("rank", len(results) + 1),
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_firecrawl(
        self,
        query: str,
        max_results: int,
        region: str = "us-en",
        safesearch: str = "moderate",
    ) -> List[Dict[str, Any]]:
        """Search with Firecrawl's Search API and normalize its web results.

        Works without a key: Firecrawl caps keyless requests per IP per day
        (requests and credits) and answers HTTP 429 past the cap. When
        FIRECRAWL_API_KEY resolves -- from the request's credential scope when
        one is active, otherwise from the environment -- searches are billed
        against that account's credits and get its higher rate limits.
        Resolving per call rather than at construction is what lets one hosted
        process serve several users' keys. Firecrawl reports
        failures through the HTTP status code with ``{"success": false,
        "error": ...}`` in the body, so the body is read first to keep that
        message, then the status is enforced.
        """
        headers: Dict[str, str] = {}
        api_key = (self.credential("FIRECRAWL_API_KEY") or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        payload: Dict[str, Any] = {
            "query": query,
            "limit": max_results,
            "sources": ["web"],
            "country": _country_code_from_region(region),
            # Firecrawl defaults to query-relevant "highlights", which can be
            # several KB of markdown per result. Ask for plain provider
            # snippets so `snippet` stays comparable to the other backends.
            "highlights": False,
        }
        # Firecrawl's filter is two-state: ``safe: true`` filters, omitting it
        # does not. ToolUniverse's "on" and its default "moderate" both enable
        # the filter (the conservative reading); only an explicit "off" leaves
        # it unset.
        if safesearch in ("on", "moderate"):
            payload["safe"] = True

        response = requests.post(
            FIRECRAWL_SEARCH_URL,
            json=payload,
            headers=headers,
            timeout=30,
        )

        try:
            data = response.json()
        except ValueError:
            data = None
        body_error = data.get("error") if isinstance(data, dict) else None

        if response.status_code == 402:
            detail = f" {body_error}" if body_error else ""
            raise RuntimeError(
                f"Firecrawl Search account is out of credits (HTTP 402).{detail}"
            )
        if response.status_code == 429:
            if api_key:
                hint = "The account's per-minute search rate limit was exceeded."
            else:
                hint = (
                    "Keyless requests are capped per IP per day; set "
                    "FIRECRAWL_API_KEY to use the account's limits instead."
                )
            detail = f" {body_error}." if body_error else ""
            raise RuntimeError(
                f"Firecrawl Search rate limit reached (HTTP 429).{detail} {hint}"
            )
        if response.status_code >= 400:
            message = body_error or response.reason or "request failed"
            details = data.get("details") if isinstance(data, dict) else None
            if details:
                message = f"{message} {details}"
            raise RuntimeError(
                f"Firecrawl Search API error (HTTP {response.status_code}): {message}"
            )

        if not isinstance(data, dict):
            raise RuntimeError("Firecrawl Search response was not a JSON object")
        if not data.get("success", False):
            raise RuntimeError(
                f"Firecrawl Search API error: {body_error or 'unknown error'}"
            )

        payload_data = data.get("data")
        web_results = (
            payload_data.get("web") if isinstance(payload_data, dict) else None
        )
        if not isinstance(web_results, list):
            raise RuntimeError("Firecrawl Search response did not include web results")

        results = []
        for item in web_results:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            title = item.get("title")
            description = item.get("description")
            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": url,
                    "snippet": description if isinstance(description, str) else "",
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_context(
        self, query: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Search Context's web index with query-relevant Highlights.

        Resolve credentials per call so hosted callers retain their own key
        scope. Empty Highlights fall back to the search description; provider
        error bodies and transport exception text are never returned.
        """
        api_key = (self.credential("CONTEXT_DEV_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "CONTEXT_DEV_API_KEY environment variable is not set. "
                "Create a key at https://context.dev/signup."
            )
        if len(query) > 500:
            raise RuntimeError(
                "Context Search query must contain at most 500 characters."
            )

        try:
            with requests.post(
                CONTEXT_SEARCH_URL,
                json={
                    "query": query,
                    "limit": max_results,
                    "index": {"id": "web", "highlights": {}},
                },
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "User-Agent": "ToolUniverse/1.0",
                },
                timeout=30,
                allow_redirects=False,
                stream=True,
            ) as response:
                if response.status_code == 401:
                    raise RuntimeError(
                        "Context Search rejected CONTEXT_DEV_API_KEY (HTTP 401)."
                    )
                if response.status_code == 402:
                    raise RuntimeError(
                        "Context Search account is out of credits (HTTP 402)."
                    )
                if response.status_code == 403:
                    raise RuntimeError(
                        "Context Search access denied (HTTP 403). Check the key's permissions."
                    )
                if response.status_code == 429:
                    raise RuntimeError("Context Search rate limit reached (HTTP 429).")
                if not 200 <= response.status_code < 300:
                    raise RuntimeError(
                        f"Context Search API error (HTTP {response.status_code})."
                    )
                try:
                    body = bytearray()
                    for chunk in response.iter_content(chunk_size=65536):
                        body.extend(chunk)
                        if len(body) > _CONTEXT_MAX_RESPONSE_BYTES:
                            raise RuntimeError(
                                "Context Search response exceeded the size limit."
                            )
                    data = json.loads(body)
                except ValueError:
                    raise RuntimeError(
                        "Context Search response was not valid JSON."
                    ) from None
        except requests.RequestException:
            raise RuntimeError("Context Search request failed.") from None

        raw_results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(raw_results, list):
            raise RuntimeError("Context Search response did not include results.")

        results = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url.strip():
                continue
            url = url.strip()
            if len(url) > 2048:
                continue
            try:
                parsed = urlparse(url)
                if (
                    parsed.scheme not in ("http", "https")
                    or not parsed.hostname
                    or parsed.username is not None
                    or parsed.password is not None
                ):
                    continue
            except ValueError:
                continue
            highlights = item.get("highlights")
            snippet = (
                "\n\n".join(
                    text
                    for text in highlights
                    if isinstance(text, str) and text.strip()
                )
                if isinstance(highlights, list)
                else ""
            )
            if not snippet:
                description = item.get("description")
                snippet = description if isinstance(description, str) else ""
            title = item.get("title")
            results.append(
                {
                    "title": title[:512] if isinstance(title, str) else "",
                    "url": url,
                    "snippet": snippet[:4000],
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break
        if raw_results and not results:
            raise RuntimeError(
                "Context Search response did not include valid web results."
            )
        return results

    def _search_with_outcrawl(
        self, query: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Search with Outcrawl's Search API and normalize its hits.

        Requires OUTCRAWL_API_KEY, resolved per call from the request's
        credential scope when one is active, otherwise from the environment.
        Outcrawl returns at most 20 hits per request, so ``limit`` is capped
        there. Failures come back as a non-2xx status with a JSON body; the
        body is read first to keep its message, then the status is enforced.
        """
        api_key = (self.credential("OUTCRAWL_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "OUTCRAWL_API_KEY environment variable is not set. "
                "Request a key at https://outcrawl.ai."
            )

        response = requests.post(
            OUTCRAWL_SEARCH_URL,
            json={"query": query, "limit": min(max_results, _OUTCRAWL_MAX_LIMIT)},
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "ToolUniverse/1.0",
            },
            timeout=30,
        )

        try:
            data = response.json()
        except ValueError:
            data = None
        body_error = None
        if isinstance(data, dict):
            body_error = data.get("message") or data.get("error")
            if isinstance(body_error, dict):
                body_error = body_error.get("message")
            if not isinstance(body_error, str):
                body_error = None

        if response.status_code == 401:
            raise RuntimeError("Outcrawl Search rejected OUTCRAWL_API_KEY (HTTP 401).")
        if response.status_code == 402:
            detail = f" {body_error}" if body_error else ""
            raise RuntimeError(
                f"Outcrawl Search account is out of credits (HTTP 402).{detail}"
            )
        if response.status_code == 429:
            detail = f" {body_error}" if body_error else ""
            raise RuntimeError(
                f"Outcrawl Search rate limit reached (HTTP 429).{detail}"
            )
        if response.status_code >= 400:
            message = body_error or response.reason or "request failed"
            raise RuntimeError(
                f"Outcrawl Search API error (HTTP {response.status_code}): {message}"
            )

        if not isinstance(data, dict):
            raise RuntimeError("Outcrawl Search response was not a JSON object")
        hits = data.get("hits")
        if not isinstance(hits, list):
            raise RuntimeError("Outcrawl Search response did not include hits")

        results = []
        for item in hits:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            title = item.get("title")
            snippet = item.get("snippet")
            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": url,
                    "snippet": snippet if isinstance(snippet, str) else "",
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_sofya(self, query: str, max_results: int) -> List[Dict[str, Any]]:
        """Search with Sofya's Search API and normalize its results.

        Requires SOFYA_API_KEY, resolved per call from the request's
        credential scope when one is active, otherwise from the environment.
        Sofya accepts ``max_results`` from 1 to 20, so it is capped there.
        ``search_depth`` is ``snippets``: result snippets are returned without
        reading the pages. Failures come back as a non-2xx status with a JSON
        body of ``error`` (a code) and ``detail`` (a message); the body is read
        first to keep its message, then the status is enforced.
        """
        api_key = (self.credential("SOFYA_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "SOFYA_API_KEY environment variable is not set. "
                "Create a key at https://sofya.co/dashboard."
            )

        response = requests.post(
            SOFYA_SEARCH_URL,
            json={
                "query": query,
                "max_results": min(max_results, _SOFYA_MAX_RESULTS),
                "search_depth": "snippets",
            },
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "ToolUniverse/1.0",
            },
            timeout=30,
        )

        try:
            data = response.json()
        except ValueError:
            data = None
        error_code = None
        body_error = None
        if isinstance(data, dict):
            error_code = data.get("error")
            if not isinstance(error_code, str):
                error_code = None
            body_error = data.get("detail")
            if not isinstance(body_error, str) or not body_error:
                body_error = error_code

        if response.status_code == 401:
            raise RuntimeError("Sofya Search rejected SOFYA_API_KEY (HTTP 401).")
        if response.status_code == 402:
            detail = f" {body_error}" if body_error else ""
            if error_code == "key_cap_reached":
                raise RuntimeError(
                    "Sofya Search key reached the spending limit set by its "
                    f"owner (HTTP 402).{detail}"
                )
            raise RuntimeError(
                f"Sofya Search account is out of credits (HTTP 402).{detail}"
            )
        if response.status_code == 429:
            detail = f" {body_error}" if body_error else ""
            raise RuntimeError(f"Sofya Search rate limit reached (HTTP 429).{detail}")
        if response.status_code >= 400:
            message = body_error or response.reason or "request failed"
            raise RuntimeError(
                f"Sofya Search API error (HTTP {response.status_code}): {message}"
            )

        if not isinstance(data, dict):
            raise RuntimeError("Sofya Search response was not a JSON object")
        raw_results = data.get("results")
        if not isinstance(raw_results, list):
            raise RuntimeError("Sofya Search response did not include results")

        results = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            title = item.get("title")
            snippet = item.get("description")
            if not isinstance(snippet, str) or not snippet:
                snippet = item.get("content")
            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": url,
                    "snippet": snippet if isinstance(snippet, str) else "",
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_keenable(
        self, query: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Search with Keenable's Search API and normalize its results.

        Works without a key via the public endpoint. When KEENABLE_API_KEY
        resolves (request credential scope first, then the environment) the
        keyed endpoint is used with the key in ``X-API-Key``.
        """
        headers: Dict[str, str] = {"X-Keenable-Title": "ToolUniverse"}
        api_key = (self.credential("KEENABLE_API_KEY") or "").strip()
        url = KEENABLE_PUBLIC_SEARCH_URL
        if api_key:
            headers["X-API-Key"] = api_key
            url = KEENABLE_SEARCH_URL

        response = requests.post(
            url,
            json={"query": query, "max_results": max_results},
            headers=headers,
            timeout=30,
        )
        if response.status_code == 429:
            hint = (
                ""
                if api_key
                else " Set KEENABLE_API_KEY to use the keyed endpoint's limits."
            )
            raise RuntimeError(f"Keenable Search rate limit reached (HTTP 429).{hint}")
        response.raise_for_status()
        data = response.json()
        raw_results = data.get("results") if isinstance(data, dict) else None
        if not isinstance(raw_results, list):
            raise RuntimeError("Keenable Search response did not include results")

        results = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            link = item.get("url")
            if not isinstance(link, str) or not link:
                continue
            title = item.get("title")
            snippet = item.get("description")
            if not isinstance(snippet, str) or not snippet:
                snippet = item.get("snippet")
                snippet = (
                    snippet[:_KEENABLE_SNIPPET_MAX_CHARS]
                    if isinstance(snippet, str)
                    else ""
                )
            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": link,
                    "snippet": snippet,
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_specstream(
        self,
        query: str,
        max_results: int,
        region: str = "us-en",
        safesearch: str = "moderate",
    ) -> List[Dict[str, Any]]:
        """Search with the SpecStream Search API and normalize its sources.

        Requires SPECSTREAM_API_KEY, resolved per call from the request's
        credential scope when one is active, otherwise from the environment.
        ``speed=fast`` returns the ranked results with their snippets and no
        written answer. The country half of ``region`` is sent as an ISO code
        and ``safesearch`` maps to ``safe``. Failures come back as a non-2xx
        status with ``{"error": {"code", "message"}}`` in the body; the body is
        read first to keep its message, then the status is enforced.
        """
        api_key = (self.credential("SPECSTREAM_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "SPECSTREAM_API_KEY environment variable is not set. "
                "Request a key at https://specstream.ai/signup."
            )

        params: Dict[str, Any] = {
            "q": query,
            "num": max(1, min(max_results, _SPECSTREAM_MAX_NUM)),
            "speed": "fast",
            "country": _country_code_from_region(region),
        }
        safe = _SPECSTREAM_SAFE_LEVELS.get(safesearch)
        if safe:
            params["safe"] = safe

        response = requests.get(
            SPECSTREAM_SEARCH_URL,
            params=params,
            headers={
                "Authorization": f"Bearer {api_key}",
                "User-Agent": "ToolUniverse/1.0",
            },
            timeout=30,
        )

        try:
            data = response.json()
        except ValueError:
            data = None
        body_error = None
        if isinstance(data, dict) and isinstance(data.get("error"), dict):
            body_error = data["error"].get("message")
            if not isinstance(body_error, str):
                body_error = None

        if response.status_code == 401:
            raise RuntimeError(
                "SpecStream Search API rejected SPECSTREAM_API_KEY (HTTP 401)."
            )
        if response.status_code == 402:
            detail = f" {body_error}" if body_error else ""
            raise RuntimeError(
                "SpecStream Search API account balance or spending limit "
                f"reached (HTTP 402).{detail}"
            )
        if response.status_code == 503:
            retry_after = response.headers.get("Retry-After")
            hint = f" Retry after {retry_after} seconds." if retry_after else ""
            raise RuntimeError(
                f"SpecStream Search API is busy or the per-minute call limit was "
                f"reached (HTTP 503).{hint}"
            )
        if response.status_code >= 400:
            message = body_error or response.reason or "request failed"
            raise RuntimeError(
                f"SpecStream Search API error (HTTP {response.status_code}): {message}"
            )

        if not isinstance(data, dict):
            raise RuntimeError("SpecStream Search API response was not a JSON object")
        payload_data = data.get("data")
        sources = (
            payload_data.get("sources") if isinstance(payload_data, dict) else None
        )
        if not isinstance(sources, list):
            raise RuntimeError("SpecStream Search API response did not include sources")

        results = []
        for item in sources:
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            if not isinstance(url, str) or not url:
                continue
            title = item.get("title")
            snippet = item.get("snippet")
            results.append(
                {
                    "title": title if isinstance(title, str) else "",
                    "url": url,
                    "snippet": snippet if isinstance(snippet, str) else "",
                    "rank": len(results) + 1,
                }
            )
            if len(results) >= max_results:
                break

        return results

    def _search_with_searchapi(
        self,
        query: str,
        max_results: int,
        region: str = "us-en",
        safesearch: str = "moderate",
    ) -> List[Dict[str, Any]]:
        """Search Google with SearchApi and normalize its organic results.

        Requires SEARCHAPI_API_KEY, resolved per call from the request's
        credential scope when one is active, otherwise from the environment.
        One request returns one Google page, so at most about 10 results.
        ``region`` maps to ``gl`` and ``hl`` and ``safesearch`` to ``safe``.

        Google returns some links as opaque ``google.com/goto`` redirects, which
        SearchApi marks with a ``link_token``. A redirect is flagged with
        ``url_is_redirect`` and names its site in the title, unless
        SEARCHAPI_RESOLVE_LINKS is on and it was exchanged for the publisher URL
        (see ``_resolve_searchapi_redirects``).
        """
        api_key = (self.credential("SEARCHAPI_API_KEY") or "").strip()
        if not api_key:
            raise RuntimeError(
                "SEARCHAPI_API_KEY environment variable is not set. "
                "Create a key at https://www.searchapi.io."
            )
        if not (api_key.isascii() and api_key.isprintable()):
            # requests would echo the whole header, key included, in its error.
            raise RuntimeError(
                "SEARCHAPI_API_KEY contains characters that are not valid in an "
                "HTTP header."
            )
        headers = {
            "Authorization": f"Bearer {api_key}",
            "User-Agent": "ToolUniverse/1.0",
        }

        params: Dict[str, Any] = {"engine": "google", "q": query}
        if region in _SEARCHAPI_REGIONS:
            params["gl"], params["hl"] = _SEARCHAPI_REGIONS[region]
        if safesearch in _SEARCHAPI_SAFE_LEVELS:
            params["safe"] = _SEARCHAPI_SAFE_LEVELS[safesearch]

        deadline = time.monotonic() + _SEARCHAPI_TOTAL_BUDGET
        response = requests.get(
            SEARCHAPI_SEARCH_URL,
            params=params,
            headers=headers,
            timeout=30,
            allow_redirects=False,
        )

        try:
            data = response.json()
        except ValueError:
            data = None
        body_error = data.get("error") if isinstance(data, dict) else None
        if not isinstance(body_error, str):
            body_error = None

        if response.status_code == 401:
            raise RuntimeError("SearchApi rejected SEARCHAPI_API_KEY (HTTP 401).")
        if response.status_code == 429:
            detail = f" {body_error}" if body_error else ""
            raise RuntimeError(f"SearchApi rate limit reached (HTTP 429).{detail}")
        if response.status_code != 200:
            message = body_error or response.reason or "request failed"
            raise RuntimeError(
                f"SearchApi error (HTTP {response.status_code}): {message}"
            )

        if body_error == _SEARCHAPI_NO_RESULTS:
            return []
        if body_error:
            raise RuntimeError(f"SearchApi error: {body_error}")
        if not isinstance(data, dict):
            raise RuntimeError("SearchApi response was not a JSON object")
        organic = data.get("organic_results")
        if organic is None and "search_metadata" in data:
            # A completed search whose page had no organic results.
            return []
        if not isinstance(organic, list):
            raise RuntimeError("SearchApi response did not include organic_results")

        results = []
        redirects = {}
        for item in organic:
            if not isinstance(item, dict):
                continue
            url = item.get("link")
            if not isinstance(url, str) or not url:
                continue
            title = item.get("title")
            snippet = item.get("snippet")
            result = {
                "title": title if isinstance(title, str) else "",
                "url": url,
                "snippet": snippet if isinstance(snippet, str) else "",
                "rank": len(results) + 1,
            }
            token = item.get("link_token")
            if isinstance(token, str) and token:
                redirects[str(len(results))] = (token, item.get("domain"))
            results.append(result)
            if len(results) >= max_results:
                break
        if organic and not results:
            raise RuntimeError("SearchApi organic_results had no usable link")

        # Off by default: it can turn a search of seconds into one of a minute.
        resolved: Dict[str, str] = {}
        switch = os.getenv("SEARCHAPI_RESOLVE_LINKS", "").strip().lower()
        if switch in ("1", "true", "yes", "on"):
            resolved = self._resolve_searchapi_redirects(
                {row_id: token for row_id, (token, _) in redirects.items()},
                headers,
                deadline,
            )
        for row_id, (_, site) in redirects.items():
            result = results[int(row_id)]
            if row_id in resolved:
                result["url"] = resolved[row_id]
                continue
            result["url_is_redirect"] = True
            if isinstance(site, str) and site:
                result["title"] = f"{result['title']} ({site})".strip()

        return results

    def _resolve_searchapi_redirects(
        self, pending: Dict[str, str], headers: Dict[str, str], deadline: float
    ) -> Dict[str, str]:
        """Exchange SearchApi link tokens for publisher URLs, keyed like ``pending``.

        All tokens go in one Google Resolve call per round. A token that is not
        ready yet is sent again after the response's ``retry_after``, until
        ``deadline`` and for at most two rounds in a row without progress.
        Tokens that do not resolve are left out of the return value: a failure
        here never turns a successful search into an error.
        """
        resolved: Dict[str, str] = {}
        pending = dict(pending)
        rounds_without_progress = 0
        while pending and rounds_without_progress < 2:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                response = requests.post(
                    SEARCHAPI_SEARCH_URL,
                    params={"engine": "google_resolve"},
                    json={
                        "results": [
                            {"link_token": token, "id": row_id}
                            for row_id, token in pending.items()
                        ]
                    },
                    headers=headers,
                    timeout=remaining,
                    allow_redirects=False,
                )
                data = response.json() if response.status_code == 200 else None
            except (requests.RequestException, ValueError):
                break
            entries = data.get("results") if isinstance(data, dict) else None
            if not isinstance(entries, list):
                break

            resolved_before = len(resolved)
            for entry in entries:
                row_id = entry.get("id") if isinstance(entry, dict) else None
                if not isinstance(row_id, str) or row_id not in pending:
                    continue
                if entry.get("link_token"):
                    # With an error it never resolves; without one it is not ready.
                    if entry.get("error"):
                        del pending[row_id]
                    continue
                del pending[row_id]
                link = entry.get("link")
                if isinstance(link, str) and link.startswith(("http://", "https://")):
                    resolved[row_id] = link

            if len(resolved) > resolved_before:
                rounds_without_progress = 0
            else:
                rounds_without_progress += 1
            retry_after = data.get("retry_after")
            wait = max(0, retry_after) if isinstance(retry_after, (int, float)) else 0
            if not pending or time.monotonic() + wait >= deadline:
                break
            time.sleep(wait)

        return resolved

    def _search_with_fallback(
        self,
        query: str,
        max_results: int,
        backend: str,
        region: str,
        safesearch: str,
    ) -> Tuple[
        List[Dict[str, Any]],
        Optional[str],
        List[str],
        Optional[str],
        Dict[str, str],
    ]:
        """
        Search with backend fallback strategy.

        Returns:
            (results, backend_used, attempted_backends, warning, provider_errors)
        """
        attempted_backends = []
        last_error = None
        provider_errors: Dict[str, str] = {}
        had_empty_success = False
        backends_to_try = [backend]
        stop_ddgs_backends = False

        if backend == "parallel":
            attempted_backends.append("parallel")
            try:
                results = self._search_with_parallel(
                    query=query, max_results=max_results
                )
                if results:
                    return (
                        results,
                        "parallel",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["parallel"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding Parallel to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "serpbase":
            attempted_backends.append("serpbase")
            try:
                results = self._search_with_serpbase(
                    query=query, max_results=max_results, region=region
                )
                if results:
                    return (
                        results,
                        "serpbase",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["serpbase"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding SerpBase to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "firecrawl":
            attempted_backends.append("firecrawl")
            try:
                results = self._search_with_firecrawl(
                    query=query,
                    max_results=max_results,
                    region=region,
                    safesearch=safesearch,
                )
                if results:
                    return (
                        results,
                        "firecrawl",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["firecrawl"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding Firecrawl to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "context":
            attempted_backends.append("context")
            try:
                results = self._search_with_context(
                    query=query, max_results=max_results
                )
                if results:
                    return results, "context", attempted_backends, None, provider_errors
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["context"] = str(error)
            backends_to_try = ["auto"]
        elif backend == "outcrawl":
            attempted_backends.append("outcrawl")
            try:
                results = self._search_with_outcrawl(
                    query=query, max_results=max_results
                )
                if results:
                    return (
                        results,
                        "outcrawl",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["outcrawl"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding Outcrawl to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "sofya":
            attempted_backends.append("sofya")
            try:
                results = self._search_with_sofya(query=query, max_results=max_results)
                if results:
                    return (
                        results,
                        "sofya",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["sofya"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding Sofya to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "keenable":
            attempted_backends.append("keenable")
            try:
                results = self._search_with_keenable(
                    query=query, max_results=max_results
                )
                if results:
                    return (
                        results,
                        "keenable",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["keenable"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding Keenable to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "specstream":
            attempted_backends.append("specstream")
            try:
                results = self._search_with_specstream(
                    query=query,
                    max_results=max_results,
                    region=region,
                    safesearch=safesearch,
                )
                if results:
                    return (
                        results,
                        "specstream",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["specstream"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding SpecStream to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "searchapi":
            attempted_backends.append("searchapi")
            try:
                results = self._search_with_searchapi(
                    query=query,
                    max_results=max_results,
                    region=region,
                    safesearch=safesearch,
                )
                if results:
                    return (
                        results,
                        "searchapi",
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors["searchapi"] = str(error)

            # Explicit providers fall back to DDGS auto today. Preserve that
            # contract without adding SearchApi to the default provider chain.
            backends_to_try = ["auto"]
        elif backend == "auto":
            # Try the explicit DuckDuckGo backend first. It tends to fail with
            # regular Python exceptions in restricted environments, while some
            # other backends can trigger native panics.
            backends_to_try = ["duckduckgo", "auto", "bing", "brave"]
        else:
            backends_to_try.append("auto")

        seen = set()
        unique_backends = []
        for backend_name in backends_to_try:
            if backend_name not in seen:
                seen.add(backend_name)
                unique_backends.append(backend_name)

        for backend_name in unique_backends:
            if stop_ddgs_backends:
                break

            attempted_backends.append(backend_name)
            try:
                results = self._search_with_ddgs(
                    query=query,
                    max_results=max_results,
                    backend=backend_name,
                    region=region,
                    safesearch=safesearch,
                )
                if results:
                    return (
                        results,
                        backend_name,
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                error_str = str(error)
                last_error = error_str
                provider_errors[backend_name] = error_str
                # If DNS resolution is unavailable, additional DDGS backends
                # are unlikely to help and may trigger avoidable native panics.
                if any(
                    token in error_str
                    for token in [
                        "NameResolutionError",
                        "nodename nor servname provided",
                        "Temporary failure in name resolution",
                    ]
                ):
                    stop_ddgs_backends = True
                continue

        # Fallback providers that do not depend on DDGS.
        provider_chain = [
            ("duckduckgo_html", self._search_with_duckduckgo_html),
            ("wikipedia_api", self._search_with_wikipedia_api),
        ]

        for provider_name, provider_func in provider_chain:
            attempted_backends.append(provider_name)
            try:
                results = provider_func(query=query, max_results=max_results)
                if results:
                    return (
                        results,
                        provider_name,
                        attempted_backends,
                        None,
                        provider_errors,
                    )
                had_empty_success = True
            except Exception as error:
                last_error = str(error)
                provider_errors[provider_name] = str(error)
                continue

        # Return clean empty set + last error context when every provider fails
        # or no provider had results.
        if had_empty_success:
            return [], "empty", attempted_backends, None, provider_errors

        warning = (
            "All search providers failed"
            if provider_errors
            else (last_error or "No search providers returned results")
        )
        return [], "none", attempted_backends, warning, provider_errors

    def _search_with_duckduckgo_html(
        self, query: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Fallback provider: parse DuckDuckGo HTML results without DDGS."""
        response = requests.get(
            "https://duckduckgo.com/html/",
            params={"q": query},
            timeout=15,
            headers={"User-Agent": "ToolUniverse/1.0"},
        )
        response.raise_for_status()
        html_text = response.text

        result_pattern = re.compile(
            r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>',
            flags=re.IGNORECASE | re.DOTALL,
        )
        snippet_pattern = re.compile(
            r'<a[^>]*class="result__snippet"[^>]*>(.*?)</a>',
            flags=re.IGNORECASE | re.DOTALL,
        )

        anchors = result_pattern.findall(html_text)
        snippets = snippet_pattern.findall(html_text)
        results = []

        for index, (href, raw_title) in enumerate(anchors[:max_results], start=1):
            parsed_href = href
            if href.startswith("/l/?") or "uddg=" in href:
                parsed = urlparse(href)
                query_map = parse_qs(parsed.query)
                uddg_values = query_map.get("uddg")
                if uddg_values:
                    # parse_qs already percent-decodes query values. Decoding a
                    # second time corrupts destinations that intentionally
                    # contain escaped reserved characters (for example %2B).
                    parsed_href = uddg_values[0]

            clean_title = unescape(re.sub(r"<[^>]+>", "", raw_title)).strip()
            raw_snippet = snippets[index - 1] if index - 1 < len(snippets) else ""
            clean_snippet = unescape(re.sub(r"<[^>]+>", "", raw_snippet)).strip()

            if not parsed_href:
                continue

            results.append(
                {
                    "title": clean_title,
                    "url": parsed_href,
                    "snippet": clean_snippet,
                    "rank": index,
                }
            )

        return results

    def _search_with_wikipedia_api(
        self, query: str, max_results: int
    ) -> List[Dict[str, Any]]:
        """Fallback provider: Wikipedia OpenSearch API."""
        response = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "opensearch",
                "search": query,
                "limit": max_results,
                "namespace": 0,
                "format": "json",
            },
            timeout=15,
            headers={"User-Agent": "ToolUniverse/1.0"},
        )
        response.raise_for_status()
        data = response.json()

        if not isinstance(data, list) or len(data) < 4:
            return []

        titles = data[1] if isinstance(data[1], list) else []
        descriptions = data[2] if isinstance(data[2], list) else []
        urls = data[3] if isinstance(data[3], list) else []

        results = []
        for index, title in enumerate(titles[:max_results], start=1):
            url = urls[index - 1] if index - 1 < len(urls) else ""
            snippet = descriptions[index - 1] if index - 1 < len(descriptions) else ""
            if not url:
                continue
            results.append(
                {
                    "title": str(title),
                    "url": str(url),
                    "snippet": str(snippet),
                    "rank": index,
                }
            )
        return results

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute web search using DDGS.

        Args:
            arguments: Dictionary containing:
                - query: Search query string
                - max_results: Maximum number of results (default: 10)
                - search_type: Type of search (default: 'general')
                - backend: Search engine backend (default: 'auto')
                - region: Search region (default: 'us-en')
                - safesearch: Safe search level (default: 'moderate')

        Returns:
            Dictionary containing search results
        """
        try:
            query = arguments.get("query", "").strip()
            max_results = int(arguments.get("max_results", 10))
            search_type = arguments.get("search_type", "general")
            backend = arguments.get("backend", "auto")
            region = arguments.get("region", "us-en")
            safesearch = arguments.get("safesearch", "moderate")

            if not query:
                error_msg = "Query parameter is required"
                return {
                    "status": "error",
                    "error": error_msg,
                    "data": {
                        "status": "error",
                        "error": error_msg,
                        "query": "",
                        "total_results": 0,
                        "results": [],
                    },
                }

            if backend in ("parallel", "context", "outcrawl", "sofya", "keenable"):
                unsupported_controls = []
                if region != "us-en":
                    unsupported_controls.append("region")
                if safesearch != "moderate":
                    unsupported_controls.append("safesearch")
                if unsupported_controls:
                    controls = ", ".join(unsupported_controls)
                    error_msg = (
                        f"The {backend.capitalize()} backend does not support non-default "
                        f"ToolUniverse controls: {controls}. Omit these controls "
                        "or use a DDGS backend."
                    )
                    return {
                        "status": "error",
                        "error": error_msg,
                        "data": {
                            "status": "error",
                            "error": error_msg,
                            "query": query,
                            "total_results": 0,
                            "results": [],
                        },
                    }

            if backend == "serpbase" and safesearch != "moderate":
                error_msg = (
                    "The SerpBase backend does not support the safesearch "
                    "control. Omit it or use a DDGS backend."
                )
                return {
                    "status": "error",
                    "error": error_msg,
                    "data": {
                        "status": "error",
                        "error": error_msg,
                        "query": query,
                        "total_results": 0,
                        "results": [],
                    },
                }

            # Validate max_results
            max_results = max(1, min(max_results, 50))  # Limit between 1-50

            # Modify query based on search type
            if search_type == "api_documentation":
                query = f"{query} API documentation python library"
            elif search_type == "python_packages":
                query = f"{query} python package pypi"
            elif search_type == "github":
                query = f"{query} site:github.com"

            # Perform search using fallback backends to improve reliability.
            (
                results,
                backend_used,
                attempted_backends,
                search_warning,
                provider_errors,
            ) = self._search_with_fallback(
                query=query,
                max_results=max_results,
                backend=backend,
                region=region,
                safesearch=safesearch,
            )

            if search_warning:
                response = {
                    "status": "success",
                    "warning": search_warning,
                    "data": {
                        "status": "success",
                        "query": query,
                        "search_type": search_type,
                        "total_results": 0,
                        "results": [],
                        "attempted_backends": attempted_backends,
                        "backend_used": backend_used or "none",
                        "all_providers_failed": backend_used == "none",
                        "provider_errors": provider_errors,
                        "warning": search_warning,
                    },
                }
                if "parallel" in attempted_backends:
                    response["data"]["provider_notice"] = PARALLEL_PROVIDER_NOTICE
                if "serpbase" in attempted_backends:
                    response["data"]["provider_notice"] = SERPBASE_PROVIDER_NOTICE
                if "firecrawl" in attempted_backends:
                    response["data"]["provider_notice"] = FIRECRAWL_PROVIDER_NOTICE
                if "context" in attempted_backends:
                    response["data"]["provider_notice"] = CONTEXT_PROVIDER_NOTICE
                if "outcrawl" in attempted_backends:
                    response["data"]["provider_notice"] = OUTCRAWL_PROVIDER_NOTICE
                if "sofya" in attempted_backends:
                    response["data"]["provider_notice"] = SOFYA_PROVIDER_NOTICE
                if "keenable" in attempted_backends:
                    response["data"]["provider_notice"] = KEENABLE_PROVIDER_NOTICE
                if "specstream" in attempted_backends:
                    response["data"]["provider_notice"] = SPECSTREAM_PROVIDER_NOTICE
                if "searchapi" in attempted_backends:
                    response["data"]["provider_notice"] = SEARCHAPI_PROVIDER_NOTICE
                return response

            # Add rate limiting to be respectful
            time.sleep(0.5)

            result_data = {
                "status": "success",
                "query": query,
                "search_type": search_type,
                "total_results": len(results),
                "results": results,
                "backend_used": backend_used or backend,
                "attempted_backends": attempted_backends,
            }
            if provider_errors:
                result_data["provider_errors"] = provider_errors
            if "parallel" in attempted_backends:
                result_data["provider_notice"] = PARALLEL_PROVIDER_NOTICE
            if "serpbase" in attempted_backends:
                result_data["provider_notice"] = SERPBASE_PROVIDER_NOTICE
            if "firecrawl" in attempted_backends:
                result_data["provider_notice"] = FIRECRAWL_PROVIDER_NOTICE
            if "context" in attempted_backends:
                result_data["provider_notice"] = CONTEXT_PROVIDER_NOTICE
            if "outcrawl" in attempted_backends:
                result_data["provider_notice"] = OUTCRAWL_PROVIDER_NOTICE
            if "sofya" in attempted_backends:
                result_data["provider_notice"] = SOFYA_PROVIDER_NOTICE
            if "keenable" in attempted_backends:
                result_data["provider_notice"] = KEENABLE_PROVIDER_NOTICE
            if "specstream" in attempted_backends:
                result_data["provider_notice"] = SPECSTREAM_PROVIDER_NOTICE
            if "searchapi" in attempted_backends:
                result_data["provider_notice"] = SEARCHAPI_PROVIDER_NOTICE

            return {"status": "success", "data": result_data}

        except Exception as e:
            error_msg = str(e)
            return {
                "status": "error",
                "error": error_msg,
                "data": {
                    "status": "error",
                    "error": error_msg,
                    "query": arguments.get("query", ""),
                    "total_results": 0,
                    "results": [],
                },
            }


@register_tool("WebAPIDocumentationSearchTool")
class WebAPIDocumentationSearchTool(WebSearchTool):
    """
    Specialized web search tool for API documentation and Python libraries.

    This tool is optimized for finding API documentation, Python packages,
    and technical resources using DDGS with multiple search engines.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute API documentation focused search.

        Args:
            arguments: Dictionary containing:
                - query: Search query string
                - max_results: Maximum number of results (default: 10)
                - focus: Focus area ('api_docs', 'python_packages', etc.)
                - backend: Search engine backend (default: 'auto')

        Returns:
            Dictionary containing search results
        """
        try:
            query = arguments.get("query", "").strip()
            focus = arguments.get("focus", "api_docs")
            backend = arguments.get("backend", "auto")

            if not query:
                error_msg = "Query parameter is required"
                return {
                    "status": "error",
                    "error": error_msg,
                    "data": {
                        "status": "error",
                        "error": error_msg,
                        "query": "",
                        "total_results": 0,
                        "results": [],
                    },
                }

            # Modify query based on focus
            if focus == "api_docs":
                enhanced_query = f'"{query}" API documentation official docs'
            elif focus == "python_packages":
                enhanced_query = f'"{query}" python package pypi install pip'
            elif focus == "github_repos":
                enhanced_query = f'"{query}" github repository source code'
            else:
                enhanced_query = f'"{query}" documentation API reference'

            # The query is already focus-enhanced above. Pass it through the
            # parent as a general search so it is not enhanced a second time,
            # and do not mutate the caller's arguments dictionary.
            parent_arguments = {
                **arguments,
                "query": enhanced_query,
                "search_type": "general",
                "backend": backend,
            }

            result = super().run(parent_arguments)

            # Extract data from parent result and add focus-specific metadata
            if result["status"] == "success" and "data" in result:
                result_data = result["data"]
                result_data["search_type"] = "api_documentation"
                result_data["focus"] = focus
                result_data["enhanced_query"] = enhanced_query

                # Filter results for better relevance
                if focus == "python_packages":
                    result_data["results"] = [
                        r
                        for r in result_data["results"]
                        if (
                            "pypi.org" in r.get("url", "")
                            or "python" in r.get("title", "").lower()
                        )
                    ]
                elif focus == "github_repos":
                    result_data["results"] = [
                        r
                        for r in result_data["results"]
                        if "github.com" in r.get("url", "")
                    ]

                # Update total_results after filtering
                result_data["total_results"] = len(result_data["results"])

                return {"status": "success", "data": result_data}

            return result

        except Exception as e:
            error_msg = str(e)
            return {
                "status": "error",
                "error": error_msg,
                "data": {
                    "status": "error",
                    "error": error_msg,
                    "query": arguments.get("query", ""),
                    "total_results": 0,
                    "results": [],
                },
            }
