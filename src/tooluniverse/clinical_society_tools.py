"""
Clinical Society Guideline Tools (ADA, AHA/ACC, NCCN, IDSA).

Provides PubMed-based searches for clinical practice guidelines from
the American Diabetes Association (ADA), American Heart Association (AHA),
American College of Cardiology (ACC), and National Comprehensive Cancer
Network (NCCN).  Also provides web scraping for NCCN patient guidelines.
"""

import io
import math
import re
import time
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

from .base_tool import BaseTool
from .credentials import get_credential
from .ncbi_eutils_tool import wait_for_ncbi
from .tool_registry import register_tool

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_STOP_WORDS = frozenset("a an and for in is of on or the to use using with".split())

EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _eutils_params(extra=None):
    """Return base params with optional NCBI API key."""
    params = {}
    api_key = get_credential("NCBI_API_KEY")
    if api_key:
        params["api_key"] = api_key
    if extra:
        params.update(extra)
    return params


def _pubmed_search(query, limit=10, sort="date"):
    """Search PubMed and return list of PMIDs."""
    params = _eutils_params(
        {
            "db": "pubmed",
            "term": query,
            "retmode": "json",
            "retmax": limit,
            "sort": sort,
        }
    )
    wait_for_ncbi(params.get("api_key"))
    resp = requests.get(f"{EUTILS_BASE}/esearch.fcgi", params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    return data.get("esearchresult", {}).get("idlist", [])


def _pubmed_summaries(pmids):
    """Fetch PubMed esummary for a list of PMIDs. Returns dict keyed by PMID."""
    if not pmids:
        return {}
    params = _eutils_params(
        {
            "db": "pubmed",
            "id": ",".join(pmids),
            "retmode": "json",
        }
    )
    wait_for_ncbi(params.get("api_key"))
    resp = requests.get(f"{EUTILS_BASE}/esummary.fcgi", params=params, timeout=20)
    resp.raise_for_status()
    data = resp.json()
    result = data.get("result", {})
    # Remove the 'uids' key if present
    result.pop("uids", None)
    # A PMID that does not exist comes back as a record holding only an error.
    return {k: v for k, v in result.items() if not v.get("error")}


def _pubmed_abstracts(pmids):
    """Fetch abstracts for PMIDs using efetch XML. Returns dict PMID -> abstract."""
    if not pmids:
        return {}
    params = _eutils_params(
        {
            "db": "pubmed",
            "id": ",".join(pmids),
            "retmode": "xml",
            "rettype": "abstract",
        }
    )
    wait_for_ncbi(params.get("api_key"))
    resp = requests.get(f"{EUTILS_BASE}/efetch.fcgi", params=params, timeout=30)
    resp.raise_for_status()

    abstracts = {}
    try:
        root = ET.fromstring(resp.content)
        for article in root.findall(".//PubmedArticle"):
            pmid_elem = article.find(".//PMID")
            if pmid_elem is None:
                continue
            pmid = pmid_elem.text
            # Collect all AbstractText elements (may have multiple for structured)
            abstract_parts = []
            for at in article.findall(".//AbstractText"):
                label = at.get("Label", "")
                # Also gather tail text from child elements
                full = ET.tostring(at, encoding="unicode", method="text").strip()
                if label:
                    abstract_parts.append(f"{label}: {full}")
                else:
                    abstract_parts.append(full)
            abstracts[pmid] = " ".join(abstract_parts) if abstract_parts else ""
    except ET.ParseError:
        pass
    return abstracts


def _build_article_result(pmid, summary, abstract=""):
    """Build a standardized article result dict from esummary + abstract."""
    articleids = summary.get("articleids", [])
    pmc_ids = [a["value"] for a in articleids if a.get("idtype") == "pmc"]
    doi_ids = [a["value"] for a in articleids if a.get("idtype") == "doi"]

    pmc_id = pmc_ids[0] if pmc_ids else None
    doi = (
        doi_ids[0]
        if doi_ids
        else summary.get("elocationid", "").replace("doi: ", "")
        if "doi:" in summary.get("elocationid", "")
        else ""
    )

    # Extract year from pubdate
    pubdate = summary.get("pubdate", "")
    year_match = re.search(r"(\d{4})", pubdate)
    year = int(year_match.group(1)) if year_match else None

    # PubMed stamps every record's publication types -- "Practice Guideline",
    # "Guideline", "Review", "Editorial", "Comment". For a tool whose job is to
    # find clinical practice guidelines, this is the field that says whether a
    # hit IS one, and it reached no caller. `authors` is the writing committee a
    # guideline is attributed to; volume/issue/pages are the citation locus
    # needed to cite it. All were dropped on every search/listing row.
    authors = [
        a.get("name", "")
        for a in summary.get("authors", [])
        if isinstance(a, dict) and a.get("name")
    ]

    # The abstract was cut to 2000 characters in silence -- a caller could not
    # tell a 2000-char abstract from one that ends there. Disclose it per row.
    full_abstract = abstract or ""
    abstract_truncated = len(full_abstract) > 2000

    result = {
        "title": summary.get("title", ""),
        "abstract": full_abstract[:2000],
        "abstract_truncated": abstract_truncated,
        "authors": authors,
        "publication_types": summary.get("pubtype", []),
        "year": year,
        "pmid": pmid,
        "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
        "pmc_url": f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/"
        if pmc_id
        else None,
        "doi": doi,
        "journal": summary.get("source", ""),
        "volume": summary.get("volume", ""),
        "issue": summary.get("issue", ""),
        "pages": summary.get("pages", ""),
        "publication_date": pubdate,
    }
    if abstract_truncated:
        result["abstract_full_length"] = len(full_abstract)
    return result


def _select_passages(passages, query, max_chars):
    """Whole passages naming most of the query's words, in document order.

    Rare words count more than words found everywhere. Returns "" when no
    passage holds any of them.
    """
    words = {
        w for w in re.findall(r"[a-z0-9]+", str(query).lower()) if w not in _STOP_WORDS
    }
    held = [
        {w for w in words if re.search(rf"\b{w}", passage.lower())}
        for passage in passages
    ]
    weight = {
        w: math.log((len(passages) + 1) / (sum(w in h for h in held) + 1)) + 0.5
        for w in words
    }
    order = sorted(
        (i for i, h in enumerate(held) if h),
        key=lambda i: (-sum(weight[w] for w in held[i]), i),
    )
    chosen, used = [], 0
    for i in order:
        size = len(passages[i]) + 2
        if used + size > max_chars:
            if chosen:
                continue
            return passages[i][:max_chars]
        chosen.append(i)
        used += size
    return "\n\n".join(passages[i] for i in sorted(chosen))


def _add_full_text(result, pmc_id, max_chars, query=None):
    """Add the PMC full text, or its passages about ``query``, to a result."""
    snippet, total, error = _pmc_full_text(pmc_id, max_chars, query)
    result["full_text_snippet"] = snippet
    result["full_text_chars"] = len(snippet) if snippet else 0
    result["full_text_total_chars"] = total
    result["full_text_truncated"] = bool(snippet) and total > len(snippet)
    if error:
        result["full_text_error"] = error


def _collect_passages(element, passages):
    """Append headings, paragraphs and table rows of a JATS element, in order."""
    for child in element:
        if child.tag in ("title", "p"):
            text = _jats_text(child)
        elif child.tag == "tr":
            text = " | ".join(_jats_text(cell) for cell in child)
        elif child.tag in ("ref-list", "object-id", "graphic", "media"):
            continue
        else:
            _collect_passages(child, passages)
            continue
        if text.strip(" |"):
            passages.append(text)


def _jats_text(element):
    """Text of one element; a raised number is written ^9, so that 10^9/L does
    not become 109/L."""

    def parts(node):
        text = node.text or ""
        if node.tag == "sup" and text.strip()[:1].isdigit():
            text = "^" + text.strip()
        yield text
        for child in node:
            yield from parts(child)
            yield child.tail or ""

    return " ".join("".join(parts(element)).split())


def _pmc_full_text(pmc_id, max_chars, query=None):
    """Fetch an open-access full text from PMC.

    Returns (snippet, total_chars, error). The snippet is cut to max_chars;
    the caller discloses the cut, so that a text which simply ends is not
    confused with one that was shortened, and a failed fetch is not confused
    with an article that has no full text. With ``query`` the snippet holds
    the passages about it instead of the beginning.
    """
    params = _eutils_params(
        {"db": "pmc", "id": str(pmc_id).removeprefix("PMC"), "retmode": "xml"}
    )
    try:
        for attempt in (1, 2):
            wait_for_ncbi(params.get("api_key"))
            resp = requests.get(f"{EUTILS_BASE}/efetch.fcgi", params=params, timeout=60)
            # NCBI answers 429 under load; one wait is enough in practice and
            # the failure used to be swallowed entirely.
            if attempt == 2 or resp.status_code not in (429, 500, 502, 503):
                break
            time.sleep(2)
        if resp.status_code != 200:
            return None, 0, f"PMC full text request returned HTTP {resp.status_code}"
        root = ET.fromstring(resp.content)
    except Exception as exc:  # network, timeout or an answer that is not XML
        return None, 0, f"PMC full text could not be fetched: {exc}"

    passages = []
    for part in ("body", "floats-group"):
        for element in root.findall(f"./article/{part}"):
            _collect_passages(element, passages)
    if not passages:
        if b"does not allow downloading" in resp.content:
            return None, 0, "The publisher lets this text be read only on the PMC page"
        return None, 0, "PMC returned no body text for this article"
    combined = "\n\n".join(passages)
    if query:
        found = _select_passages(passages, query, max_chars)
        if not found:
            return None, len(combined), f"No passage of the full text names '{query}'"
        return found, len(combined), None
    return combined[:max_chars], len(combined), None


def _search_and_fetch(query, limit=5, sort="relevance"):
    """Combined search + summary + abstract fetch pipeline.

    Ranked by relevance; listings of an organisation's newest guidelines pass
    sort="date".
    """
    pmids = _pubmed_search(query, limit=limit, sort=sort)
    if not pmids:
        return []

    summaries = _pubmed_summaries(pmids)

    abstracts = _pubmed_abstracts(pmids)

    results = []
    for pmid in pmids:
        if pmid not in summaries:
            continue
        article = _build_article_result(pmid, summaries[pmid], abstracts.get(pmid, ""))
        results.append(article)
    return results


# ---------------------------------------------------------------------------
# ADA Tools
# ---------------------------------------------------------------------------


@register_tool("ADAStandardsTool")
class ADAStandardsTool(BaseTool):
    """
    American Diabetes Association (ADA) Standards of Care tools.

    Supports three operations:
    - list_sections: List all sections of the current ADA Standards of Care
    - search: Search ADA guidelines by topic via PubMed
    - get_section: Fetch content of a specific ADA Standards section via PMC
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments):
        try:
            op = self.operation
            if op == "list_sections":
                return self._list_sections(arguments)
            elif op == "search":
                return self._search(arguments)
            elif op == "get_section":
                return self._get_section(arguments)
            return {"status": "error", "error": f"Unknown operation: {op}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {e}"}

    def _list_sections(self, arguments):
        """List all sections of the current ADA Standards of Care via PubMed."""
        year = arguments.get("year", 2026)
        query = (
            f'"Standards of Care in Diabetes-{year}" AND '
            f'"American Diabetes Association"[Corporate Author]'
        )
        pmids = _pubmed_search(query, limit=25, sort="date")
        if not pmids:
            return []

        summaries = _pubmed_summaries(pmids)

        sections = []
        for pmid in pmids:
            if pmid not in summaries:
                continue
            s = summaries[pmid]
            title = s.get("title", "")
            articleids = s.get("articleids", [])
            pmc_ids = [a["value"] for a in articleids if a.get("idtype") == "pmc"]
            doi_ids = [a["value"] for a in articleids if a.get("idtype") == "doi"]

            # Extract section number from title like "9. Pharmacologic..."
            sec_match = re.match(r"(\d+)\.\s", title)
            section_number = int(sec_match.group(1)) if sec_match else None

            sections.append(
                {
                    "title": title,
                    "section_number": section_number,
                    "pmid": pmid,
                    "url": f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                    "pmc_url": (
                        f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_ids[0]}/"
                        if pmc_ids
                        else None
                    ),
                    "doi": doi_ids[0] if doi_ids else None,
                    "year": year,
                }
            )

        # Sort by section number (numbered sections first, then unnumbered)
        sections.sort(
            key=lambda x: (x["section_number"] is None, x["section_number"] or 0)
        )
        return sections

    def _search(self, arguments):
        """Search ADA guidelines by topic using PubMed."""
        query_text = arguments.get("query", "")
        limit = arguments.get("limit", 5)
        if not query_text:
            return {"status": "error", "error": "query parameter is required"}

        pubmed_query = (
            f'("American Diabetes Association"[Corporate Author]) AND ({query_text})'
        )
        return _search_and_fetch(pubmed_query, limit=limit)

    def _get_section(self, arguments):
        """Fetch content of a specific ADA Standards section via PMC."""
        pmid = arguments.get("pmid", "")
        if not pmid:
            return {"status": "error", "error": "pmid parameter is required"}

        pmid = str(pmid)

        # First get summary to find PMC ID
        summaries = _pubmed_summaries([pmid])
        if pmid not in summaries:
            return {"status": "error", "error": f"PMID {pmid} not found"}

        summary = summaries[pmid]
        articleids = summary.get("articleids", [])
        pmc_ids = [a["value"] for a in articleids if a.get("idtype") == "pmc"]

        # Fetch abstract
        abstracts = _pubmed_abstracts([pmid])
        abstract = abstracts.get(pmid, "")

        result = {
            "title": summary.get("title", ""),
            "pmid": pmid,
            "abstract": abstract,
            "journal": summary.get("source", ""),
            "publication_date": summary.get("pubdate", ""),
            "pmc_url": None,
            "full_text_snippet": None,
        }

        # Try to fetch full text from PMC if available
        if pmc_ids:
            pmc_id = pmc_ids[0]
            result["pmc_url"] = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/"
            _add_full_text(result, pmc_id, 5000, arguments.get("query"))

        return result


# ---------------------------------------------------------------------------
# AHA/ACC Tools
# ---------------------------------------------------------------------------


@register_tool("AHAACCGuidelineTool")
class AHAACCGuidelineTool(BaseTool):
    """
    American Heart Association (AHA) and American College of Cardiology (ACC)
    guideline tools. Uses PubMed to search and list clinical practice guidelines.

    Supports three operations:
    - search: Search AHA/ACC guidelines by topic
    - list_aha: List recent AHA guidelines
    - list_acc: List recent ACC guidelines
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments):
        try:
            op = self.operation
            if op == "search":
                return self._search(arguments)
            elif op == "list_aha":
                return self._list_org(arguments, "American Heart Association")
            elif op == "list_acc":
                return self._list_org(arguments, "American College of Cardiology")
            elif op == "get_guideline":
                return self._get_guideline(arguments)
            return {"status": "error", "error": f"Unknown operation: {op}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {e}"}

    def _search(self, arguments):
        """Search AHA/ACC guidelines by topic."""
        query_text = arguments.get("query", "")
        limit = arguments.get("limit", 5)
        year_from = arguments.get("year_from")

        if not query_text:
            return {"status": "error", "error": "query parameter is required"}

        date_filter = ""
        if year_from:
            date_filter = (
                f' AND ("{year_from}"[Date - Publication] : "3000"[Date - Publication])'
            )

        # Many recent AHA/ACC joint-committee guidelines (e.g. the 2024 HCM
        # guideline, PMID 38718139) carry no Corporate Author field at all --
        # confirmed live via PubMed E-utilities -- only named individual
        # authors, with the sponsoring societies appearing solely in the
        # title ("... A Report of the American Heart Association/American
        # College of Cardiology Joint Committee..."). Also match on title
        # text so the Corporate Author-only filter doesn't silently exclude
        # current guidelines that follow this newer authorship convention.
        pubmed_query = (
            f'(("American Heart Association"[Corporate Author] OR '
            f'"American College of Cardiology"[Corporate Author] OR '
            f'"American Heart Association"[Title] OR '
            f'"American College of Cardiology"[Title]) AND '
            f'("guideline"[Title] OR "practice guideline"[Publication Type])) '
            f"AND ({query_text}){date_filter}"
        )
        return _search_and_fetch(pubmed_query, limit=limit)

    def _get_guideline(self, arguments):
        """Fetch full text of an AHA/ACC guideline from PMC by PMID."""
        pmid = str(arguments.get("pmid", ""))
        if not pmid:
            return {"status": "error", "error": "pmid parameter is required"}

        summaries = _pubmed_summaries([pmid])
        if pmid not in summaries:
            return {"status": "error", "error": f"PMID {pmid} not found in PubMed"}

        summary = summaries[pmid]
        articleids = summary.get("articleids", [])
        pmc_ids = [a["value"] for a in articleids if a.get("idtype") == "pmc"]

        abstracts = _pubmed_abstracts([pmid])

        result = {
            "title": summary.get("title", ""),
            "pmid": pmid,
            "abstract": abstracts.get(pmid, ""),
            "journal": summary.get("source", ""),
            "publication_date": summary.get("pubdate", ""),
            "pmc_url": None,
            "full_text_snippet": None,
            "is_open_access": bool(pmc_ids),
        }

        if pmc_ids:
            pmc_id = pmc_ids[0]
            result["pmc_url"] = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/"
            _add_full_text(result, pmc_id, 6000, arguments.get("query"))

        return result

    def _list_org(self, arguments, org_name):
        """List recent guidelines from a specific organization."""
        limit = arguments.get("limit", 10)
        year_from = arguments.get("year_from")

        date_filter = ""
        if year_from:
            date_filter = (
                f' AND ("{year_from}"[Date - Publication] : "3000"[Date - Publication])'
            )

        pubmed_query = (
            f'"{org_name}"[Corporate Author] AND '
            f'("guideline"[Title] OR "practice guideline"[Publication Type])'
            f"{date_filter}"
        )
        return _search_and_fetch(pubmed_query, limit=limit, sort="date")


# ---------------------------------------------------------------------------
# NCCN Tools
# ---------------------------------------------------------------------------

_NCCN_BASE = "https://www.nccn.org"
_NCCN_GUIDELINES_URL = (
    f"{_NCCN_BASE}/patientresources/patient-resources/guidelines-for-patients"
)


@register_tool("NCCNGuidelineTool")
class NCCNGuidelineTool(BaseTool):
    """
    National Comprehensive Cancer Network (NCCN) guideline tools.

    Supports three operations:
    - list_patient: List NCCN Guidelines for Patients (free, scraped from nccn.org)
    - search: Search NCCN content via PubMed (JNCCN journal articles)
    - get_patient: Get content from a specific NCCN patient guideline page
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get("operation", "search")
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": _UA})

    def run(self, arguments):
        try:
            op = self.operation
            if op == "list_patient":
                return self._list_patient_guidelines(arguments)
            elif op == "search":
                return self._search(arguments)
            elif op == "get_patient":
                return self._get_patient_guideline(arguments)
            return {"status": "error", "error": f"Unknown operation: {op}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"Request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {e}"}

    def _list_patient_guidelines(self, arguments):
        """List all NCCN Guidelines for Patients from nccn.org."""
        time.sleep(1)  # Respectful delay
        resp = self.session.get(_NCCN_GUIDELINES_URL, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.content, "html.parser")

        # Category mapping: anchor name -> display category
        category_map = {
            "category_1": "Treatment by Cancer Type",
            "category_2": "Detection, Prevention, and Risk Reduction",
            "category_3": "Supportive Care",
            "category_4": "Specific Populations",
        }

        # Build ordered list of (position, category_name) from <a name="category_N">
        # and (position, guideline_link) for each guideline link
        html_text = str(soup)
        category_positions = []
        for anchor_name, cat_label in category_map.items():
            # Find <a name="category_N"> in the HTML
            pattern = f'name="{anchor_name}"'
            idx = html_text.find(pattern)
            if idx >= 0:
                category_positions.append((idx, cat_label))
        category_positions.sort()

        guidelines = []
        seen_urls = set()

        for link in soup.find_all("a", href=True):
            href = link["href"]
            text = link.get_text(strip=True)

            # Only include links to individual guideline pages
            if "patientGuidelineId" not in href:
                continue
            if not text or len(text) < 3:
                continue

            full_url = _NCCN_BASE + href if href.startswith("/") else href
            if full_url in seen_urls:
                continue
            seen_urls.add(full_url)

            # Determine category by finding which category anchor precedes this link
            link_str = str(link)
            link_pos = html_text.find(link_str)
            current_category = "Treatment by Cancer Type"
            for cat_pos, cat_label in category_positions:
                if cat_pos < link_pos:
                    current_category = cat_label
                else:
                    break

            guidelines.append(
                {
                    "cancer_type": text,
                    "url": full_url,
                    "category": current_category,
                }
            )

        return guidelines

    def _search(self, arguments):
        """Search NCCN content via PubMed."""
        query_text = arguments.get("query", "")
        limit = arguments.get("limit", 5)
        if not query_text:
            return {"status": "error", "error": "query parameter is required"}

        pubmed_query = (
            f'("National Comprehensive Cancer Network"[Corporate Author] '
            f"OR NCCN[Title]) AND ({query_text})"
        )
        return _search_and_fetch(pubmed_query, limit=limit)

    def _get_patient_guideline(self, arguments):
        """Get content from a specific NCCN patient guideline — scrapes detail page
        and extracts text directly from the PDF using pdfplumber."""
        url = arguments.get("url", "")
        if not url:
            return {"status": "error", "error": "url parameter is required"}
        if "nccn.org" not in url:
            return {"status": "error", "error": "URL must be an nccn.org URL"}

        # Rewrite old-style content/english URLs to the current patientresources path
        if "patientGuidelineId" not in url and "patientresources" not in url:
            return {
                "status": "error",
                "error": "URL should come from NCCN_list_patient_guidelines",
            }

        time.sleep(1)
        resp = self.session.get(url, timeout=30)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.content, "html.parser")

        # Extract title from h2
        cancer_type = ""
        for h2 in soup.find_all("h2"):
            text = h2.get_text(strip=True)
            if text and len(text) > 2:
                cancer_type = text
                break

        # Collect PDF links
        pdf_links = []
        seen_pdfs = set()
        for a in soup.find_all("a", href=True):
            href = a["href"]
            if ".pdf" not in href.lower():
                continue
            full_pdf_url = _NCCN_BASE + href if href.startswith("/") else href
            if full_pdf_url in seen_pdfs:
                continue
            seen_pdfs.add(full_pdf_url)
            label = a.get_text(strip=True) or cancer_type
            pdf_links.append({"label": label, "url": full_pdf_url})

        # Extract version info
        version = ""
        for elem in soup.find_all(string=re.compile(r"\b20\d{2}\b")):
            candidate = elem.strip()
            if re.search(r"\b20\d{2}\b", candidate) and len(candidate) < 60:
                version = candidate
                break

        result = {
            "title": cancer_type or "NCCN Guidelines for Patients",
            "url": url,
            "cancer_type": cancer_type,
            "version": version,
            "pdf_url": pdf_links[0]["url"] if pdf_links else None,
            "pdf_downloads": pdf_links,
            "source": "NCCN Guidelines for Patients",
            "content": None,
        }

        # Download the primary PDF and extract text from first 8 pages
        primary_pdf = pdf_links[0]["url"] if pdf_links else None
        if primary_pdf:
            # Outside the try: a missing library must not read as "no content".
            import pdfplumber

            try:
                time.sleep(0.5)
                pdf_resp = self.session.get(primary_pdf, timeout=30)
                if (
                    pdf_resp.status_code == 200
                    and "pdf" in pdf_resp.headers.get("Content-Type", "").lower()
                ):
                    with pdfplumber.open(io.BytesIO(pdf_resp.content)) as pdf:
                        pages_text = []
                        for page in pdf.pages[:8]:
                            text = page.extract_text()
                            if text and len(text.strip()) > 50:
                                pages_text.append(text.strip())
                    if pages_text:
                        result["content"] = "\n\n---\n\n".join(pages_text)[:6000]
            except Exception:
                pass  # content remains None; pdf_url still returned

        return result


# ---------------------------------------------------------------------------
# IDSA Tools
# ---------------------------------------------------------------------------

# Guidelines naming the society as author or in the title; letters about them,
# surveys and newsletters are not guidelines.
_IDSA_SCOPE = (
    '("Infectious Diseases Society of America"[Corporate Author] OR '
    '"Infectious Diseases Society of America"[Title] OR "IDSA"[Title]) AND '
    '("practice guideline"[Publication Type] OR "guideline"[Publication Type] OR '
    '"guideline"[Title] OR "guidelines"[Title] OR "guidance"[Title]) NOT '
    '("letter"[Publication Type] OR "comment"[Publication Type] OR '
    '"editorial"[Publication Type] OR "news"[Publication Type])'
)
_IDSA_PAGE = re.compile(
    r"^https://(?:www\.)?idsociety\.org/practice-guideline/[\w\-/]+$", re.I
)


@register_tool("IDSAGuidelineTool")
class IDSAGuidelineTool(BaseTool):
    """
    Infectious Diseases Society of America (IDSA) practice guidelines, alone or
    with other societies: search through PubMed, read through PMC or the
    guideline page on idsociety.org.
    """

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments):
        try:
            if self.operation == "search":
                return self._search(arguments)
            if self.operation == "get_guideline":
                return self._get_guideline(arguments)
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"IDSA request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {e}"}

    def _search(self, arguments):
        query = str(arguments.get("query") or "").strip()
        if not query:
            return {"status": "error", "error": "query parameter is required"}
        limit = max(1, min(int(arguments.get("limit") or 5), 15))
        year_from = arguments.get("year_from")
        term = f"({_IDSA_SCOPE}) AND ({query})"
        if year_from:
            term += f' AND ("{int(year_from)}"[Date - Publication] : "3000"[Date - Publication])'
        out = {
            "source": "Infectious Diseases Society of America (IDSA), via PubMed",
            "jurisdiction": "United States",
            "query": query,
            "guidelines": _search_and_fetch(term, limit=limit),
        }
        if not out["guidelines"]:
            out["note"] = (
                "No IDSA guideline in PubMed holds all of these words in its title, "
                "abstract or index terms. Search again with the infection or the "
                "medicine alone."
            )
        return out

    def _get_guideline(self, arguments):
        pmid = str(arguments.get("pmid") or "").strip()
        url = str(arguments.get("url") or "").strip()
        query = str(arguments.get("query") or "").strip()
        if url:
            return self._get_page(url, query)
        if not pmid.isdigit():
            return {
                "status": "error",
                "error": "Provide 'pmid' (from IDSA_search_guidelines) or the 'url' of a guideline page on idsociety.org",
            }
        if not _pubmed_search(f"{pmid}[PMID] AND ({_IDSA_SCOPE})", limit=1):
            return {
                "status": "error",
                "error": f"PMID {pmid} is not an IDSA guideline; take one from IDSA_search_guidelines",
            }
        summary = _pubmed_summaries([pmid]).get(pmid)
        if not summary:
            return {"status": "error", "error": f"PMID {pmid} not found in PubMed"}
        article = _build_article_result(pmid, summary)
        result = {
            "source": "Infectious Diseases Society of America (IDSA)",
            "jurisdiction": "United States",
            "title": article["title"],
            "pmid": pmid,
            "abstract": _pubmed_abstracts([pmid]).get(pmid, ""),
            "journal": article["journal"],
            "publication_date": article["publication_date"],
            "url": article["url"],
            "pmc_url": article["pmc_url"],
            "is_open_access": bool(article["pmc_url"]),
            "full_text_snippet": None,
        }
        if article["pmc_url"]:
            pmc_id = article["pmc_url"].rstrip("/").rsplit("/", 1)[-1]
            _add_full_text(result, pmc_id, 6000, query)
        return result

    def _get_page(self, url, query):
        if not _IDSA_PAGE.match(url):
            return {
                "status": "error",
                "error": "url must be a page under https://www.idsociety.org/practice-guideline/",
            }
        resp = requests.get(url, headers={"User-Agent": _UA}, timeout=25)
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        page = soup.find("article")
        if not _IDSA_PAGE.match(resp.url) or page is None:
            return {
                "status": "error",
                "error": f"{url} did not return a guideline page (it led to {resp.url})",
            }
        published = re.search(
            r"Published\s+([A-Z][a-z]+ \d{1,2}, \d{4})", soup.get_text(" ", strip=True)
        )
        for tag in page(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        for sup in page("sup"):
            if sup.get_text(strip=True)[:1].isdigit():
                sup.insert(0, "^")  # 10^9/L, not 109/L
        for br in page("br"):
            br.replace_with(" ")
        passages = []
        for el in page.find_all(["h1", "h2", "h3", "h4", "p", "li", "tr"]):
            if el.name != "tr" and el.find_parent("tr"):
                continue
            if el.name == "tr":
                text = " | ".join(c.get_text(" ", strip=True) for c in el(["th", "td"]))
            elif el.find(["p", "li"]):
                continue
            else:
                text = el.get_text()
            text = " ".join(text.split())
            if len(text) >= 40:
                passages.append(text)
        total = len("\n\n".join(passages))
        if query:
            snippet = _select_passages(passages, query, 6000)
        else:
            snippet = "\n\n".join(passages)[:6000]
        result = {
            "source": "Infectious Diseases Society of America (IDSA)",
            "jurisdiction": "United States",
            "title": soup.title.get_text(strip=True) if soup.title else url,
            "publication_date": published.group(1) if published else None,
            "url": url,
            "full_text_snippet": snippet or None,
            "full_text_chars": len(snippet),
            "full_text_total_chars": total,
            "full_text_truncated": bool(snippet) and total > len(snippet),
        }
        if not passages:
            result["full_text_error"] = "The page holds no readable text"
        elif not snippet:
            result["full_text_error"] = f"No passage of the page names '{query}'"
        if passages and not page.find("table") and "Table" in page.get_text():
            result["note"] = (
                "The tables of this guideline (dosing among them) are not in the "
                "page's text; open url or its PDF for them."
            )
        return result
