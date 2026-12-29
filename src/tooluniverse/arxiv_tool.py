import os
import re
import requests
import tempfile
import time
import xml.etree.ElementTree as ET
from datetime import date
from .base_tool import BaseTool
from .extras import install_hint
from .lazy_markitdown import MARKITDOWN_AVAILABLE, MarkItDown
from .public_url import PrivateAddressError, failure_text, public_only
from .tool_registry import register_tool
from .http_utils import request_with_retry

# An arXiv field prefix where arXiv would read one: at the start of the query,
# or after whitespace or an opening bracket.
_PREFIX_AT_TOKEN_START = re.compile(
    r"(?:^|[\s(])(au|ti|abs|cat|co|jr|rn|id|all):", re.I
)


@register_tool("ArXivTool")
class ArXivTool(BaseTool):
    """
    Search arXiv for papers by keyword using the public arXiv API.
    """

    def __init__(
        self,
        tool_config,
        base_url="https://export.arxiv.org/api/query",
    ):
        super().__init__(tool_config)
        self.base_url = base_url
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "ToolUniverse/1.0 (arxiv client; contact: support@tooluniverse.ai)"
            }
        )
        self._last_request_time = 0.0

    def run(self, arguments):
        query = arguments.get("query")
        limit = arguments.get("limit", 10)
        # sort_by: relevance | lastUpdatedDate | submittedDate
        sort_by = arguments.get("sort_by", "relevance")
        # sort_order: ascending | descending
        sort_order = arguments.get("sort_order", "descending")
        date_from = arguments.get("date_from")
        date_to = arguments.get("date_to")
        start = arguments.get("start", 0)

        if not query:
            return {"status": "error", "error": "`query` parameter is required."}

        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 200
        ):
            return {
                "status": "error",
                "error": "limit must be an integer from 1 to 200",
            }
        if isinstance(start, bool) or not isinstance(start, int) or start < 0:
            return {"status": "error", "error": "start must be a non-negative integer"}
        if sort_order not in {"ascending", "descending"}:
            return {
                "status": "error",
                "error": "sort_order must be 'ascending' or 'descending'",
            }
        parsed_dates = {}
        for key, value in (("date_from", date_from), ("date_to", date_to)):
            if value is None:
                continue
            try:
                parsed_dates[key] = date.fromisoformat(value)
            except (TypeError, ValueError):
                return {"status": "error", "error": f"{key} must use YYYY-MM-DD"}
        if (
            parsed_dates.get("date_from")
            and parsed_dates.get("date_to")
            and parsed_dates["date_from"] > parsed_dates["date_to"]
        ):
            return {"status": "error", "error": "date_from must not exceed date_to"}

        return self._search(
            query, limit, sort_by, sort_order, date_from, date_to, start=start
        )

    _VALID_SORT_BY = {"relevance", "lastUpdatedDate", "submittedDate"}

    def _build_search_query(self, query):
        """Build arXiv search_query, joining multi-word queries with AND.

        If the query already contains arXiv field prefixes (au:, ti:, cat:, abs:, etc.)
        or boolean operators (AND, OR, ANDNOT), pass it through as-is.
        Otherwise, split into tokens respecting quoted phrases and join with AND.

        Special handling: single-prefix queries with multi-word unquoted values
        (e.g. 'au:Shanghua Gao') get auto-quoted ('au:"Shanghua Gao"') so the
        arXiv API treats the full name as the author field value.
        """
        arxiv_prefixes = (
            "au:",
            "ti:",
            "abs:",
            "cat:",
            "co:",
            "jr:",
            "rn:",
            "id:",
            "all:",
        )
        # A prefix only counts where arXiv would read one: at the start of the
        # query or after a space or an opening bracket. Matching the substring
        # anywhere made any word ending in id, co, ti, au, jr, rn, abs or all
        # and followed by a colon look like a field prefix, and the query was
        # then handed to arXiv untouched. Measured live on export.arxiv.org:
        # "COVID: vaccine efficacy" passed through matched 32,631 records
        # against 109 for the all:-joined form this tool builds for every other
        # query, and "amyloid: a review of aggregation" matched 1,182,346 --
        # arXiv does not reject an unknown prefix, it answers something else.
        prefixes_found = _PREFIX_AT_TOKEN_START.findall(query)
        has_prefix = bool(prefixes_found)
        has_boolean = any(f" {op} " in query for op in ("AND", "OR", "ANDNOT"))
        if has_prefix or has_boolean:
            # Auto-quote multi-word values for single-prefix queries without
            # boolean operators (e.g. 'au:Shanghua Gao' → 'au:"Shanghua Gao"')
            if not has_boolean:
                # Count how many prefixes appear in the query; only auto-quote
                # when there is exactly one prefix (e.g., 'au:Shanghua Gao').
                if len(prefixes_found) == 1:
                    for prefix in arxiv_prefixes:
                        if query.lower().startswith(prefix):
                            value = query[len(prefix) :]
                            if " " in value and not value.startswith('"'):
                                return f'{prefix}"{value}"'
                            break
            return query

        # Split into tokens while keeping quoted phrases intact.
        # e.g. '"protein folding" prediction' → ['"protein folding"', 'prediction']
        tokens = re.findall(r'"[^"]*"|\S+', query)
        if len(tokens) <= 1:
            return f"all:{query}"
        return " AND ".join(f"all:{t}" for t in tokens)

    def _search(
        self,
        query,
        limit,
        sort_by,
        sort_order,
        date_from=None,
        date_to=None,
        start=0,
    ):
        if sort_by not in self._VALID_SORT_BY:
            return {
                "status": "error",
                "error": f"Invalid sort_by: '{sort_by}'. Valid options: {', '.join(sorted(self._VALID_SORT_BY))}",
            }

        search_query = self._build_search_query(query)

        # Append date range filter if provided
        if date_from or date_to:
            # Use sensible defaults when only one bound is specified:
            # missing date_from defaults to 19910101 (arXiv launch),
            # missing date_to defaults to 29991231 (far future).
            # arXiv submittedDate expects YYYYMMDDHHMMSS (14-char) timestamps
            date_start = (date_from or "1991-01-01").replace("-", "") + "000000"
            date_end = (date_to or "2999-12-31").replace("-", "") + "235959"
            date_clause = f"submittedDate:[{date_start} TO {date_end}]"
            search_query = f"{search_query} AND {date_clause}"

        params = {
            "search_query": search_query,
            "start": start,
            "max_results": max(1, min(limit, 200)),
            "sortBy": sort_by,
            "sortOrder": sort_order,
        }

        try:
            self._respect_rate_limit()
            response = request_with_retry(
                self.session,
                "GET",
                self.base_url,
                params=params,
                timeout=20,
                max_attempts=5,
                backoff_seconds=1.0,
            )
        except requests.RequestException as e:
            return {
                "status": "error",
                "error": "Network error calling arXiv API",
                "reason": str(e),
            }

        if response.status_code != 200:
            return {
                "status": "error",
                "error": f"arXiv API error {response.status_code}",
                "reason": response.reason,
            }

        # Parse Atom XML
        try:
            root = ET.fromstring(response.text)
        except ET.ParseError as e:
            return {
                "status": "error",
                "error": "Failed to parse arXiv response",
                "reason": str(e),
            }

        ns = {
            "atom": "http://www.w3.org/2005/Atom",
            "opensearch": "http://a9.com/-/spec/opensearch/1.1/",
            "arxiv": "http://arxiv.org/schemas/atom",
        }
        entries = []
        for entry in root.findall("atom:entry", ns):
            title_text = entry.findtext(
                "atom:title",
                default="",
                namespaces=ns,
            )
            title = (title_text or "").strip()
            summary_text = entry.findtext(
                "atom:summary",
                default="",
                namespaces=ns,
            )
            summary = (summary_text or "").strip()
            link_el = entry.find("atom:link[@type='text/html']", ns)
            if link_el is not None:
                link = link_el.get("href")
            else:
                link = entry.findtext("atom:id", default="", namespaces=ns)
            published = entry.findtext("atom:published", default="", namespaces=ns)
            updated = entry.findtext("atom:updated", default="", namespaces=ns)
            authors = [
                a.findtext("atom:name", default="", namespaces=ns)
                for a in entry.findall("atom:author", ns)
            ]
            primary_category = ""
            cat_el = entry.find("{http://arxiv.org/schemas/atom}primary_category")
            if cat_el is not None:
                primary_category = cat_el.get("term", "")

            # Every subject category, not only the primary one. A paper
            # cross-listed under q-bio and cs.LG was reported as one subject.
            categories = [
                c.get("term")
                for c in entry.findall("atom:category", ns)
                if c.get("term")
            ]

            # The arXiv identifier (with version) is the record's own key; the
            # Atom <id> carries it only as a URL, so `url` was the sole handle
            # on a paper and a caller had to string-parse it.
            raw_id = (
                entry.findtext("atom:id", default="", namespaces=ns) or ""
            ).strip()
            arxiv_id = (
                raw_id.rsplit("/abs/", 1)[-1] if "/abs/" in raw_id else (raw_id or None)
            )

            # The published-version metadata arXiv keeps in its own schema
            # namespace and the Atom core elements do not: the DOI the preprint
            # was later assigned (the cross-database join key), the journal
            # reference (whether and where it was published), and the author
            # comment (page/figure counts, "in press", conference acceptance).
            # All three were dropped, so a published paper was indistinguishable
            # from an unpublished preprint in the result.
            doi = (
                entry.findtext("arxiv:doi", default="", namespaces=ns) or ""
            ).strip() or None
            journal_ref = (
                entry.findtext("arxiv:journal_ref", default="", namespaces=ns) or ""
            ).strip() or None
            comment = (
                entry.findtext("arxiv:comment", default="", namespaces=ns) or ""
            ).strip() or None

            # The direct PDF link, which the companion ArXiv_get_pdf_snippets
            # tool needs; only the text/html abstract page was kept in `url`.
            pdf_el = entry.find("atom:link[@type='application/pdf']", ns)
            pdf_url = pdf_el.get("href") if pdf_el is not None else None

            entries.append(
                {
                    "title": title,
                    "abstract": summary,
                    "authors": authors,
                    "published": published,
                    "updated": updated,
                    "category": primary_category,
                    "categories": categories,
                    "arxiv_id": arxiv_id,
                    "doi": doi,
                    "journal_ref": journal_ref,
                    "comment": comment,
                    "url": link,
                    "pdf_url": pdf_url,
                }
            )

        def integer_value(path, default=None):
            try:
                return int(root.findtext(path, namespaces=ns))
            except (TypeError, ValueError):
                return default

        total = integer_value("opensearch:totalResults")
        response_start = integer_value("opensearch:startIndex", start)
        items_per_page = integer_value("opensearch:itemsPerPage", limit)
        returned = len(entries)
        total_is_exact = isinstance(total, int)
        next_start = response_start + returned
        stalled = bool(total_is_exact and not entries and response_start < total)
        has_more = bool(total_is_exact and entries and next_start < total)
        return {
            "status": "success",
            "data": entries,
            # Compatibility for older direct callers that consumed
            # ``result`` while ToolUniverse's schema layer unwraps ``data``.
            "result": entries,
            "metadata": {
                "returned": returned,
                "total_results": total if total_is_exact else None,
                "total_results_is_exact": total_is_exact,
                "start": response_start,
                "requested_limit": limit,
                "upstream_items_per_page": items_per_page,
                "has_more": has_more,
                "next_start": next_start if has_more else None,
                "truncated": response_start > 0 or has_more,
                "result_set_complete": bool(
                    total_is_exact and response_start == 0 and returned == total
                ),
                "pagination_stalled": stalled,
                "warning": (
                    "arXiv reported additional results but returned an empty page at this start offset."
                    if stalled
                    else None
                ),
            },
        }

    def _respect_rate_limit(self):
        """arXiv asks clients to avoid rapid-fire requests; keep a 3s gap."""
        now = time.time()
        elapsed = now - self._last_request_time
        if elapsed < 3.0:
            time.sleep(3.0 - elapsed)
        self._last_request_time = time.time()


@register_tool("ArXivPDFSnippetsTool")
class ArXivPDFSnippetsTool(BaseTool):
    """
    Fetch an arXiv paper's PDF and return bounded text snippets around user-provided terms.
    Uses markitdown to convert PDF to markdown text.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.session = public_only(requests.Session())
        self.session.headers.update(
            {
                "User-Agent": "ToolUniverse/1.0 (arxiv pdf client; contact: support@tooluniverse.ai)"
            }
        )
        if MARKITDOWN_AVAILABLE:
            self.md_converter = MarkItDown()
        else:
            self.md_converter = None

    def run(self, arguments):
        arxiv_id = arguments.get("arxiv_id")
        pdf_url = arguments.get("pdf_url")
        terms = arguments.get("terms")

        # Validate terms
        if not isinstance(terms, list) or not [
            t for t in terms if isinstance(t, str) and t.strip()
        ]:
            return {
                "status": "error",
                "error": "`terms` must be a non-empty list of strings.",
                "retryable": False,
            }

        # Determine PDF URL
        if isinstance(pdf_url, str) and pdf_url.strip():
            final_pdf_url = pdf_url.strip()
        elif isinstance(arxiv_id, str) and arxiv_id.strip():
            # Build PDF URL from arXiv ID
            arxiv_id = arxiv_id.strip()
            # Remove any version suffix (e.g., v1, v2) and arXiv: prefix
            clean_id = arxiv_id.replace("arXiv:", "").split("v")[0]
            final_pdf_url = f"https://arxiv.org/pdf/{clean_id}.pdf"
        else:
            return {
                "status": "error",
                "error": "Provide either `arxiv_id` (e.g., '2301.12345') or `pdf_url`.",
                "retryable": False,
            }

        # Check if markitdown is available
        if not MARKITDOWN_AVAILABLE:
            return {
                "status": "error",
                "error": (
                    f"markitdown is required to extract text from this PDF. "
                    f"{install_hint('documents')}"
                ),
                "retryable": False,
            }

        # Parse optional parameters
        try:
            window_chars = int(arguments.get("window_chars", 220))
        except (TypeError, ValueError):
            window_chars = 220
        window_chars = max(20, min(window_chars, 2000))

        try:
            max_snippets_per_term = int(arguments.get("max_snippets_per_term", 3))
        except (TypeError, ValueError):
            max_snippets_per_term = 3
        max_snippets_per_term = max(1, min(max_snippets_per_term, 10))

        try:
            max_total_chars = int(arguments.get("max_total_chars", 8000))
        except (TypeError, ValueError):
            max_total_chars = 8000
        max_total_chars = max(1000, min(max_total_chars, 50000))

        # Download PDF to temp file
        try:
            resp = request_with_retry(
                self.session, "GET", final_pdf_url, timeout=60, max_attempts=3
            )
            if resp.status_code != 200:
                return {
                    "status": "error",
                    "error": f"PDF download failed (HTTP {resp.status_code})",
                    "url": final_pdf_url,
                    "status_code": resp.status_code,
                    "retryable": resp.status_code in (408, 429, 500, 502, 503, 504),
                }

            # Save to temp file
            with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
                tmp.write(resp.content)
                tmp_path = tmp.name

            # Convert PDF to markdown using markitdown
            try:
                result = self.md_converter.convert(tmp_path)
                text = (
                    result.text_content
                    if hasattr(result, "text_content")
                    else str(result)
                )
            except Exception as e:
                # Clean up temp file
                try:
                    os.unlink(tmp_path)
                except Exception:
                    pass
                return {
                    "status": "error",
                    "error": f"PDF to markdown conversion failed: {str(e)}",
                    "url": final_pdf_url,
                    "retryable": False,
                }

            # Clean up temp file
            try:
                os.unlink(tmp_path)
            except Exception:
                pass

        except Exception as e:
            return {
                "status": "error",
                "error": failure_text("PDF download/processing failed", e),
                "url": final_pdf_url,
                "retryable": not isinstance(e, PrivateAddressError),
            }

        # Extract snippets around terms
        snippets = []
        total_chars = 0
        low = text.lower()

        for raw_term in terms:
            if not isinstance(raw_term, str):
                continue
            term = raw_term.strip()
            if not term:
                continue

            needle = term.lower()
            found = 0
            for m in re.finditer(re.escape(needle), low):
                if found >= max_snippets_per_term:
                    break
                start = max(0, m.start() - window_chars)
                end = min(len(text), m.end() + window_chars)
                snippet = text[start:end].strip()
                # Bound total output size
                if total_chars + len(snippet) > max_total_chars:
                    break
                snippets.append({"term": term, "snippet": snippet})
                total_chars += len(snippet)
                found += 1

        payload = {
            "pdf_url": final_pdf_url,
            "snippets": snippets,
            "snippets_count": len(snippets),
            "truncated": total_chars >= max_total_chars,
        }
        return {"status": "success", **payload, "data": payload}
