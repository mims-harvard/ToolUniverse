#!/usr/bin/env python3
"""
Unified Guideline Tools
Consolidated clinical guidelines search tools from multiple sources.
"""

from urllib.parse import urlsplit

import requests
import time
import re
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup

from .base_tool import BaseTool
from .europe_pmc_tool import _extract_text_from_html
from .extras import install_hint
from .http_utils import redact_url_secrets
from .lazy_markitdown import MARKITDOWN_AVAILABLE, MarkItDown
from .ncbi_eutils_tool import wait_for_ncbi
from .public_url import public_only
from .tool_registry import register_tool


# Words of a WHO search that do not narrow it beyond its health topic.
_WHO_QUERY_FILLER = {
    *("who", "guideline", "guidelines", "recommendation", "recommendations"),
    *("the", "for", "of", "in", "on", "and", "a", "with"),
}


def _who_query_words(query):
    """The words of a WHO search that say what it is about."""
    words = re.findall(r"[^\W_]+", query.lower())
    return [word for word in words if word not in _WHO_QUERY_FILLER]


def _guideline_envelope(results, *, total, retrieved=None, source=None):
    """Wrap one guideline search's rows with what the caller needs to read them.

    Every search tool here returned a bare list, so `limit` rows were
    indistinguishable from the whole corpus -- and each of these backends
    reports the real figure in a payload the tool already parsed and then
    dropped on the floor with a bare expression statement (Europe PMC
    `hitCount`, TRIP `<total>`, OpenAlex `meta.count`, WHO IRIS
    `page.totalElements`, NICE `resultCount`). Confirmed live: NICE
    "infection" is 1057 documents, of which the tool returned 15.

    `retrieved` is separate from `returned` because several of these filter
    rows client-side after fetching them: a smaller `returned` means this
    tool dropped rows, so only `total > retrieved` is upstream truncation.
    `total` is None where the backend genuinely publishes no total (a
    scraped topic page), which is honest -- unlike reporting the page size,
    which is the failure this envelope exists to end.
    """
    retrieved = len(results) if retrieved is None else retrieved
    truncated = total > retrieved if isinstance(total, int) else False
    metadata = {
        "total": total,
        "retrieved": retrieved,
        "truncated": truncated,
        "returned": len(results),
    }
    if source:
        metadata["source"] = source
    if truncated:
        # Every other truncation discloser in the repo pairs the flag with a
        # sentence saying what to do about it; a bare `truncated: true` states
        # the fact and withholds the remedy.
        metadata["truncation_note"] = (
            f"Returned the top {len(results)} of {total} documents matching this "
            f"query. This is a ranked slice, not the full result set -- a "
            f"guideline absent here may still match. Raise `limit` or narrow the "
            f"query to see more."
        )
    return {"status": "success", "data": results, "metadata": metadata}


def _is_specific_token(token):
    """Reject short plain-English words that match almost any abstract.

    Relevance filtering is a substring ``any()`` test, so a two-letter English
    word such as "of" or "in" matches essentially every record and silently
    disables the filter. Such words are only discarded when they are plain
    ASCII letters: short non-Latin terms (医疗) and connected biomedical
    identifiers (IL-6, COVID-19, H1N1) stay, since those are specific.
    """
    if len(token) >= 3:
        return True
    return not token.isascii() or not token.isalpha()


def _extract_meaningful_terms(query):
    """Return significant query terms for relevance filtering."""
    if not isinstance(query, str):
        return []

    # Keep connected biomedical identifiers as one token (COVID-19,
    # HLA-B*57:01, IL-6) as well as Unicode terms.  Splitting at punctuation
    # turns the numeric suffix into a broad substring filter (e.g. "2019"),
    # which admits unrelated literature.  Numeric-only fragments are never
    # useful evidence concepts, so discard them.
    tokens = re.findall(r"[^\W_]+(?:[-*:/][^\W_]+)*", query.lower())
    tokens = [
        token
        for token in tokens
        if any(character.isalpha() for character in token) and _is_specific_token(token)
    ]
    stop_terms = {
        "management",
        "care",
        "guideline",
        "guidelines",
        "clinical",
        "practice",
        "and",
        "with",
        "for",
        "the",
        "that",
        "from",
        "into",
        "using",
        "update",
        "introduction",
        "review",
        "overview",
        "recommendation",
        "recommendations",
    }
    meaningful = [token for token in tokens if token not in stop_terms]
    return meaningful if meaningful else tokens


def _rank_by_terms(rows, query, fields):
    """Rows of a small catalogue matching any significant query term, best first.

    Matching the whole query as one substring found nothing for any query
    that was not a title verbatim ("asthma management in children").
    """
    terms = _extract_meaningful_terms(query)
    # Whole query words, numbers included, break ties: the term list drops a
    # bare "2", which is what separates "type 2 diabetes" from type 1.
    words = set(re.findall(r"[^\W_]+", query.lower()))
    scored = []
    for row in rows:
        text = " ".join(str(row.get(field, "")) for field in fields).lower()
        hits = sum(term in text for term in terms)
        if hits:
            exact = len(words & set(re.findall(r"[^\W_]+", text)))
            scored.append((-hits, -exact, row))
    # sorted() is stable, so ties keep the catalogue's order
    return [row for *_, row in sorted(scored, key=lambda item: item[:2])]


def _markitdown():
    """Build a converter, or raise saying which extra supplies it."""
    if not MARKITDOWN_AVAILABLE:
        raise RuntimeError(
            f"markitdown is required to extract this guideline. "
            f"{install_hint('documents', 'markitdown')}"
        )
    return MarkItDown()


# A guideline in Europe PMC: typed as one (PUB_TYPE), or titled as a guideline,
# consensus, position statement or recommendations (TITLE). PUB_TYPE, TITLE and
# TITLE_ABS are search fields Europe PMC lists at /fields.
_EUROPEPMC_GUIDELINE_FILTER = (
    'PUB_TYPE:"guideline" OR PUB_TYPE:"practice guideline" OR TITLE:"guideline" '
    'OR TITLE:"guidelines" OR TITLE:"consensus" OR TITLE:"recommendations" '
    'OR TITLE:"position statement"'
)


class _ContentUnavailable(Exception):
    """A per-row content fetch failed; the row stays, without that text."""


def _abstract_text_from_sections(element: ET.Element) -> str:
    """Flatten every structured abstract section, preserving inline text."""
    sections = element.findall(".//AbstractText")
    return " ".join(
        "".join(section.itertext()).strip()
        for section in sections
        if "".join(section.itertext()).strip()
    )


def _is_on(url, domain):
    """True for a web address on *domain* or below it."""
    parts = urlsplit(str(url))
    host = (parts.hostname or "").lower()
    return parts.scheme in ("http", "https") and (
        host == domain or host.endswith("." + domain)
    )


@register_tool()
class NICEWebScrapingTool(BaseTool):
    """
    Real NICE guidelines search using web scraping.
    Makes actual HTTP requests to NICE website and parses HTML responses.
    """

    SUMMARY_BUDGET_S = 10

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://www.nice.org.uk"
        self.search_url = f"{self.base_url}/search"
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"
            }
        )

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_nice_guidelines_real(query, limit)

    def _fetch_guideline_summary(self, url, timeout=15):
        """Fetch summary from a guideline detail page."""
        try:
            time.sleep(0.5)  # Be respectful
            response = self.session.get(url, timeout=timeout)
            response.raise_for_status()
            soup = BeautifulSoup(response.content, "html.parser")

            # Try to find overview section
            overview = soup.find("div", {"class": "chapter-overview"})
            if overview:
                paragraphs = overview.find_all("p")
                if paragraphs:
                    return " ".join([p.get_text().strip() for p in paragraphs[:2]])

            # Try meta description
            meta_desc = soup.find("meta", {"name": "description"})
            if meta_desc and meta_desc.get("content"):
                return meta_desc.get("content")

            # Try first paragraph in main content
            main_content = soup.find("div", {"class": "content"}) or soup.find("main")
            if main_content:
                first_p = main_content.find("p")
                if first_p:
                    return first_p.get_text().strip()

            return ""
        except Exception:
            return ""

    def _search_nice_guidelines_real(self, query, limit):
        """Search NICE guidelines using real web scraping."""
        try:
            # Add delay to be respectful
            time.sleep(1)

            params = {"q": query, "type": "guidance"}

            response = self.session.get(self.search_url, params=params, timeout=30)
            response.raise_for_status()

            soup = BeautifulSoup(response.content, "html.parser")

            # Find the JSON data in the script tag
            script_tag = soup.find("script", {"id": "__NEXT_DATA__"})
            if not script_tag:
                return {
                    "status": "error",
                    "error": (
                        "Could not read the NICE search page: it carries no "
                        "__NEXT_DATA__ block, so its format may have changed"
                    ),
                    "source": "NICE",
                }

            # Parse the JSON data
            import json

            try:
                data = json.loads(script_tag.string)
                search_results = (
                    data.get("props", {}).get("pageProps", {}).get("results", {})
                )
                documents = search_results.get("documents", [])
                # NICE pages its search at 15 and reports the match count in
                # the same __NEXT_DATA__ blob this already parses, one key
                # along from `documents` (live: q=infection -> resultCount
                # 1057, pageSize 15). Without it `limit: 50` returning 15 rows
                # reads as "NICE has 15 documents on infection".
                total = search_results.get("resultCount")
            except (json.JSONDecodeError, KeyError) as e:
                return {
                    "status": "error",
                    "error": f"Failed to parse search results: {str(e)}",
                    "source": "NICE",
                }

            if not documents:
                # NICE has nothing on this query: an empty result, not a failure.
                return _guideline_envelope(
                    [], total=total or 0, retrieved=0, source="NICE"
                )

            # A row without a summary costs a detail-page request, within one
            # budget per call; past it, the row is kept without a summary.
            deadline = time.monotonic() + self.SUMMARY_BUDGET_S
            results = []
            for doc in documents[:limit]:
                try:
                    title = doc.get("title", "").replace("<b>", "").replace("</b>", "")
                    url = doc.get("url", "")

                    # Make URL absolute
                    if url.startswith("/"):
                        url = self.base_url + url

                    # Extract summary - try multiple fields
                    summary = (
                        doc.get("abstract", "")
                        or doc.get("staticAbstract", "")
                        or doc.get("metaDescription", "")
                        or doc.get("teaser", "")
                        or ""
                    )

                    # If still no summary, try to fetch from the detail page
                    content_unavailable = None
                    if not summary and url:
                        remaining = deadline - time.monotonic()
                        if remaining > 0:
                            summary = self._fetch_guideline_summary(
                                url, timeout=max(1.0, min(15, remaining))
                            )
                        else:
                            content_unavailable = (
                                f"summary not fetched: this call's "
                                f"{self.SUMMARY_BUDGET_S} s budget for detail pages was used"
                            )

                    # Extract date
                    publication_date = doc.get("publicationDate", "")
                    last_updated = doc.get("lastUpdated", "")
                    date = last_updated or publication_date

                    # Extract type/category
                    nice_result_type = doc.get("niceResultType", "")
                    nice_guidance_type = doc.get("niceGuidanceType", [])
                    guideline_type = nice_result_type or (
                        nice_guidance_type[0]
                        if nice_guidance_type
                        else "NICE Guideline"
                    )

                    # Determine if it's a guideline
                    is_guideline = any(
                        keyword in guideline_type.lower()
                        for keyword in [
                            "guideline",
                            "quality standard",
                            "technology appraisal",
                        ]
                    )

                    # Extract category
                    category = "Clinical Guidelines"
                    if "quality standard" in guideline_type.lower():
                        category = "Quality Standards"
                    elif "technology appraisal" in guideline_type.lower():
                        category = "Technology Appraisal"

                    result = {
                        "title": title,
                        "url": url,
                        "summary": summary,
                        # Always null: a search reads no guideline text. The
                        # summary is in `summary`; NICE_Guideline_Full_Text has
                        # the text. Kept as a key, null, like WHO_Guidelines_Search.
                        "content": None,
                        "date": date,
                        "type": guideline_type,
                        "source": "NICE",
                        "is_guideline": is_guideline,
                        "category": category,
                    }
                    if content_unavailable:
                        result["content_unavailable"] = content_unavailable

                    results.append(result)

                except Exception:
                    # Skip items that can't be parsed
                    continue

            if not results:
                return {
                    "status": "error",
                    "error": (
                        f"NICE returned {len(documents)} documents but none could "
                        f"be read; the search page format may have changed"
                    ),
                    "source": "NICE",
                }

            return _guideline_envelope(
                results, total=total, retrieved=len(documents), source="NICE"
            )

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to search NICE guidelines: {str(e)}",
                "source": "NICE",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error parsing NICE response: {str(e)}",
                "source": "NICE",
            }


@register_tool()
class PubMedGuidelinesTool(BaseTool):
    """
    Search PubMed for clinical practice guidelines.
    Uses NCBI E-utilities with guideline publication type filter.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
        self.session = requests.Session()

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)
        # From the environment, never a tool argument: agents filled the old
        # `api_key` parameter with "" on every call.
        api_key = self.credential("NCBI_API_KEY") or ""

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_pubmed_guidelines(query, limit, api_key)

    def _search_pubmed_guidelines(self, query, limit, api_key):
        """Search PubMed for guidelines, in the standard envelope.

        Fix-R9E-1: the success case used to be returned as a bare list, unlike
        every sibling tool (e.g. PubMed_search_articles) -- independently
        reported by personas across 4 separate rounds, since callers writing
        generic status-checking code broke specifically on this tool.
        """
        try:
            # Add guideline publication type filter
            guideline_query = f"{query} AND (guideline[Publication Type] OR practice guideline[Publication Type])"

            # Search for PMIDs
            search_params = {
                "db": "pubmed",
                "term": guideline_query,
                "retmode": "json",
                "retmax": limit,
            }
            if api_key:
                search_params["api_key"] = api_key

            wait_for_ncbi(api_key)
            search_response = self.session.get(
                f"{self.base_url}/esearch.fcgi", params=search_params, timeout=30
            )
            search_response.raise_for_status()
            search_data = search_response.json()

            esearch = search_data.get("esearchresult", {})
            pmids = esearch.get("idlist", [])
            try:
                total = int(esearch.get("count", 0))
            except (TypeError, ValueError):
                total = 0

            # esearch reports how many guidelines match; without it a caller
            # reads `limit` rows as the whole corpus ("therapeutic plasma
            # exchange" returns 3 of 94).
            if not pmids:
                return _guideline_envelope(
                    [], total=total, retrieved=0, source="PubMed"
                )

            # Get details for PMIDs
            detail_params = {"db": "pubmed", "id": ",".join(pmids), "retmode": "json"}
            if api_key:
                detail_params["api_key"] = api_key

            wait_for_ncbi(api_key)
            detail_response = self.session.get(
                f"{self.base_url}/esummary.fcgi", params=detail_params, timeout=30
            )
            detail_response.raise_for_status()
            detail_data = detail_response.json()

            # Fetch abstracts using efetch
            abstract_params = {
                "db": "pubmed",
                "id": ",".join(pmids),
                "retmode": "xml",
                "rettype": "abstract",
            }
            if api_key:
                abstract_params["api_key"] = api_key

            wait_for_ncbi(api_key)
            abstract_response = self.session.get(
                f"{self.base_url}/efetch.fcgi", params=abstract_params, timeout=30
            )
            abstract_response.raise_for_status()

            # Parse abstracts from XML.  PubMed commonly splits a structured
            # abstract into several AbstractText nodes (Background, Methods,
            # Results, Conclusions); treating the first match as the complete
            # abstract drops the evidence callers need to assess a guideline.
            abstracts = {}
            if abstract_response.text.strip():
                try:
                    abstract_root = ET.fromstring(abstract_response.text)
                    records = abstract_root.findall(".//PubmedArticle")
                    records.extend(abstract_root.findall(".//PubmedBookArticle"))
                    for record in records:
                        pmid = record.findtext(".//PMID")
                        if pmid:
                            abstracts[pmid] = _abstract_text_from_sections(record)
                except ET.ParseError as e:
                    return {
                        "status": "error",
                        "error": f"Failed to parse PubMed abstract XML: {e}",
                        "source": "PubMed",
                    }
            for pmid in pmids:
                abstracts.setdefault(pmid, "")

            # Process results
            results = []
            query_terms = _extract_meaningful_terms(query)

            for pmid in pmids:
                if pmid in detail_data.get("result", {}):
                    article = detail_data["result"][pmid]

                    # Extract author information
                    authors = []
                    for author in article.get("authors", [])[:3]:
                        authors.append(author.get("name", ""))
                    author_str = ", ".join(authors)
                    if len(article.get("authors", [])) > 3:
                        author_str += ", et al."
                    # Fix-R10E-3: NCBI Bookshelf-type records (e.g. WHO
                    # monographs/guidelines, doctype="book") store their
                    # title under `booktitle` instead of `title`, and have
                    # no individual `authors` list -- confirmed live via
                    # raw esummary for PMID 34787987 ("WHO guideline for
                    # clinical management of exposure to lead"), whose
                    # `title`/`authors` were both empty while `booktitle`
                    # and `publishername` had the real values. Fall back to
                    # those fields instead of silently returning blanks.
                    title = article.get("title") or article.get("booktitle") or ""
                    if not author_str:
                        author_str = article.get("publishername", "")

                    # Check publication types
                    pub_types = article.get("pubtype", [])
                    is_guideline = any("guideline" in pt.lower() for pt in pub_types)

                    abstract_text = abstracts.get(pmid, "")
                    searchable_text = " ".join(
                        [title, abstract_text or "", " ".join(pub_types)]
                    ).lower()

                    if query_terms and not any(
                        term in searchable_text for term in query_terms
                    ):
                        continue

                    result = {
                        "pmid": pmid,
                        "title": title,
                        "abstract": abstract_text,
                        # Always null: a search reads no guideline text. The
                        # abstract is in `abstract`. Kept as a key, null, like
                        # WHO_Guidelines_Search.
                        "content": None,
                        "authors": author_str,
                        "journal": article.get("source", ""),
                        "publication_date": article.get("pubdate", ""),
                        "publication_types": pub_types,
                        "is_guideline": is_guideline,
                        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                        "doi": (
                            article.get("elocationid", "").replace("doi: ", "")
                            if "doi:" in article.get("elocationid", "")
                            else ""
                        ),
                        "source": "PubMed",
                    }

                    results.append(result)

            return _guideline_envelope(
                results, total=total, retrieved=len(pmids), source="PubMed"
            )

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to search PubMed: {redact_url_secrets(str(e))}",
                "source": "PubMed",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error processing PubMed response: {redact_url_secrets(str(e))}",
                "source": "PubMed",
            }


@register_tool()
class EuropePMCGuidelinesTool(BaseTool):
    """
    Search Europe PMC for clinical guidelines.
    Europe PMC provides access to life science literature including guidelines.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
        self.session = requests.Session()

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_europepmc_guidelines(query, limit)

    def _search_europepmc_guidelines(self, query, limit):
        """Search Europe PMC for guideline publications, in one request.

        Guidelines are selected by Europe PMC's own publication-type and title
        fields, not by keywords matched anywhere in the full text, and
        `resultType=core` carries each abstract, so nothing is fetched per row.
        """
        try:
            params = {
                # About the topic (in its title or abstract), not mentioning it
                # somewhere in the full text: on 40 agent queries, full-text
                # matching returned 117 rows of which a third named the topic.
                "query": f"TITLE_ABS:({query}) AND ({_EUROPEPMC_GUIDELINE_FILTER})",
                "format": "json",
                "resultType": "core",
                "pageSize": max(1, min(int(limit), 100)),
            }
            response = self.session.get(self.base_url, params=params, timeout=30)
            response.raise_for_status()
            data = response.json()

            hit_count = data.get("hitCount", 0)
            results_list = data.get("resultList", {}).get("result", [])

            results = []
            for result in results_list:
                title = result.get("title", "")
                pub_types = (result.get("pubTypeList") or {}).get("pubType") or []
                abstract = _extract_text_from_html(result.get("abstractText", ""))

                pmid = result.get("pmid", "")
                pmcid = result.get("pmcid", "")
                doi = result.get("doi", "")
                url = ""
                if pmid:
                    url = f"https://europepmc.org/article/MED/{pmid}"
                elif pmcid:
                    url = f"https://europepmc.org/article/PMC/{pmcid}"
                elif doi:
                    url = f"https://doi.org/{doi}"

                journal = ((result.get("journalInfo") or {}).get("journal") or {}).get(
                    "title", ""
                )
                results.append(
                    {
                        "title": title,
                        "pmid": pmid,
                        "pmcid": pmcid,
                        "doi": doi,
                        "authors": result.get("authorString", ""),
                        "journal": journal,
                        "publication_date": result.get("firstPublicationDate", ""),
                        "publication_type": ", ".join(pub_types),
                        "abstract": abstract,
                        # Always null: a search reads no guideline text. The
                        # abstract is in `abstract`. Kept as a key, null, like
                        # WHO_Guidelines_Search.
                        "content": None,
                        "is_guideline": True,  # the query admits nothing else
                        "url": url,
                        "source": "Europe PMC",
                    }
                )

            return _guideline_envelope(
                results,
                total=hit_count,
                retrieved=len(results_list),
                source="Europe PMC",
            )

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to search Europe PMC: {str(e)}",
                "source": "Europe PMC",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error processing Europe PMC response: {str(e)}",
                "source": "Europe PMC",
            }


@register_tool()
class TRIPDatabaseTool(BaseTool):
    """
    Search TRIP Database (Turning Research into Practice).
    Specialized evidence-based medicine database with clinical guidelines filter.
    """

    FULL_TEXT_BUDGET_S = 15
    PAGE_TIMEOUT_S = 10
    PAGE_MAX_BYTES = 5_000_000

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://www.tripdatabase.com/api/search"
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
            }
        )

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)
        search_type = arguments.get("search_type", "guideline")

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_trip_database(query, limit, search_type)

    def _search_trip_database(self, query, limit, search_type):
        """Search TRIP Database for clinical guidelines."""
        try:
            params = {"criteria": query, "searchType": search_type, "limit": limit}

            response = self.session.get(self.base_url, params=params, timeout=30)
            response.raise_for_status()

            # Parse XML response
            root = ET.fromstring(response.content)

            total_elem = root.find("total")
            # TRIP's <count> is the size of the page it chose to send, not a
            # match count -- criteria=vancomycin&limit=3 answers <total>12638
            # <count>20. Only <total> belongs in the envelope; <count> is
            # covered by `retrieved`.
            total = int(total_elem.text) if total_elem is not None else None

            documents = root.findall("document")
            # Full text is fetched page by page within one budget per call;
            # past it, rows keep TRIP's own description.
            deadline = time.monotonic() + self.FULL_TEXT_BUDGET_S

            # Process results
            results = []
            for doc in documents[:limit]:
                title_elem = doc.find("title")
                link_elem = doc.find("link")
                publication_elem = doc.find("publication")
                category_elem = doc.find("category")

                # findtext gives None for an empty <description/>
                description_text = doc.findtext("description") or ""
                url = link_elem.text if link_elem is not None else ""

                key_recommendations = []
                evidence_strength = []

                fetched_content = None
                content_unavailable = None
                requires_detailed_fetch = url and any(
                    domain in url for domain in ["bmj.com/content/", "e-dmj.org"]
                )

                needs_fetch = (not description_text and url) or requires_detailed_fetch
                if needs_fetch and time.monotonic() >= deadline:
                    content_unavailable = (
                        f"full text not fetched: this call's "
                        f"{self.FULL_TEXT_BUDGET_S} s budget for full text was used"
                    )
                elif needs_fetch:
                    try:
                        fetched_content = self._fetch_guideline_content(url, deadline)
                    except _ContentUnavailable as e:
                        content_unavailable = str(e)

                if isinstance(fetched_content, dict):
                    description_text = (
                        fetched_content.get("content", "") or description_text
                    )
                    key_recommendations = fetched_content.get("key_recommendations", [])
                    evidence_strength = fetched_content.get("evidence_strength", [])
                elif isinstance(fetched_content, str) and fetched_content:
                    description_text = fetched_content

                category_text = (
                    category_elem.text.lower()
                    if category_elem is not None and category_elem.text
                    else ""
                )

                if category_text and "guideline" not in category_text:
                    # Skip clearly non-guideline categories such as news or trials
                    continue

                description_lower = description_text.lower()
                if any(
                    phrase in description_lower
                    for phrase in [
                        "login required",
                        "temporarily unavailable",
                        "subscription required",
                        "no results",
                    ]
                ):
                    continue

                guideline_result = {
                    "title": title_elem.text if title_elem is not None else "",
                    "url": url,
                    "description": description_text,
                    # Always null: whatever text this row has is in
                    # `description`. Kept as a key, null, like
                    # WHO_Guidelines_Search.
                    "content": None,
                    "publication": (
                        publication_elem.text if publication_elem is not None else ""
                    ),
                    "category": category_elem.text if category_elem is not None else "",
                    "is_guideline": True,  # TRIP returns filtered results
                    "source": "TRIP Database",
                }

                if key_recommendations:
                    guideline_result["key_recommendations"] = key_recommendations
                if evidence_strength:
                    guideline_result["evidence_strength"] = evidence_strength
                if content_unavailable:
                    guideline_result["content_unavailable"] = content_unavailable

                results.append(guideline_result)

            return _guideline_envelope(
                results,
                total=total,
                retrieved=len(documents),
                source="TRIP Database",
            )

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to search TRIP Database: {str(e)}",
                "source": "TRIP Database",
            }
        except ET.ParseError as e:
            return {
                "status": "error",
                "error": f"Failed to parse TRIP Database response: {str(e)}",
                "source": "TRIP Database",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error processing TRIP Database response: {str(e)}",
                "source": "TRIP Database",
            }

    def _page_text(self, url, deadline=None):
        """A guideline page as text; raises _ContentUnavailable on any failure.

        Downloaded here, not by MarkItDown, whose URL fetch sets no timeout. A
        requests timeout bounds each read, not the download, so the body is
        read against a wall clock -- the page limit or what is left of the
        call's budget, whichever is sooner -- and a size cap.
        """
        limit = self.PAGE_TIMEOUT_S
        if deadline is not None:
            limit = max(1.0, min(limit, deadline - time.monotonic()))
        try:
            with self.session.get(url, timeout=limit, stream=True) as response:
                response.raise_for_status()
                if "pdf" in str(response.headers.get("Content-Type")).lower():
                    # A 70-page guideline took 20 to 50 s to convert, for eight
                    # lines that were its table of contents.
                    raise _ContentUnavailable(
                        "this guideline is a PDF, which a search does not read; "
                        "open the url for its text"
                    )
                if (
                    int(response.headers.get("Content-Length") or 0)
                    > self.PAGE_MAX_BYTES
                ):
                    raise ValueError(f"page larger than {self.PAGE_MAX_BYTES} bytes")
                started, body = time.monotonic(), bytearray()
                for chunk in response.iter_content(65536):
                    body.extend(chunk)
                    if time.monotonic() - started > limit:
                        raise TimeoutError(f"download exceeded {limit:.0f} s")
                    if len(body) > self.PAGE_MAX_BYTES:
                        raise ValueError(
                            f"page larger than {self.PAGE_MAX_BYTES} bytes"
                        )
            # Hand MarkItDown the body already read, as requests would have.
            response._content, response._content_consumed = bytes(body), True
            result = _markitdown().convert_response(response, url=url)
        except _ContentUnavailable:
            raise
        except Exception as e:
            raise _ContentUnavailable(
                f"full text of {url}: {type(e).__name__}: {e}"
            ) from e
        text = getattr(result, "text_content", None)
        if not text:
            raise _ContentUnavailable(f"full text of {url}: no text could be extracted")
        return text

    def _fetch_guideline_content(self, url, deadline=None):
        """Extract content from a guideline URL using targeted parsers when available.

        Raises _ContentUnavailable when the page cannot be read or parsed, so a
        failure never becomes the row's description.
        """
        time.sleep(0.5)  # Be respectful
        text = self._page_text(url, deadline)
        try:
            if "bmj.com/content/" in url:
                return self._extract_bmj_guideline_content(text)
            if "e-dmj.org" in url:
                return self._extract_dmj_guideline_content(text)
            return self._clean_generic_content(text)
        except Exception as e:
            raise _ContentUnavailable(
                f"guideline content of {url}: {type(e).__name__}: {e}"
            ) from e

    def _clean_generic_content(self, raw_text):
        """Clean generic text content to emphasise clinical lines."""
        content = raw_text.strip()
        content = re.sub(r"\n\s*\n", "\n\n", content)
        content = re.sub(r" +", " ", content)

        meaningful_lines = []
        for line in content.split("\n"):
            line = line.strip()
            if len(line) < 20:
                continue
            if line.count("[") > 0 or line.count("]") > 0:
                continue
            if "http" in line or "//" in line:
                continue

            skip_keywords = [
                "copyright",
                "rights reserved",
                "notice of rights",
                "terms and conditions",
                "your responsibility",
                "local commissioners",
                "environmental impact",
                "medicines and healthcare",
                "yellow card scheme",
                "©",
                "all rights reserved",
            ]
            if any(keyword in line.lower() for keyword in skip_keywords):
                continue

            clinical_keywords = [
                "recommendation",
                "recommendations",
                "should",
                "strong recommendation",
                "conditional recommendation",
                "clinicians",
                "patients",
                "treatment",
                "management",
                "diagnosis",
                "assessment",
                "therapy",
                "intervention",
                "pharmacologic",
                "monitoring",
                "screening",
                "diabetes",
                "glycaemic",
            ]
            if any(keyword in line.lower() for keyword in clinical_keywords):
                meaningful_lines.append(line)

        if meaningful_lines:
            content = "\n".join(meaningful_lines[:8])
        else:
            content = content[:1000]

        if len(content) > 2000:
            truncated = content[:2000]
            last_period = truncated.rfind(".")
            if last_period > 1000:
                content = truncated[: last_period + 1] + "..."
            else:
                content = truncated + "..."

        return content

    def _extract_bmj_guideline_content(self, text):
        """BMJ Rapid Recommendation content and key recommendations, from page text."""
        content = self._clean_generic_content(text)

        lines = [line.strip() for line in text.splitlines() if line.strip()]
        recommendations = []
        grading = []
        tokens = [
            "strong recommendation",
            "conditional recommendation",
            "weak recommendation",
            "good practice statement",
        ]

        for idx, line in enumerate(lines):
            lower = line.lower()
            if "recommendation" not in lower:
                continue
            if len(line) > 180:
                continue

            title_clean = line.lstrip("#").strip()
            if title_clean.startswith("+"):
                continue
            if title_clean.lower().startswith("rapid recommendations"):
                continue

            summary_lines = []
            for following in lines[idx + 1 : idx + 10]:
                if "recommendation" in following.lower() and len(following) < 180:
                    break
                if len(following) < 40:
                    continue
                summary_lines.append(following)
                if len(summary_lines) >= 3:
                    break

            summary = " ".join(summary_lines)
            if summary:
                recommendations.append({"title": title_clean, "summary": summary[:400]})

            strength = None
            for token in tokens:
                if token in lower or any(token in s.lower() for s in summary_lines):
                    strength = token.title()
                    break

            if not strength:
                grade_match = re.search(r"grade\s+[A-D1-9]+", lower)
                if grade_match:
                    strength = grade_match.group(0).title()

            if strength and not any(
                entry.get("section") == title_clean for entry in grading
            ):
                grading.append({"section": title_clean, "strength": strength})

        return {
            "content": content,
            "key_recommendations": recommendations[:5],
            "evidence_strength": grading,
        }

    def _extract_dmj_guideline_content(self, text):
        """Diabetes & Metabolism Journal guideline content and GRADE statements, from page text."""
        content = self._clean_generic_content(text)

        lines = [line.strip() for line in text.splitlines() if line.strip()]
        recommendations = []
        grading = []

        for idx, line in enumerate(lines):
            lower = line.lower()
            if not any(
                keyword in lower
                for keyword in ["recommendation", "statement", "guideline"]
            ):
                continue
            if len(line) > 200:
                continue

            title_clean = line.lstrip("#").strip()
            if title_clean.startswith("+") or title_clean.startswith("Table"):
                continue

            summary_lines = []
            for following in lines[idx + 1 : idx + 10]:
                if (
                    any(
                        keyword in following.lower()
                        for keyword in ["recommendation", "statement", "guideline"]
                    )
                    and len(following) < 200
                ):
                    break
                if len(following) < 30:
                    continue
                summary_lines.append(following)
                if len(summary_lines) >= 3:
                    break

            summary = " ".join(summary_lines)
            if summary:
                recommendations.append({"title": title_clean, "summary": summary[:400]})

            strength = None
            grade_match = re.search(r"grade\s+[A-E]\b", lower)
            if grade_match:
                strength = grade_match.group(0).title()
            level_match = re.search(r"level\s+[0-4]", lower)
            if level_match:
                level_text = level_match.group(0).title()
                strength = f"{strength} ({level_text})" if strength else level_text

            for line_text in summary_lines:
                lower_line = line_text.lower()
                if "strong" in lower_line and "recommendation" in lower_line:
                    strength = "Strong recommendation"
                    break
                if "conditional" in lower_line and "recommendation" in lower_line:
                    strength = "Conditional recommendation"
                    break

            if strength and not any(
                entry.get("section") == title_clean for entry in grading
            ):
                grading.append({"section": title_clean, "strength": strength})

        return {
            "content": content,
            "key_recommendations": recommendations[:5],
            "evidence_strength": grading,
        }


def _dc_value(metadata, field):
    """First value of a Dublin Core field in a DSpace metadata block."""
    values = metadata.get(field) or []
    return values[0].get("value") if values else None


@register_tool()
class WHOGuidelinesTool(BaseTool):
    """
    WHO (World Health Organization) Guidelines Search Tool.
    Searches WHO official guidelines from their publications website.

    Two query-specific backends are used, in order:

    1. ``who.int/health-topics/<slug>`` — WHO's curated topic pages. Only
       exists for terms WHO treats as a health topic ("tuberculosis",
       "trachoma"), so it misses drug names and most narrow terms.
    2. WHO IRIS (``iris.who.int``), WHO's official institutional
       repository, searched over its DSpace REST API.

    Both answer the query that was asked. There is deliberately no
    generic fallback listing: returning WHO's most recent publications
    for a query they do not match presents unrelated documents as
    search results.

    Both backends emit results through ``_result``, so ``is_guideline``
    means the same thing whichever one answered. Neither WHO topic pages
    nor IRIS have a "guideline" document type -- topic pages list fact
    sheets and technical reports alongside guidelines -- so the flag is
    derived from the record rather than asserted for every hit.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://www.who.int"
        self.iris_base_url = "https://iris.who.int"
        self.iris_search_url = (
            f"{self.iris_base_url}/server/api/discover/search/objects"
        )
        self.session = requests.Session()
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
            }
        )

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_who_guidelines(query, limit)

    def _topic_slug(self, query):
        """Convert search query to WHO health-topics URL slug candidates."""
        import re

        slug_full = re.sub(r"[^a-z0-9]+", "-", query.lower()).strip("-")
        # Also try just the first significant term
        words = [
            w
            for w in query.lower().split()
            if len(w) > 3
            and w
            not in {
                "what",
                "when",
                "which",
                "with",
                "from",
                "that",
                "this",
                "treatment",
                "management",
                "therapy",
                "disorder",
                "disease",
                "syndrome",
            }
        ]
        slug_first = words[0] if words else slug_full
        # Return unique candidates to try
        slugs = []
        for s in [slug_full, slug_first]:
            if s and s not in slugs:
                slugs.append(s)
        return slugs

    def _scrape_topic_publications(self, topic_slug):
        """Fetch WHO health topic page and extract publication links."""
        url = f"{self.base_url}/health-topics/{topic_slug}"
        try:
            resp = self.session.get(url, timeout=20)
            if resp.status_code != 200:
                return []
            soup = BeautifulSoup(resp.content, "html.parser")
            results = []
            seen = set()
            for a in soup.find_all("a", href=True):
                href = a["href"]
                text = a.get_text().strip()
                if (
                    ("/publications/i/item/" in href or "/publications/m/item/" in href)
                    and text
                    and len(text) > 15
                    and href not in seen
                    # Every page of the site links a policy document there.
                    and not a.find_parent("footer")
                ):
                    seen.add(href)
                    full_url = href if href.startswith("http") else self.base_url + href
                    results.append(
                        self._result(
                            title=text,
                            url=full_url,
                            matched_via=f"health_topic:{topic_slug}",
                        )
                    )
            return results
        except Exception:
            return []

    @staticmethod
    def _result(
        *,
        title,
        url,
        matched_via,
        description=None,
        document_type=None,
        date_issued=None,
    ):
        """Shape one result, whichever backend produced it."""
        return {
            "title": title,
            "url": url,
            "description": description,
            "content": None,
            "source": "WHO",
            "organization": "World Health Organization",
            # Neither backend exposes a "guideline" document type, so this
            # is read off the record instead of asserted for every hit.
            "is_guideline": "guideline" in f"{title} {document_type or ''}".lower(),
            "official": True,
            "document_type": document_type,
            "date_issued": date_issued,
            "matched_via": matched_via,
        }

    def _search_iris(self, query, limit):
        """Search WHO IRIS, WHO's official publication repository.

        Used when no WHO health-topic page matches the query. Unlike the
        topic pages this is a real text search, so a term WHO has no
        documents for returns nothing rather than something unrelated.

        IRIS also holds decades of journal articles and ranks them high, so up to
        half of the rows are kept for matches with "guideline" and a word of the
        query in the title.
        """
        size = max(1, min(int(limit), 100))
        found, total = self._iris_page(query, size)
        rows = []
        if found:
            try:
                titled, _ = self._iris_page(
                    query, size, {"f.title": "guideline,contains"}
                )
                words = _who_query_words(query)
                rows = [
                    row
                    for row in titled
                    if any(word in row["title"].lower() for word in words)
                ][: (size + 1) // 2]
            except (requests.exceptions.RequestException, ValueError):
                pass  # The plain search has answered.
        urls = {row["url"] for row in rows}
        rows = [*rows, *(row for row in found if row["url"] not in urls)][:size]
        return _guideline_envelope(rows, total=total, source="WHO IRIS")

    def _iris_page(self, query, size, filters=None):
        """One page of IRIS matches and how many documents match in all."""
        response = self.session.get(
            self.iris_search_url,
            params={
                "query": query,
                "size": size,
                "dsoType": "item",
                **(filters or {}),
            },
            # IRIS answers 403 to the browser-style User-Agent this session sends to
            # www.who.int (and to python-requests' default one) but serves an
            # identified API client, so say who is asking.
            headers={
                "Accept": "application/json",
                "User-Agent": "ToolUniverse/1.0 (+https://github.com/mims-harvard/ToolUniverse)",
            },
            timeout=30,
        )
        response.raise_for_status()
        search_result = response.json().get("_embedded", {}).get("searchResult", {})
        objects = search_result.get("_embedded", {}).get("objects", [])
        # IRIS is a DSpace repository and reports the match count in
        # `page.totalElements` (live: query=tuberculosis&size=3 -> 28435).
        total = search_result.get("page", {}).get("totalElements")

        results = []
        for obj in objects[:size]:
            item = obj.get("_embedded", {}).get("indexableObject", {})
            metadata = item.get("metadata", {})
            title = item.get("name") or _dc_value(metadata, "dc.title")
            if not title:
                continue
            handle = item.get("handle")
            results.append(
                self._result(
                    title=title,
                    url=(
                        f"{self.iris_base_url}/handle/{handle}"
                        if handle
                        else _dc_value(metadata, "dc.identifier.uri")
                    ),
                    description=_dc_value(metadata, "dc.description.abstract"),
                    document_type=_dc_value(metadata, "dc.type"),
                    date_issued=_dc_value(metadata, "dc.date.issued"),
                    matched_via="iris_search",
                )
            )
        return results, total

    def _search_who_guidelines(self, query, limit):
        """Search WHO health-topic pages, then WHO IRIS."""
        try:
            words = _who_query_words(query)
            topic_page, from_topic_page = [], []
            # WHO's curated topic pages, where the query names a health topic.
            for attempt, slug in enumerate(self._topic_slug(query)):
                if attempt:
                    # Space out repeat hits on who.int, not the first request
                    # of the call, which has no predecessor to be polite to.
                    time.sleep(0.5)
                guidelines = self._scrape_topic_publications(slug)
                if not guidelines:
                    continue
                if not set(words) - set(slug.split("-")):
                    # A topic page is a curated list, not a search index: it
                    # publishes no match count, so `total` stays None rather
                    # than echoing the page size as if it were one.
                    answer = _guideline_envelope(
                        guidelines[:limit],
                        total=None,
                        retrieved=len(guidelines),
                        source="WHO",
                    )
                    if len(guidelines) > limit:
                        answer["metadata"]["truncated"] = True
                        answer["metadata"]["truncation_note"] = (
                            f"Shows {limit} of the {len(guidelines)} publications "
                            "on WHO's topic page. Raise `limit` to see the rest."
                        )
                    return answer
                # The page answers one word of the query. "hypertension treatment
                # adults" got a salt handbook and not the treatment guideline.
                topic_page = guidelines
                from_topic_page = [
                    row
                    for row in guidelines
                    if all(word in row["title"].lower() for word in words)
                ]
                break

            # Otherwise search the WHO IRIS repository for the query itself.
            try:
                answer = self._search_iris(query, limit)
            except (requests.exceptions.RequestException, ValueError) as e:
                if not topic_page:
                    raise
                answer = _guideline_envelope(
                    topic_page[:limit],
                    total=None,
                    retrieved=len(topic_page),
                    source="WHO",
                )
                answer["metadata"]["warning"] = (
                    f"WHO's document repository could not be searched ({e}). These "
                    "are the publications on WHO's topic page, which covers only "
                    "part of the query."
                )
                return answer
            if from_topic_page:
                listed = {row["title"].lower() for row in from_topic_page}
                answer["data"] = [
                    *from_topic_page,
                    *(r for r in answer["data"] if r["title"].lower() not in listed),
                ][:limit]
                answer["metadata"]["returned"] = len(answer["data"])
            return answer

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to access WHO guidelines: {str(e)}",
                "source": "WHO",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error processing WHO guidelines: {str(e)}",
                "source": "WHO",
            }


@register_tool()
class OpenAlexGuidelinesTool(BaseTool):
    """
    OpenAlex Guidelines Search Tool.
    Specialized tool for searching clinical practice guidelines using OpenAlex API.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://api.openalex.org/works"

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)
        year_from = arguments.get("year_from", None)
        year_to = arguments.get("year_to", None)

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_openalex_guidelines(query, limit, year_from, year_to)

    def _search_openalex_guidelines(self, query, limit, year_from=None, year_to=None):
        """Search for clinical guidelines using OpenAlex API."""
        if limit == 0:
            return _guideline_envelope([], total=0, retrieved=0, source="OpenAlex")

        try:
            # Build search query to focus on guidelines
            search_query = (
                f'{query} AND (guideline OR "clinical practice" OR recommendation)'
            )

            # Build parameters
            params = {
                "search": search_query,
                "per_page": min(limit, 50),
                "sort": "relevance_score:desc",  # Sort by relevance to query
            }

            # Add year filters
            filters = []
            if year_from and year_to:
                filters.append(f"publication_year:{year_from}-{year_to}")
            elif year_from:
                filters.append(f"from_publication_date:{year_from}-01-01")
            elif year_to:
                filters.append(f"to_publication_date:{year_to}-12-31")

            # Filter for articles
            filters.append("type:article")

            if filters:
                params["filter"] = ",".join(filters)

            response = requests.get(self.base_url, params=params, timeout=30)
            response.raise_for_status()

            data = response.json()
            results = data.get("results", [])
            total = data.get("meta", {}).get("count")

            guidelines = []
            for work in results:
                # Extract information
                title = work.get("title", "N/A")
                year = work.get("publication_year", "N/A")
                # OpenAlex reports the DOI pre-resolved
                # ("https://doi.org/10.1/x"), which made `doi` and the `url`
                # built from it the same string. Report the bare DOI here and
                # leave the resolver link to `url`.
                doi = (work.get("doi") or "").replace("https://doi.org/", "")
                openalex_id = work.get("id", "")
                cited_by = work.get("cited_by_count", 0)

                # Extract authors
                authors = []
                authorships = work.get("authorships", [])
                for authorship in authorships[:5]:
                    author = authorship.get("author", {})
                    author_name = author.get("display_name", "")
                    if author_name:
                        authors.append(author_name)

                # Extract institutions
                institutions = []
                for authorship in authorships[:3]:
                    for inst in authorship.get("institutions", []):
                        inst_name = inst.get("display_name", "")
                        if inst_name and inst_name not in institutions:
                            institutions.append(inst_name)

                # Extract abstract
                abstract_inverted = work.get("abstract_inverted_index", {})
                abstract = (
                    self._reconstruct_abstract(abstract_inverted)
                    if abstract_inverted
                    else None
                )

                # More strict guideline detection
                title_lower = title.lower()
                abstract_lower = abstract.lower() if abstract else ""

                # Must contain specific guideline keywords
                guideline_keywords = [
                    "guideline",
                    "practice guideline",
                    "clinical guideline",
                    "recommendation",
                    "consensus statement",
                    "position statement",
                    "clinical practice",
                    "best practice",
                ]

                has_guideline_keywords = any(
                    keyword in title_lower or keyword in abstract_lower
                    for keyword in guideline_keywords
                )

                # Check structured concepts from OpenAlex for guideline markers
                concepts = work.get("concepts", []) or []
                has_guideline_concept = False
                for concept in concepts:
                    display_name = concept.get("display_name", "").lower()
                    if any(
                        term in display_name
                        for term in [
                            "guideline",
                            "clinical practice",
                            "recommendation",
                            "consensus",
                        ]
                    ):
                        has_guideline_concept = True
                        break

                primary_topic = work.get("primary_topic", {}) or {}
                primary_topic_name = primary_topic.get("display_name", "").lower()
                if any(
                    term in primary_topic_name
                    for term in ["guideline", "clinical practice", "recommendation"]
                ):
                    has_guideline_concept = True

                # Determine if it's a guideline — either keyword or concept match
                is_guideline = (
                    has_guideline_keywords or has_guideline_concept
                ) and len(title) > 20

                # Build URL. `doi` is bare here, so the resolver link lives
                # only in this field; with no DOI the OpenAlex landing page is
                # the only link there is.
                url = f"https://doi.org/{doi}" if doi else openalex_id

                # Only add if it's actually a guideline
                if is_guideline:
                    abstract_text = abstract[:500] if abstract else None
                    guideline = {
                        "title": title,
                        "authors": authors,
                        "institutions": institutions[:3],
                        "year": year,
                        "doi": doi,
                        "url": url,
                        "openalex_id": openalex_id,
                        "cited_by_count": cited_by,
                        "is_guideline": is_guideline,
                        "source": "OpenAlex",
                        "abstract": abstract_text,
                        # Always null: a search reads no guideline text. The
                        # abstract is in `abstract`. Kept as a key, null, like
                        # WHO_Guidelines_Search.
                        "content": None,
                    }

                    guidelines.append(guideline)

                    # Stop when we have enough guidelines
                    if len(guidelines) >= limit:
                        break

            return _guideline_envelope(
                guidelines, total=total, retrieved=len(results), source="OpenAlex"
            )

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to search OpenAlex: {str(e)}",
                "source": "OpenAlex",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error processing OpenAlex response: {str(e)}",
                "source": "OpenAlex",
            }

    def _reconstruct_abstract(self, abstract_inverted_index):
        """Reconstruct abstract from inverted index."""
        if not abstract_inverted_index:
            return None

        try:
            # Create a list to hold words at their positions
            max_position = max(
                max(positions) for positions in abstract_inverted_index.values()
            )
            words = [""] * (max_position + 1)

            # Place each word at its positions
            for word, positions in abstract_inverted_index.items():
                for pos in positions:
                    words[pos] = word

            # Join words to form abstract
            abstract = " ".join(words).strip()
            return abstract

        except Exception:
            return None


@register_tool()
class NICEGuidelineFullTextTool(BaseTool):
    """
    Fetch full text content from NICE guideline pages.
    Takes a NICE guideline URL and extracts the complete guideline content.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://www.nice.org.uk"
        self.session = public_only(requests.Session())
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            }
        )

    def run(self, arguments):
        url = arguments.get("url", "")

        if not url:
            return {"status": "error", "error": "URL parameter is required"}

        # Ensure it's a NICE URL
        if not _is_on(url, "nice.org.uk"):
            return {
                "status": "error",
                "error": "URL must be a NICE guideline URL (nice.org.uk)",
            }

        return self._fetch_full_guideline(url)

    def _fetch_full_guideline(self, url):
        """Fetch complete guideline content from NICE page."""
        try:
            time.sleep(1)  # Be respectful
            response = self.session.get(url, timeout=30)
            response.raise_for_status()

            soup = BeautifulSoup(response.content, "html.parser")

            # Extract title
            title_elem = soup.find("h1") or soup.find("title")
            title = title_elem.get_text().strip() if title_elem else "Unknown Title"

            # Extract guideline metadata
            metadata = {}

            # Published date
            date_elem = soup.find("time") or soup.find(
                "span", {"class": "published-date"}
            )
            if date_elem:
                metadata["published_date"] = date_elem.get_text().strip()

            # Guideline code (e.g., NG28)
            code_match = re.search(r"\(([A-Z]{2,3}\d+)\)", title)
            if code_match:
                metadata["guideline_code"] = code_match.group(1)

            # Extract main content sections
            content_sections = []

            # Find main content div - NICE uses specific structure
            main_content = (
                soup.find("div", {"class": "content"})
                or soup.find("main")
                or soup.find("article")
            )

            if main_content:
                # Extract all headings and their content
                all_headings = main_content.find_all(["h1", "h2", "h3", "h4", "h5"])

                for heading in all_headings:
                    heading_text = heading.get_text().strip()

                    # Find content between this heading and the next
                    content_parts = []
                    current = heading.find_next_sibling()

                    while current and current.name not in [
                        "h1",
                        "h2",
                        "h3",
                        "h4",
                        "h5",
                    ]:
                        if current.name == "p":
                            text = current.get_text().strip()
                            if text:
                                content_parts.append(text)
                        elif current.name in ["ul", "ol"]:
                            items = current.find_all("li")
                            for li in items:
                                content_parts.append(f"  • {li.get_text().strip()}")
                        elif current.name == "div":
                            # Check if div has paragraphs
                            paras = current.find_all("p", recursive=False)
                            for p in paras:
                                text = p.get_text().strip()
                                if text:
                                    content_parts.append(text)

                        current = current.find_next_sibling()

                    if content_parts:
                        content_sections.append(
                            {
                                "heading": heading_text,
                                "content": "\n\n".join(content_parts),
                            }
                        )

                # If no sections found with headings, extract all paragraphs
                if not content_sections:
                    all_paragraphs = main_content.find_all("p")
                    all_text = "\n\n".join(
                        [
                            p.get_text().strip()
                            for p in all_paragraphs
                            if p.get_text().strip()
                        ]
                    )
                    if all_text:
                        content_sections.append(
                            {"heading": "Content", "content": all_text}
                        )

            # Compile full text
            full_text_parts = []
            for section in content_sections:
                if section["heading"]:
                    full_text_parts.append(f"## {section['heading']}")
                full_text_parts.append(section["content"])

            full_text = "\n\n".join(full_text_parts)

            # Extract recommendations specifically
            recommendations = []
            rec_sections = soup.find_all(
                ["div", "section"], class_=re.compile(r"recommendation")
            )
            for rec in rec_sections[:20]:  # Limit to first 20 recommendations
                rec_text = rec.get_text().strip()
                if rec_text and len(rec_text) > 20:
                    recommendations.append(rec_text)

            return {
                "url": url,
                "title": title,
                "metadata": metadata,
                "full_text": full_text,
                "full_text_length": len(full_text),
                "sections_count": len(content_sections),
                "recommendations": recommendations[:20] if recommendations else None,
                "recommendations_count": len(recommendations[:20])
                if recommendations
                else 0,
                "total_recommendations": len(recommendations) if recommendations else 0,
                "source": "NICE",
                "content_type": "full_guideline",
            }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to fetch NICE guideline: {str(e)}",
                "url": url,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error parsing NICE guideline: {str(e)}",
                "url": url,
            }


@register_tool()
class WHOGuidelineFullTextTool(BaseTool):
    """
    Fetch full text content from WHO guideline pages.
    Takes a WHO publication URL and extracts content or PDF download link.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.base_url = "https://www.who.int"
        self.session = public_only(requests.Session())
        self.session.headers.update(
            {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            }
        )

    def run(self, arguments):
        url = arguments.get("url", "")

        if not url:
            return {"status": "error", "error": "URL parameter is required"}

        # Ensure it's a WHO URL
        if not _is_on(url, "who.int"):
            return {
                "status": "error",
                "error": "URL must be a WHO publication URL (who.int)",
            }

        return self._fetch_who_guideline(url)

    def _fetch_who_guideline(self, url):
        """Fetch WHO guideline content and PDF link."""
        try:
            time.sleep(1)  # Be respectful
            response = self.session.get(url, timeout=30)
            response.raise_for_status()

            soup = BeautifulSoup(response.content, "html.parser")

            # Extract title
            title_elem = soup.find("h1") or soup.find("title")
            title = title_elem.get_text().strip() if title_elem else "Unknown Title"

            # Extract metadata
            metadata = {}

            # Publication date
            date_elem = soup.find("time") or soup.find(
                "span", class_=re.compile(r"date")
            )
            if date_elem:
                metadata["published_date"] = date_elem.get_text().strip()

            # ISBN
            isbn_elem = soup.find(string=re.compile(r"ISBN"))
            if isbn_elem:
                isbn_match = re.search(r"ISBN[:\s]*([\d\-]+)", isbn_elem)
                if isbn_match:
                    metadata["isbn"] = isbn_match.group(1)

            # Find PDF download link
            pdf_link = None
            pdf_links = soup.find_all("a", href=re.compile(r"\.pdf$", re.I))

            for link in pdf_links:
                href = link.get("href", "")
                if href:
                    # Make absolute URL
                    if href.startswith("http"):
                        pdf_link = href
                    elif href.startswith("//"):
                        pdf_link = "https:" + href
                    elif href.startswith("/"):
                        pdf_link = self.base_url + href
                    else:
                        pdf_link = self.base_url + "/" + href

                    # Prefer full document over excerpts
                    link_text = link.get_text().lower()
                    if "full" in link_text or "complete" in link_text:
                        break

            # Extract overview/description
            overview = ""
            overview_section = soup.find(
                "div", class_=re.compile(r"overview|description|summary")
            ) or soup.find(
                "section", class_=re.compile(r"overview|description|summary")
            )

            if overview_section:
                paragraphs = overview_section.find_all("p")
                overview = "\n\n".join(
                    [p.get_text().strip() for p in paragraphs if p.get_text().strip()]
                )

            # Extract key facts/highlights
            key_facts = []
            facts_section = soup.find(
                ["div", "section"], class_=re.compile(r"key.*facts|highlights")
            )
            if facts_section:
                items = facts_section.find_all("li")
                key_facts = [
                    li.get_text().strip() for li in items if li.get_text().strip()
                ]

            # Try to extract main content
            main_content = ""
            content_div = (
                soup.find("div", {"class": "content"})
                or soup.find("main")
                or soup.find("article")
            )

            if content_div:
                # Get all paragraphs
                paragraphs = content_div.find_all("p")
                content_parts = []
                for p in paragraphs[:50]:  # Limit to avoid too much content
                    text = p.get_text().strip()
                    if len(text) > 30:  # Skip very short paragraphs
                        content_parts.append(text)

                main_content = "\n\n".join(content_parts)

            return {
                "url": url,
                "title": title,
                "metadata": metadata,
                "overview": overview,
                "main_content": main_content,
                "content_length": len(main_content),
                "key_facts": key_facts if key_facts else None,
                "pdf_download_url": pdf_link,
                "has_pdf": pdf_link is not None,
                "source": "WHO",
                "content_type": "guideline_page",
                "note": (
                    "Full text available as PDF download"
                    if pdf_link
                    else "Limited web content available"
                ),
            }

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"Failed to fetch WHO guideline: {str(e)}",
                "url": url,
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error parsing WHO guideline: {str(e)}",
                "url": url,
            }


@register_tool()
class CMAGuidelinesTool(BaseTool):
    """
    Canadian clinical practice guidelines search tool.
    Searches PubMed for Canadian clinical practice guidelines published by Canadian
    healthcare organizations including CMA, Canadian Task Force, and others.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.pubmed_search_url = (
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi"
        )
        self.pubmed_fetch_url = (
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
        )

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)

        if not query:
            return {"status": "error", "error": "Query parameter is required"}

        return self._search_cma_guidelines(query, limit)

    def _search_cma_guidelines(self, query, limit):
        """Search Canadian clinical guidelines via PubMed."""
        try:
            search_query = (
                f'({query}) AND ("practice guideline"[Publication Type]) AND '
                f"(Canada[Affiliation] OR Canadian[Title/Abstract] OR "
                f'"Canadian Medical Association"[Corporate Author] OR '
                f'"Health Canada"[Corporate Author])'
            )

            search_params = {
                "db": "pubmed",
                "term": search_query,
                "retmax": limit,
                "sort": "relevance",
                "retmode": "json",
            }
            wait_for_ncbi()
            search_resp = requests.get(
                self.pubmed_search_url, params=search_params, timeout=15
            )
            search_resp.raise_for_status()
            pmids = search_resp.json().get("esearchresult", {}).get("idlist", [])

            if not pmids:
                return []

            from xml.etree import ElementTree as ET

            fetch_params = {
                "db": "pubmed",
                "id": ",".join(pmids),
                "retmode": "xml",
                "rettype": "abstract",
            }
            wait_for_ncbi()
            fetch_resp = requests.get(
                self.pubmed_fetch_url, params=fetch_params, timeout=15
            )
            fetch_resp.raise_for_status()
            root = ET.fromstring(fetch_resp.content)

            guidelines = []
            for pub_article in root.findall(".//PubmedArticle"):
                try:
                    pmid = pub_article.findtext(".//PMID", "")
                    title = pub_article.findtext(".//ArticleTitle", "")
                    abstract = pub_article.findtext(".//AbstractText", "")
                    year = pub_article.findtext(".//PubDate/Year", "")
                    journal = pub_article.findtext(".//Journal/Title", "")
                    affils = [
                        a.text for a in pub_article.findall(".//Affiliation") if a.text
                    ]
                    org = affils[0][:100] if affils else journal

                    guidelines.append(
                        {
                            "title": title,
                            "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                            "description": abstract[:300] if abstract else "",
                            "content": abstract[:1000] if abstract else "",
                            "date": year,
                            "source": "CMA/PubMed",
                            "organization": org,
                            "is_guideline": True,
                            "official": True,
                            "pmid": pmid,
                        }
                    )
                except Exception:
                    continue

            return guidelines

        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"PubMed search failed: {redact_url_secrets(str(e))}",
                "source": "CMA",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Error searching Canadian guidelines: {redact_url_secrets(str(e))}",
                "source": "CMA",
            }


# ---------------------------------------------------------------------------
# SIGN (Scottish Intercollegiate Guidelines Network) Tools
# ---------------------------------------------------------------------------

_SIGN_URL = "https://www.sign.ac.uk/our-guidelines/"
_SIGN_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def _fetch_sign_table():
    """Fetch the SIGN guidelines page and parse the HTML table rows.

    Returns a list of dicts with keys: number, title, topic, published, url.
    Raises requests.RequestException or ValueError on failure.
    """
    resp = requests.get(_SIGN_URL, headers=_SIGN_HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "html.parser")

    rows = []
    for tr in soup.find_all("tr"):
        cells = tr.find_all(["td", "th"])
        if len(cells) < 4:
            continue
        # Skip header rows that have no link
        link_elem = cells[1].find("a", href=True)
        if not link_elem:
            continue
        number_text = cells[0].get_text(strip=True)
        # Only keep rows where the first cell is a guideline number (integer)
        if not number_text.isdigit():
            continue
        title = link_elem.get_text(strip=True)
        href = link_elem["href"]
        # Build absolute URL
        if href.startswith("http"):
            url = href
        else:
            url = "https://www.sign.ac.uk" + href
        topic = cells[2].get_text(strip=True)
        published = cells[3].get_text(strip=True)
        rows.append(
            {
                "number": int(number_text),
                "title": title,
                "topic": topic,
                "published": published,
                "url": url,
            }
        )
    return rows


@register_tool()
class SIGNSearchGuidelinesTool(BaseTool):
    """
    Search SIGN (Scottish Intercollegiate Guidelines Network) clinical guidelines
    by keyword.  Fetches the full SIGN guidelines table (84 guidelines as of 2024)
    and filters results client-side.
    """

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)
        offset = arguments.get("offset", 0)

        if not query:
            return {"status": "error", "error": "query parameter is required"}
        page_error = _validate_guideline_pagination(limit, offset)
        if page_error:
            return page_error

        try:
            rows = _fetch_sign_table()
        except requests.RequestException as exc:
            return {
                "status": "error",
                "error": f"Failed to fetch SIGN guidelines: {exc}",
            }
        except Exception as exc:
            return {
                "status": "error",
                "error": f"Error parsing SIGN guidelines page: {exc}",
            }

        results = _rank_by_terms(rows, query, ("title", "topic"))
        return _paginate_guidelines(results, limit, offset)


@register_tool()
class SIGNListGuidelinesTool(BaseTool):
    """
    List SIGN (Scottish Intercollegiate Guidelines Network) clinical guidelines,
    optionally filtered by clinical topic/specialty.  Returns up to `limit`
    guidelines from the full SIGN guidelines table.
    """

    def run(self, arguments):
        topic = arguments.get("topic", None)
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)

        page_error = _validate_guideline_pagination(limit, offset)
        if page_error:
            return page_error

        try:
            rows = _fetch_sign_table()
        except requests.RequestException as exc:
            return {
                "status": "error",
                "error": f"Failed to fetch SIGN guidelines: {exc}",
            }
        except Exception as exc:
            return {
                "status": "error",
                "error": f"Error parsing SIGN guidelines page: {exc}",
            }

        if topic:
            topic_lower = topic.lower()
            matched = [r for r in rows if topic_lower in r["topic"].lower()]
            if not matched:
                # SIGN files its guidelines under a dozen fixed topic names, so a
                # topic it does not use ("ophthalmology" for "Eye") is a wrong
                # value, not an empty specialty: say which names exist.
                topics = sorted({r["topic"] for r in rows if r["topic"]})
                return {
                    "status": "error",
                    "error": (
                        f"No SIGN topic matches '{topic}'. SIGN topics: "
                        f"{', '.join(topics)}."
                    ),
                    "available_topics": topics,
                }
            rows = matched

        return _paginate_guidelines(rows, limit, offset)


# ---------------------------------------------------------------------------
# CTFPHC (Canadian Task Force on Preventive Health Care) Tools
# ---------------------------------------------------------------------------

_CTFPHC_URL = "https://canadiantaskforce.ca/guidelines/published-guidelines/"
_CTFPHC_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
}


def _validate_guideline_pagination(limit, offset):
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        return {"status": "error", "error": "limit must be a positive integer"}
    if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
        return {
            "status": "error",
            "error": "offset must be a non-negative integer",
        }
    return None


def _paginate_guidelines(rows, limit, offset):
    """Keep the historical list result while making every page recoverable."""
    total = len(rows)
    page = rows[offset : offset + limit]
    next_offset = offset + len(page)
    has_more = next_offset < total
    pagination = {
        "total_count": total,
        "returned": len(page),
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
        "result_set_complete": offset == 0 and len(page) == total,
    }
    return [{**row, "search_pagination": pagination} for row in page]


def _fetch_ctfphc_links():
    """Fetch CTFPHC published-guidelines index and return list of guideline dicts.

    Each dict has: title, url, year (str or None).
    """
    resp = requests.get(_CTFPHC_URL, headers=_CTFPHC_HEADERS, timeout=30)
    resp.raise_for_status()
    soup = BeautifulSoup(resp.content, "html.parser")

    guidelines = []
    seen_urls = set()

    for a in soup.find_all("a", href=True):
        href = a["href"]
        # Must be a specific published-guidelines slug (not the index page itself)
        if not re.search(r"/published-guidelines/[^/]+/?$", href):
            continue
        # Exclude the index page itself
        if href.rstrip("/").endswith("/published-guidelines"):
            continue

        # Build absolute URL
        if href.startswith("http"):
            url = href
        else:
            url = "https://canadiantaskforce.ca" + href

        if url in seen_urls:
            continue
        seen_urls.add(url)

        title_raw = a.get_text(strip=True)
        if not title_raw or len(title_raw) < 3:
            continue

        # Extract year from title like "Cognitive Impairment (2024)"
        year_match = re.search(r"\((\d{4})\)", title_raw)
        year = year_match.group(1) if year_match else None

        guidelines.append({"title": title_raw, "url": url, "year": year})

    return guidelines


@register_tool()
class CTFPHCListGuidelinesTool(BaseTool):
    """
    List all published guidelines from the Canadian Task Force on Preventive
    Health Care (CTFPHC).  Fetches the official published-guidelines index page
    and returns title, URL, and year for each guideline.
    """

    def run(self, arguments):
        limit = arguments.get("limit", 30)
        offset = arguments.get("offset", 0)

        page_error = _validate_guideline_pagination(limit, offset)
        if page_error:
            return page_error

        try:
            guidelines = _fetch_ctfphc_links()
        except requests.RequestException as exc:
            return {
                "status": "error",
                "error": f"Failed to fetch CTFPHC guidelines: {exc}",
            }
        except Exception as exc:
            return {
                "status": "error",
                "error": f"Error parsing CTFPHC guidelines page: {exc}",
            }

        return _paginate_guidelines(guidelines, limit, offset)


@register_tool()
class CTFPHCSearchGuidelinesTool(BaseTool):
    """
    Search published guidelines from the Canadian Task Force on Preventive
    Health Care (CTFPHC) by keyword.  Fetches the official index and filters
    client-side by title match.
    """

    def run(self, arguments):
        query = arguments.get("query", "")
        limit = arguments.get("limit", 10)
        offset = arguments.get("offset", 0)

        if not query:
            return {"status": "error", "error": "query parameter is required"}
        page_error = _validate_guideline_pagination(limit, offset)
        if page_error:
            return page_error

        try:
            guidelines = _fetch_ctfphc_links()
        except requests.RequestException as exc:
            return {
                "status": "error",
                "error": f"Failed to fetch CTFPHC guidelines: {exc}",
            }
        except Exception as exc:
            return {
                "status": "error",
                "error": f"Error parsing CTFPHC guidelines page: {exc}",
            }

        results = _rank_by_terms(guidelines, query, ("title",))
        return _paginate_guidelines(results, limit, offset)
