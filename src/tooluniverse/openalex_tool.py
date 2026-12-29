import requests
from typing import Any, Dict, Optional
from .base_tool import BaseTool
from .credentials import get_credential
from .http_utils import (
    attempts_note,
    quote_value,
    redact_url_secrets,
    request_with_retry,
)
from .logging_config import get_logger
from .tool_registry import register_tool

logger = get_logger("OpenAlexTool")

# One pooled session for the literature-search helpers below. They used bare
# `requests.get` with no timeout and no retry, so a stalled OpenAlex request
# could hang a tool call indefinitely and a 429 -- the shared anonymous daily
# budget, which this machine hit on 2026-12-24 -- was reported as a failure
# without the one retry that usually clears it.
_SESSION = requests.Session()
_TIMEOUT = 30


def _with_api_key(params):
    """Add the OpenAlex API key when configured.

    The key is an optional query parameter named ``api_key`` and is read from
    ``OPENALEX_API_KEY``. Anonymous requests were confirmed working in the
    live API on 2026-08-11, so absence of a key must not be preclassified as a
    failure; normal HTTP handling below remains authoritative if policy changes.
    """
    key = get_credential("OPENALEX_API_KEY")
    if key:
        params = dict(params or {})
        params["api_key"] = key
    return params


def _upstream_message(resp):
    """The upstream's own explanation, if its body carries one."""
    try:
        body = resp.json()
    except ValueError:
        return ""
    if not isinstance(body, dict):
        return ""
    for key in ("message", "error", "detail"):
        value = body.get(key)
        if isinstance(value, str) and value.strip():
            text = " ".join(value.split())
            # Cut at a sentence end rather than mid-word, so the quote reads as
            # a quote. The whole body stays in `detail`.
            if len(text) > 300:
                cut = text.rfind(". ", 0, 300)
                text = text[: cut + 1] if cut > 120 else text[:300].rstrip() + "..."
            return text
    return ""


def _upstream_error(resp, final_url):
    """Say what the upstream said, in the field a caller reads.

    This used to return `error` = "OpenAlex API error" with the status code, the
    body and the URL beside it. Everything needed was present and the one field
    an agent reads carried none of it: a 429 whose body says the budget resets at
    midnight UTC reads exactly like a malformed query. OpenAlex's 429 explains
    that an unkeyed request draws on a free daily budget shared by every caller
    on the network's IP address, and OPENALEX_API_KEY is already an optional
    credential here, so the refusal names it.
    """
    message = f"OpenAlex API error: HTTP {resp.status_code}"
    upstream = _upstream_message(resp)
    if upstream:
        message = f"{message} -- {upstream}"
    if resp.status_code == 429 and not get_credential("OPENALEX_API_KEY"):
        # The one thing the upstream cannot tell a caller: where this project
        # reads the key from. Its own message already explains the budget.
        message = f"{message} Here the key is read from OPENALEX_API_KEY."
    # Say how long this refusal already took. request_with_retry stamps the
    # count and the seconds on the response, and this error read neither, so a
    # caller told to "retry in 38s" could not tell that the wrapper had already
    # spent a minute retrying on their behalf.
    waited = attempts_note(resp)
    if waited:
        message = f"{message} Refused {waited}."
    return {
        "status": "error",
        "error": redact_url_secrets(message),
        "url": final_url,
        "status_code": resp.status_code,
        "detail": redact_url_secrets((resp.text or "")[:500]),
    }


@register_tool("OpenAlexTool")
class OpenAlexTool(BaseTool):
    """
    Tool to retrieve literature from OpenAlex based on search keywords.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://api.openalex.org/works"

    def run(self, arguments):
        """Main entry point for the tool."""
        # Backwards/UX compatibility: accept common aliases.
        search_keywords = arguments.get("search_keywords") or arguments.get("query")
        if not search_keywords or not str(search_keywords).strip():
            return {
                "status": "error",
                "error": "`search_keywords` (or `query`) parameter is required and must be non-empty.",
            }
        # Fix Round 16: the schema has no `additionalProperties: false`, so a
        # plausible-but-wrong param name (confirmed live: `num_results` and
        # `start_year`, both natural guesses given other ToolUniverse
        # literature tools use those exact names) was silently dropped by
        # jsonschema and the call fell back to defaults/unfiltered results
        # with no error -- a caller asking for "papers since 2023" got
        # 2011/2018 papers back with no indication the year filter never
        # applied. Accept the same common variants already covered for
        # search_keywords/max_results above.
        max_results = arguments.get(
            "max_results", arguments.get("limit", arguments.get("num_results", 10))
        )
        year_from = arguments.get("year_from", arguments.get("start_year", None))
        year_to = arguments.get("year_to", arguments.get("end_year", None))
        open_access = arguments.get("open_access", None)
        require_has_fulltext = bool(arguments.get("require_has_fulltext", False))
        fulltext_terms = arguments.get("fulltext_terms")

        return self.search_literature(
            search_keywords,
            max_results,
            year_from,
            year_to,
            open_access,
            require_has_fulltext=require_has_fulltext,
            fulltext_terms=fulltext_terms,
        )

    def search_literature(
        self,
        search_keywords,
        max_results=10,
        year_from=None,
        year_to=None,
        open_access=None,
        *,
        require_has_fulltext: bool = False,
        fulltext_terms: Optional[list[str]] = None,
    ):
        """
        Search for literature using OpenAlex API.

        Parameters
            search_keywords (str): Keywords to search for in title, abstract, and content.
            max_results (int): Maximum number of results to return (default: 10).
            year_from (int): Start year for publication date filter (optional).
            year_to (int): End year for publication date filter (optional).
            open_access (bool): Filter for open access papers only (optional).

        Returns
            list: List of dictionaries containing paper information.
        """
        # Build query parameters
        params = {
            "search": search_keywords,
            "per-page": min(max_results, 200),  # OpenAlex allows max 200 per page
            "mailto": "support@openalex.org",  # Polite pool access
        }

        # Don't force a sort by citations: for discovery searches it can hide newer,
        # lower-cited but highly relevant works. OpenAlex's default ordering is
        # generally better for keyword search.

        # Add year filters if provided
        filters = []
        if year_from is not None and year_to is not None:
            filters.append(f"publication_year:{year_from}-{year_to}")
        elif year_from is not None:
            filters.append(f"from_publication_date:{year_from}-01-01")
        elif year_to is not None:
            filters.append(f"to_publication_date:{year_to}-12-31")

        # Add open access filter if specified
        if open_access is True:
            filters.append("is_oa:true")
        elif open_access is False:
            filters.append("is_oa:false")

        valid_ft_terms: list[str] = []
        if isinstance(fulltext_terms, list):
            valid_ft_terms = [
                t.strip().replace(",", " ")
                for t in fulltext_terms
                if isinstance(t, str) and t.strip()
            ]
        if valid_ft_terms:
            require_has_fulltext = True
            filters.extend([f"fulltext.search:{t}" for t in valid_ft_terms])

        if require_has_fulltext:
            filters.append("has_fulltext:true")

        if filters:
            params["filter"] = ",".join(filters)

        try:
            response = request_with_retry(
                _SESSION,
                "GET",
                self.base_url,
                params=_with_api_key(params),
                timeout=_TIMEOUT,
            )
            response.raise_for_status()
            data = response.json()

            papers = []
            skipped = 0
            for work in data.get("results", []):
                try:
                    paper_info = self._extract_paper_info(work)
                    papers.append(paper_info)
                except Exception:
                    # Skip papers with missing data rather than failing completely
                    skipped += 1
                    continue

            logger.info(
                "Retrieved %d papers for keywords: '%s'", len(papers), search_keywords
            )

            # OpenAlex reports how many works match; this tool used to discard
            # that and return a bare list, so a caller who asked for 10 papers
            # out of the 253,996 matching "CRISPR base editing" had no way to
            # tell a complete answer from the top of a very long one, nor that
            # this tool cannot reach past its first page. Carry the page
            # envelope on every row, the way PMC_search_papers does, so the
            # historical list return type is unchanged.
            meta = data.get("meta") if isinstance(data.get("meta"), dict) else {}
            total = meta.get("count")
            total = total if isinstance(total, int) else None
            requested = min(max_results, 200)
            page = {
                "total_results": total,
                "returned": len(papers),
                "requested": requested,
                "per_page_cap": 200,
                "has_more": (total is not None and len(papers) < total),
                "result_set_complete": total is not None and len(papers) >= total,
                "paging_note": (
                    "This tool returns one page only: raise max_results (up to "
                    "200) for a larger slice, and use openalex_search_works "
                    "with cursor='*' to page past it."
                ),
            }
            if skipped:
                page["records_skipped"] = skipped
                page["records_skipped_note"] = (
                    f"{skipped} work(s) OpenAlex returned could not be parsed "
                    "and are missing from this page, so `returned` is lower "
                    "than the page OpenAlex sent."
                )
            for paper in papers:
                paper["search_pagination"] = page
            return papers

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": redact_url_secrets(
                    f"Error retrieving data from OpenAlex: {e}"
                ),
            }

    def _extract_paper_info(self, work):
        """
        Extract relevant information from a work object returned by OpenAlex API.

        Parameters
            work (dict): Work object from OpenAlex API response.

        Returns
            dict: Formatted paper information.
        """
        # Extract title
        title = work.get("title", "No title available")

        # Extract abstract (OpenAlex ships it as an inverted index).
        # The buffer used to be a fixed 500 slots, so every word positioned at
        # 500 or beyond was dropped and the abstract ended mid-sentence with
        # nothing saying so -- and `data_quality.has_abstract` still read true.
        # Measured against api.openalex.org on 2026-12-29, 200 works per query:
        # 1 of 169 for "cancer immunotherapy review" ran past position 500, and
        # 12 of 172 for "guideline consensus statement management", the longest
        # ending at position 9,507. Size the buffer from the positions the
        # record actually carries instead.
        abstract = None
        abstract_dict = work.get("abstract_inverted_index")
        if abstract_dict:
            positions = [
                pos
                for word_positions in abstract_dict.values()
                for pos in word_positions
                if isinstance(pos, int) and pos >= 0
            ]
            abstract_words = [""] * ((max(positions) + 1) if positions else 0)
            for word, word_positions in abstract_dict.items():
                for pos in word_positions:
                    if isinstance(pos, int) and 0 <= pos < len(abstract_words):
                        abstract_words[pos] = word
            abstract = " ".join([word for word in abstract_words if word]).strip()

        if not abstract:
            abstract = "Abstract not available"

        # Extract authors
        authors = []
        for authorship in work.get("authorships", []):
            author = authorship.get("author", {})
            author_name = author.get("display_name", "Unknown Author")
            authors.append(author_name)

        # Extract publication year
        publication_year = work.get("publication_year", "Year not available")

        # Extract organizations/affiliations
        organizations = set()
        for authorship in work.get("authorships", []):
            for institution in authorship.get("institutions", []):
                org_name = institution.get("display_name")
                if org_name:
                    organizations.add(org_name)

        # Extract additional useful information
        primary_location = work.get("primary_location") or {}
        source = primary_location.get("source") or {}
        venue = source.get("display_name", "Unknown venue")
        doi = work.get("doi", "No DOI")
        citation_count = work.get("cited_by_count", 0)
        open_access_info = work.get("open_access") or {}
        open_access = open_access_info.get("is_oa", False)
        pdf_url = open_access_info.get("oa_url")
        has_fulltext = bool(work.get("has_fulltext", False))
        content_urls = work.get("content_urls")

        # Extract keywords/concepts
        keywords = []
        concepts = work.get("concepts", [])
        if isinstance(concepts, list):
            for concept in concepts:
                if isinstance(concept, dict):
                    concept_name = concept.get("display_name", "")
                    if concept_name:
                        keywords.append(concept_name)

        # Extract article type
        article_type = work.get("type", "Unknown")

        # Extract publisher. OpenAlex source objects carry the publisher in
        # `host_organization_name` (e.g. "Elsevier BV", "Nature Portfolio");
        # there is no `source.publisher` key, so the previous
        # `source.get("publisher", "Unknown")` reported "Unknown" for every
        # work while the publisher was available all along.
        primary_location = work.get("primary_location") or {}
        source = primary_location.get("source") or {}
        publisher = source.get("host_organization_name") or "Unknown"

        return {
            "title": title,
            "abstract": abstract,
            "authors": authors,
            "year": publication_year,
            "organizations": list(organizations),
            "venue": venue,
            "doi": doi,
            "citation_count": citation_count,
            "open_access": open_access,
            "pdf_url": pdf_url,
            "has_fulltext": has_fulltext,
            "content_urls": content_urls,
            "keywords": keywords if keywords else "Keywords not available",
            "article_type": article_type,
            "publisher": publisher,
            "openalex_id": work.get("id", ""),
            "url": work.get("doi") if work.get("doi") else work.get("id", ""),
            "data_quality": {
                "has_abstract": bool(abstract and abstract != "Abstract not available"),
                "has_authors": bool(authors),
                "has_venue": bool(venue and venue != "Unknown venue"),
                "has_year": bool(
                    publication_year and publication_year != "Year not available"
                ),
                "has_doi": bool(doi and doi != "No DOI"),
                "has_citation_count": bool(citation_count and citation_count > 0),
                "has_keywords": bool(keywords),
            },
        }

    def get_paper_by_doi(self, doi):
        """
        Retrieve a specific paper by its DOI.

        Parameters
            doi (str): DOI of the paper to retrieve.

        Returns
            dict: Paper information or None if not found.
        """
        try:
            # OpenAlex supports DOI lookup directly
            url = f"https://api.openalex.org/works/https://doi.org/{doi}"
            params = {"mailto": "support@openalex.org"}

            response = request_with_retry(
                _SESSION,
                "GET",
                url,
                params=_with_api_key(params),
                timeout=_TIMEOUT,
            )
            response.raise_for_status()
            work = response.json()

            return self._extract_paper_info(work)

        except requests.exceptions.RequestException as e:
            logger.warning(
                "Error retrieving paper by DOI %s: %s",
                doi,
                redact_url_secrets(str(e)),
            )
            return None

    def get_papers_by_author(self, author_name, max_results=10):
        """
        Retrieve papers by a specific author.

        Parameters
            author_name (str): Name of the author to search for.
            max_results (int): Maximum number of results to return.

        Returns
            list: List of papers by the author.
        """
        try:
            params = {
                "filter": f"author.display_name.search:{author_name}",
                "per-page": min(max_results, 200),
                "sort": "cited_by_count:desc",
                "mailto": "support@openalex.org",
            }

            response = request_with_retry(
                _SESSION,
                "GET",
                self.base_url,
                params=_with_api_key(params),
                timeout=_TIMEOUT,
            )
            response.raise_for_status()
            data = response.json()

            papers = []
            for work in data.get("results", []):
                paper_info = self._extract_paper_info(work)
                papers.append(paper_info)

            logger.info("Retrieved %d papers by author: '%s'", len(papers), author_name)
            return papers

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": redact_url_secrets(
                    f"Error retrieving papers by author {author_name}: {e}"
                ),
            }


@register_tool("OpenAlexRESTTool")
class OpenAlexRESTTool(BaseTool):
    """
    Generic JSON-config driven OpenAlex REST tool.

    Notes:
    - OpenAlex strongly encourages providing a contact email via the `mailto` query param.
    - This tool returns a consistent wrapper: {status, data, url} (plus error fields on failure).
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://api.openalex.org"
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self.timeout = 30

    @staticmethod
    def _normalize_openalex_id(value: Any) -> Any:
        if isinstance(value, str) and "openalex.org/" in value:
            return value.rstrip("/").split("/")[-1]
        return value

    @staticmethod
    def _normalize_doi(value: Any) -> Any:
        if not isinstance(value, str):
            return value
        v = value.strip()
        if "doi.org/" in v:
            return v.split("doi.org/")[-1]
        if v.lower().startswith("doi:"):
            return v[4:]
        return v

    def _build_url_and_params(
        self, arguments: Dict[str, Any]
    ) -> tuple[str, Dict[str, Any]]:
        # Backwards/UX compatibility: accept common aliases.
        arguments = dict(arguments or {})
        if "search" not in arguments and isinstance(arguments.get("query"), str):
            arguments["search"] = arguments.get("query")
        if isinstance(arguments.get("limit"), int):
            arguments["per_page"] = arguments.get("limit")
        # Prevent alias keys from being forwarded to OpenAlex as raw query params
        # (OpenAlex rejects unknown params like `query`/`limit` with HTTP 400).
        arguments.pop("query", None)
        arguments.pop("limit", None)

        # Reject empty-string search to avoid querying the entire OpenAlex corpus.
        if "search" in arguments and not str(arguments["search"]).strip():
            # If no filter is provided either, an empty search would return
            # arbitrary results from the entire corpus -- return an error instead.
            has_filter = bool(
                arguments.get("filter")
                or arguments.get("require_has_fulltext")
                or arguments.get("fulltext_terms")
            )
            if not has_filter:
                raise ValueError(
                    "`search` (or `query`) parameter is required and must be non-empty "
                    "unless a `filter` is also provided."
                )
            arguments.pop("search", None)

        fields = self.tool_config.get("fields", {}) or {}
        path_tmpl = fields.get("path", "")
        if not path_tmpl:
            raise ValueError("OpenAlexRESTTool requires fields.path in tool config")

        # Replace placeholders in the path.
        path = path_tmpl
        for k, v in (arguments or {}).items():
            if v is None:
                continue
            if k == "doi":
                v = self._normalize_doi(v)
            elif k.endswith("_id") or k in {
                "openalex_id",
                "author_id",
                "institution_id",
                "concept_id",
                "work_id",
            }:
                v = self._normalize_openalex_id(v)
            path = path.replace(f"{{{k}}}", quote_value(v))

        url = f"{self.base_url}{path}"

        # Build query params (optional).
        params: Dict[str, Any] = {}
        default_params = fields.get("default_params")
        if isinstance(default_params, dict):
            params.update(default_params)

        param_map = (
            fields.get("param_map") if isinstance(fields.get("param_map"), dict) else {}
        )
        path_params = set(fields.get("path_params") or [])
        custom_keys = {"require_has_fulltext", "fulltext_terms"}

        for k, v in (arguments or {}).items():
            if v is None or k in path_params or k in custom_keys:
                continue
            api_key = param_map.get(k, k)
            params[api_key] = v

        require_has_fulltext = bool(arguments.get("require_has_fulltext", False))
        fulltext_terms = arguments.get("fulltext_terms")
        valid_ft_terms: list[str] = []
        if isinstance(fulltext_terms, list):
            valid_ft_terms = [
                t.strip().replace(",", " ")
                for t in fulltext_terms
                if isinstance(t, str) and t.strip()
            ]
        filter_additions: list[str] = []
        if valid_ft_terms:
            require_has_fulltext = True
            filter_additions.extend([f"fulltext.search:{t}" for t in valid_ft_terms])
        if require_has_fulltext:
            filter_additions.append("has_fulltext:true")
        if filter_additions:
            existing = params.get("filter")
            if isinstance(existing, str) and existing.strip():
                params["filter"] = ",".join(
                    [existing.strip().strip(","), *filter_additions]
                )
            else:
                params["filter"] = ",".join(filter_additions)

        # Provide a default mailto unless user overrides.
        if "mailto" not in params:
            params["mailto"] = "support@openalex.org"

        return url, params

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        url: Optional[str] = None
        try:
            arguments = dict(arguments or {})
            fields = self.tool_config.get("fields", {}) or {}
            pagination = fields.get("pagination") == "openalex_cursor_or_page"
            if pagination:
                props = self.tool_config.get("parameter", {}).get("properties", {})
                per_page = arguments.get(
                    "limit",
                    arguments.get(
                        "per_page", props.get("per_page", {}).get("default", 10)
                    ),
                )
                if (
                    isinstance(per_page, bool)
                    or not isinstance(per_page, int)
                    or not 1 <= per_page <= 200
                ):
                    return {
                        "status": "error",
                        "error": "per_page/limit must be an integer between 1 and 200",
                        "parameter": "limit" if "limit" in arguments else "per_page",
                    }
                arguments["per_page"] = per_page
                cursor = arguments.get("cursor")
                if cursor is not None:
                    if not isinstance(cursor, str) or not cursor.strip():
                        return {
                            "status": "error",
                            "error": "cursor must be '*' or a non-empty cursor returned by OpenAlex",
                            "parameter": "cursor",
                        }
                    arguments["cursor"] = cursor.strip()
                    arguments.pop("page", None)
                else:
                    page = arguments.get(
                        "page", props.get("page", {}).get("default", 1)
                    )
                    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
                        return {
                            "status": "error",
                            "error": "page must be a positive integer (1-based)",
                            "parameter": "page",
                        }
                    if page * per_page > 10_000:
                        return {
                            "status": "error",
                            "error": (
                                "OpenAlex basic page pagination cannot access results beyond "
                                "10,000; start cursor pagination with cursor='*' instead"
                            ),
                            "parameter": "page",
                        }
                    arguments["page"] = page

            url, params = self._build_url_and_params(arguments)
            resp = request_with_retry(
                self.session,
                "GET",
                url,
                params=_with_api_key(params),
                timeout=self.timeout,
                max_attempts=3,
            )
            final_url = redact_url_secrets(getattr(resp, "url", None) or url)

            if resp.status_code != 200:
                return _upstream_error(resp, final_url)

            data = resp.json()
            result = {"status": "success", "data": data, "url": final_url}
            if pagination and isinstance(data, dict):
                records = data.get("results", [])
                if not isinstance(records, list):
                    records = []
                meta = data.get("meta", {})
                if not isinstance(meta, dict):
                    meta = {}
                total = meta.get("count")
                total_is_exact = isinstance(total, int) and not isinstance(total, bool)
                next_cursor = meta.get("next_cursor")
                cursor = arguments.get("cursor")
                returned = len(records)
                if cursor is not None:
                    has_more = bool(returned and next_cursor)
                    result["metadata"] = {
                        "mode": "cursor",
                        "returned": returned,
                        "total_results": total if total_is_exact else None,
                        "total_results_is_exact": total_is_exact,
                        "cursor": cursor,
                        "has_more": has_more,
                        "next_cursor": next_cursor if has_more else None,
                        "truncated": cursor != "*" or has_more,
                        "result_set_complete": bool(
                            total_is_exact and cursor == "*" and returned == total
                        ),
                        "pagination_scope": "openalex_official_cursor",
                    }
                else:
                    page = arguments["page"]
                    per_page = arguments["per_page"]
                    accessible = min(total, 10_000) if total_is_exact else 10_000
                    consumed = (page - 1) * per_page + returned
                    has_more = bool(returned and consumed < accessible)
                    upstream_truncated = bool(total_is_exact and total > 10_000)
                    result["metadata"] = {
                        "mode": "basic_page",
                        "returned": returned,
                        "total_results": total if total_is_exact else None,
                        "total_results_is_exact": total_is_exact,
                        "accessible_results": accessible,
                        "page": page,
                        "per_page": per_page,
                        "has_more": has_more,
                        "next_page": page + 1 if has_more else None,
                        "upstream_truncated": upstream_truncated,
                        "truncated": page > 1 or has_more or upstream_truncated,
                        "result_set_complete": bool(
                            total_is_exact and page == 1 and returned == total
                        ),
                        "pagination_scope": "openalex_basic_page_10000_window",
                        "warning": (
                            "OpenAlex basic page pagination exposes only the first 10,000 "
                            "matches. Start cursor pagination with cursor='*' and continue "
                            "with metadata.next_cursor to retrieve beyond that window."
                            if upstream_truncated
                            else None
                        ),
                    }
            return result
        except Exception as e:
            return {
                "status": "error",
                "error": redact_url_secrets(f"OpenAlex API error: {str(e)}"),
                "url": url,
            }
