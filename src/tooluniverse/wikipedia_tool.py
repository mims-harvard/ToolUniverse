"""
Wikipedia tools for ToolUniverse using MediaWiki API.

This module provides access to Wikipedia articles, search, and content
extraction using the public MediaWiki API. No API key is required.
"""

import re

import requests
from .answer_status import with_success_status
from .base_tool import BaseTool
from .tool_registry import register_tool

_LANGUAGE_CODE = re.compile(r"[a-z]+(-[a-z]+)*", re.IGNORECASE)


def _language_error(language):
    """An error for anything but a code such as "en" or "zh-min-nan".

    The code becomes part of the host name, so it decides which site is asked.
    """
    if isinstance(language, str) and _LANGUAGE_CODE.fullmatch(language):
        return None
    return {
        "status": "error",
        "error": (
            f"`language` must be a Wikipedia language code such as 'en', 'zh' "
            f"or 'simple', not {language!r}."
        ),
    }


@register_tool("WikipediaSearchTool")
class WikipediaSearchTool(BaseTool):
    """
    Search Wikipedia articles using MediaWiki API.

    Parameters (arguments):
        query (str): Search query string
        limit (int): Maximum number of results to return (default: 10, max: 50)
        language (str): Wikipedia language code (default: "en")
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://{language}.wikipedia.org/w/api.php"

    def run(self, arguments=None):
        arguments = arguments or {}
        query = arguments.get("query", "").strip()
        limit = arguments.get("limit", 10)
        language = arguments.get("language") or "en"
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        if not query:
            return {"status": "error", "error": "`query` parameter is required."}

        # Validate limit
        limit = max(1, min(limit, 50))

        bad_language = _language_error(language)
        if bad_language:
            return bad_language
        api_url = self.base_url.format(language=language)

        params = {
            "action": "query",
            "list": "search",
            "srsearch": query,
            "srlimit": limit,
            "sroffset": offset,
            # totalhits gives the true size of the result set, and
            # suggestion the did-you-mean term; without srinfo the tool could
            # not tell the caller a page of 10 apart from the 1,000+ matches
            # the query actually had.
            "srinfo": "totalhits|suggestion",
            "srprop": "size|wordcount|timestamp|snippet",
            "format": "json",
            "srnamespace": 0,  # Only search in main namespace (articles)
        }

        headers = {
            "User-Agent": "ToolUniverse/1.0 (https://github.com)",
        }

        try:
            resp = requests.get(api_url, params=params, headers=headers, timeout=30)
            resp.raise_for_status()
            data = resp.json()

            if "error" in data:
                return {
                    "status": "error",
                    "error": f"Wikipedia API error: {data['error']}",
                }

            query_block = data.get("query", {})
            search_results = query_block.get("search", [])
            results = []
            for item in search_results:
                results.append(
                    {
                        "title": item.get("title", ""),
                        # The stable page id, which is in every search row and
                        # is what Wikipedia_get_content/get_summary resolve a
                        # title to internally; returning only the title left
                        # the caller to re-search for it.
                        "pageid": item.get("pageid"),
                        "snippet": item.get("snippet", ""),
                        "size": item.get("size", 0),
                        "wordcount": item.get("wordcount", 0),
                        "timestamp": item.get("timestamp", ""),
                    }
                )

            # searchinfo.totalhits is the size of the whole result set; the
            # `continue.sroffset` cursor says there is another page. Reporting
            # len(results) as `total_results` hid both.
            search_info = query_block.get("searchinfo", {})
            total_hits = search_info.get("totalhits")
            next_offset = data.get("continue", {}).get("sroffset")
            has_more = next_offset is not None

            return with_success_status(
                {
                    "query": query,
                    "language": language,
                    "offset": offset,
                    # Kept as the per-page count it has always documented.
                    "total_results": len(results),
                    "returned": len(results),
                    # The true number of articles matching the query.
                    "total_hits": total_hits,
                    "suggestion": search_info.get("suggestion"),
                    "has_more": has_more,
                    "next_offset": next_offset,
                    "truncated": has_more or offset > 0,
                    "result_set_complete": offset == 0 and not has_more,
                    "results": results,
                }
            )

        except requests.RequestException as e:
            return {
                "status": "error",
                "error": "Network/API error calling Wikipedia",
                "reason": str(e),
            }
        except (ValueError, KeyError) as e:
            return {
                "status": "error",
                "error": "Failed to parse Wikipedia API response",
                "reason": str(e),
            }


@register_tool("WikipediaContentTool")
class WikipediaContentTool(BaseTool):
    """
    Extract content from Wikipedia articles using MediaWiki API.

    Parameters (arguments):
        title (str): Article title (required)
        language (str): Wikipedia language code (default: "en")
        extract_type (str): Type of content - "intro" (first paragraph),
                           "summary" (first few paragraphs), or "full"
                           (entire article) (default: "summary")
        max_chars (int): Maximum characters for summary/extract
            (default: 2000)
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://{language}.wikipedia.org/w/api.php"

    def run(self, arguments=None):
        arguments = arguments or {}
        title = arguments.get("title", "").strip()
        language = arguments.get("language") or "en"
        extract_type = arguments.get("extract_type", "summary")
        max_chars = arguments.get("max_chars", 2000)
        try:
            link_limit = min(max(1, int(arguments.get("link_limit", 20))), 500)
        except (TypeError, ValueError):
            link_limit = 20
        links_continue = arguments.get("links_continue")

        if not title:
            return {"status": "error", "error": "`title` parameter is required."}

        bad_language = _language_error(language)
        if bad_language:
            return bad_language
        api_url = self.base_url.format(language=language)

        # Determine what to extract
        if extract_type == "intro":
            exintro = True
            explaintext = True
        elif extract_type == "summary":
            exintro = True
            explaintext = True
        elif extract_type == "full":
            exintro = False
            explaintext = True
        else:
            exintro = True
            explaintext = True

        exchars = max_chars if extract_type != "full" else None
        params = {
            "action": "query",
            "titles": title,
            "prop": "extracts|info|links",
            "exintro": exintro,
            "explaintext": explaintext,
            "exchars": exchars,
            "format": "json",
            "inprop": "url",
            "pllimit": link_limit,
        }
        if links_continue:
            params["plcontinue"] = links_continue

        # Remove None values
        params = {k: v for k, v in params.items() if v is not None}

        headers = {
            "User-Agent": "ToolUniverse/1.0 (https://github.com)",
        }

        try:
            resp = requests.get(api_url, params=params, headers=headers, timeout=30)
            resp.raise_for_status()
            data = resp.json()

            if "error" in data:
                return {
                    "status": "error",
                    "error": f"Wikipedia API error: {data['error']}",
                }

            pages = data.get("query", {}).get("pages", {})
            if not pages:
                return {"status": "error", "error": f"Article '{title}' not found."}

            # Get first page (should only be one)
            page_id = list(pages.keys())[0]
            page_data = pages[page_id]

            if page_id == "-1":
                return {"status": "error", "error": f"Article '{title}' not found."}

            extract = page_data.get("extract", "")
            fullurl = page_data.get("fullurl", "")
            links = page_data.get("links", [])

            result = {
                "title": page_data.get("title", title),
                "pageid": int(page_id),
                "url": fullurl,
                "content": extract,
                "content_length": len(extract),
                "extract_type": extract_type,
            }

            # Add links if available
            result["links"] = [link.get("title", "") for link in links]
            next_links_continue = data.get("continue", {}).get("plcontinue")
            result["links_returned"] = len(result["links"])
            result["links_has_more"] = bool(next_links_continue)
            result["next_links_continue"] = next_links_continue

            return with_success_status(result)

        except requests.RequestException as e:
            return {
                "status": "error",
                "error": "Network/API error calling Wikipedia",
                "reason": str(e),
            }
        except (ValueError, KeyError) as e:
            return {
                "status": "error",
                "error": "Failed to parse Wikipedia API response",
                "reason": str(e),
            }


@register_tool("WikipediaSummaryTool")
class WikipediaSummaryTool(BaseTool):
    """
    Get a brief summary/introduction from a Wikipedia article.

    This is a convenience tool that extracts just the first
    paragraph(s) of an article.

    Parameters (arguments):
        title (str): Article title (required)
        language (str): Wikipedia language code (default: "en")
        max_chars (int): Maximum characters to return (default: 500)
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.content_tool = WikipediaContentTool(tool_config)

    def run(self, arguments=None):
        arguments = arguments or {}
        # Override extract_type to always get intro
        arguments["extract_type"] = "intro"
        arguments["max_chars"] = arguments.get("max_chars", 500)
        return self.content_tool.run(arguments)
