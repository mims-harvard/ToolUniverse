"""
Clinical Society Guideline Tools (ADA, AHA/ACC, NCCN, IDSA).

Provides PubMed-based searches for clinical practice guidelines from
the American Diabetes Association (ADA), American Heart Association (AHA),
American College of Cardiology (ACC), and National Comprehensive Cancer
Network (NCCN).  Also provides web scraping for NCCN patient guidelines.
"""

import io
import json
import re
import time
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup

from .base_tool import BaseTool
from .credentials import get_credential
from .http_utils import redact_url_secrets
from .jats_text import article_passages, render, search_words, select
from .ncbi_eutils_tool import wait_for_ncbi
from .tool_registry import register_tool

# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------

_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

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


def _ncbi_error(content):
    """The error inside an NCBI answer that came with status 200, or None."""
    text = content[:4000].decode("utf-8", "replace").strip()
    if text.startswith("{"):
        data = json.loads(content)
        return data.get("error") or data.get("esearchresult", {}).get("ERROR")
    found = re.search(r'<error[^>]*>([^<]+)|<Reply error="([^"]+)', text, re.I)
    if found:
        return (found[1] or found[2]).strip()
    if not text.startswith("<") or re.search(r"<html\b", text, re.I):
        return "an answer that is not XML"
    return None


def _ncbi_get(endpoint, params, timeout):
    """GET from E-utilities; an error inside a 200 answer is raised as well.

    NCBI refuses requests under load, so a refused one is repeated twice."""
    for wait in (2, 4, None):
        try:
            wait_for_ncbi(params.get("api_key"))
            resp = requests.get(
                f"{EUTILS_BASE}/{endpoint}", params=params, timeout=timeout
            )
            resp.raise_for_status()
            error = _ncbi_error(resp.content)
            if error:
                raise requests.exceptions.RequestException(f"NCBI answered: {error}")
            return resp
        except requests.exceptions.RequestException as exc:
            status = getattr(exc.response, "status_code", None)
            final = status is not None and 400 <= status < 500 and status != 429
            if wait is None or final or isinstance(exc, requests.exceptions.Timeout):
                raise
        time.sleep(wait)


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
    resp = _ncbi_get("esearch.fcgi", params, timeout=20)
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
    resp = _ncbi_get("esummary.fcgi", params, timeout=20)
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
    resp = _ncbi_get("efetch.fcgi", params, timeout=30)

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


_WITHHELD = "The publisher does not let programs fetch this full text; it can be read at pmc_url"


def _pmc_full_text(pmc_id, max_chars, query=None):
    """Fetch an open-access full text from PMC.

    Returns (snippet, total_chars, error, more). The snippet is cut to max_chars,
    or with ``query`` holds the passages about it, and ``more`` is the number of
    further ones; the caller discloses the cut, so that a text which simply ends
    is not confused with one that was shortened, and a failed fetch is not
    confused with an article that has no full text.
    """
    params = _eutils_params(
        {"db": "pmc", "id": str(pmc_id).removeprefix("PMC"), "retmode": "xml"}
    )
    try:
        content = _ncbi_get("efetch.fcgi", params, timeout=60).content
        articles = [
            e
            for e in ET.fromstring(content).iter("article")
            if e.find("front") is not None
        ]
    except Exception as exc:  # network, time-out, or an error as the answer
        return None, 0, f"PMC full text could not be fetched: {redact_url_secrets(str(exc))}", 0
    passages = article_passages(articles[0]) if articles else []
    if not passages:
        if b"does not allow downloading" in content:
            return None, 0, _WITHHELD, 0
        return None, 0, "PMC returned no body text for this article", 0
    text = render(passages)
    if not query:
        return text[:max_chars], len(text), None, 0
    if not search_words(query):
        error = f"'{query}' holds only common words; name the drug, disease or test"
        return None, len(text), error, 0
    found, more = select(passages, query, max_chars)
    if not found:
        return None, len(text), f"No passage of the full text holds '{query}'", 0
    return found, len(text), None, more


def _add_full_text(result, pmc_id, max_chars, query=None):
    """Add the PMC full text, or its passages about ``query``, to a result."""
    snippet, total, error, more = _pmc_full_text(pmc_id, max_chars, query)
    result["full_text_snippet"] = snippet
    result["full_text_chars"] = len(snippet) if snippet else 0
    result["full_text_total_chars"] = total
    result["full_text_truncated"] = bool(snippet) and total > len(snippet)
    if query and snippet:
        result["full_text_more_matches"] = more
    if error:
        result["full_text_error"] = error


def _note_other_society(result, summary, society, names, journals):
    """Say so when nothing in the PubMed record ties the article to the society."""
    record = " ".join(
        [summary.get("title", ""), result.get("abstract") or ""]
        + [a.get("name", "") for a in summary.get("authors", []) if a.get("name")]
    )
    if re.search(names, record) or re.match(journals, summary.get("source", "")):
        return
    result["note"] = (
        f"Neither title, authors, abstract nor journal of this article name the "
        f"{society}: it is probably not one of its guidelines."
    )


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
            return {"status": "error", "error": f"Request failed: {redact_url_secrets(str(e))}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {redact_url_secrets(str(e))}"}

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
        _note_other_society(
            result,
            summary,
            "American Diabetes Association",
            r"American Diabetes Association|\bADA\b",
            r"Diabetes Care|Diabetes$|Clin Diabetes|Diabetes Spectr",
        )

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
            return {"status": "error", "error": f"Request failed: {redact_url_secrets(str(e))}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {redact_url_secrets(str(e))}"}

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
            if result.get("full_text_error") == _WITHHELD:
                result["is_open_access"] = False
        _note_other_society(
            result,
            summary,
            "AHA or ACC",
            r"American (?:Heart|Stroke) Association|American College of Cardiology"
            r"|\b(?:AHA|ACC|ACCF|ASA)\b",
            r"Circulation|Circ |Hypertension$|Stroke|J Am Coll Cardiol|JACC"
            r"|J Am Heart Assoc|Arterioscler Thromb",
        )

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
            return {"status": "error", "error": f"Request failed: {redact_url_secrets(str(e))}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {redact_url_secrets(str(e))}"}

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

# Every record that names the society; _is_idsa_guideline picks its guidelines.
_IDSA_SCOPE = (
    '"Infectious Diseases Society of America"[Corporate Author] OR '
    '"Infectious Diseases Society of America"[Title] OR "IDSA"[Title]'
)
# PubMed's publication type and group author are missing on many of the
# society's own guidelines (all its guidance on resistant Gram-negative
# infections, vancomycin monitoring 2020), so the wording of the title counts
# too: "... guideline by <societies>" and "<societies> guideline on ...".
_IDSA = r"(?i:Infectious Diseases? Society of America|\bIDSA\b)"
_GUIDELINE = r"\b(?:guidelines?|guidance|guide|recommendations?|consensus (?:statement|review))\b"
_DOCUMENT = r"(?:guidelines?|guidance|update|recommendations|statement)"
_OPENS_AS_IDSA = re.compile(
    rf"^(?:Executive Summary: )?(?:\d{{4}} )?Clinical Practice Guidelines?(?: Update)? by "
    rf"(?:the )?[^:.]*?{_IDSA}",
    re.I,
)
_BY_IDSA = re.compile(
    rf"(?:\b(?i:{_DOCUMENT}|review)(?: \w+)?[:,]? (?i:by|of|from) (?i:the )?[^:.]*?{_IDSA})"
    rf"|(?:(?:^|[:.] )(?i:(?:an? |the )?(?:(?:new|joint|official) )?)(?:\d{{4}} )?"
    rf"[^:.]*?{_IDSA}(?: \([^)]*\))*(?:['’]s)?[^:.]{{0,80}}?"
    rf"\b(?i:guidelines?|guidance|recommendations?|consensus statement)\b)"
)
# Papers about a guideline rather than the guideline.
_ABOUT = re.compile(
    r"\b(?:adheren|complian|non-?complian|concordan|accordance|according to|"
    r"validat|evaluat\w+ (?:of|the)\b|evaluating evidence|impact|compar|assess|"
    r"analy|audit|quality|strength|perspective|comment|insights?|highlight|"
    r"key (?:points|recommendations)|current insights|critical appraisal|"
    r"applied|application|apply|based on|support for|survey|cost|influence|"
    r"summary of (?:idsa|recommendations)|(?<!consensus )review of|review and|look at|focus on|"
    r"new in|what is new|since the|lights and shadows|lessons|rethinking|"
    r"cautionary|attorney|danger|politic|did not endorse|position|clarif|"
    r"endorsed by|local|examin|algorithm|llms?|language models?|exercise|"
    r"correction|corrigendum|erratum|withdrawn|reply|preface|deviat|"
    r"usefulness|outcomes?|decade after|editorial|issues? (?:guidelines|management)|"
    r"tailor|aligned|implementation of|made \d|policy|workforce|white paper|trials|"
    r"research agenda|online resource|study|introduction to the)|\?\s*$",
    re.I,
)
# The same for records that PubMed files as guidelines: "The new ... guideline",
# "Microbial resistance and the IDSA guidelines", "... Guideline Update Summary".
_COMMENTARY = re.compile(
    rf"\bnew (?:\S+ ){{0,2}}guidelines?\b|\bguideline (?:update )?summary\b"
    rf"|\b(?:reply|comment(?:ary)?|response|letter) (?:to|on)\b|\beditorial\b"
    rf"|^(?:(?!society|association|college|academy|centers)[^:.])*"
    rf"\b(?:and|in) the (?:\d{{4}} )?(?:update of the )?[^:.]{{0,12}}{_IDSA}[^:.]*guidelines?\b",
    re.I,
)
_IDSA_JOURNALS = frozenset(["Clin Infect Dis", "J Infect Dis"])
_NO_GUIDELINE_TYPES = frozenset(
    ["Letter", "Comment", "Editorial", "News", "Newspaper Article"]
    + ["Published Erratum", "Retracted Publication", "Retraction of Publication"]
)


def _is_idsa_guideline(summary):
    """Whether a PubMed record is a guideline of the IDSA, alone or with others."""
    title = summary.get("title", "")
    source = summary.get("source")
    types = set(summary.get("pubtype", []))
    typed = bool(types & {"Guideline", "Practice Guideline"})
    people = [
        a for a in summary.get("authors", []) if a.get("authtype") != "CollectiveName"
    ]
    author = any(
        re.search(_IDSA, a.get("name", ""))
        for a in summary.get("authors", [])
        if a.get("authtype") == "CollectiveName"
    )
    named = bool(re.search(_IDSA, title))
    if types & _NO_GUIDELINE_TYPES or _COMMENTARY.search(title):
        return False
    # Guidelines are written by panels: one or two people, without the society
    # as an author, write about them. A group author alone is not enough either
    # when another journal prints the paper.
    own_journal = source in _IDSA_JOURNALS
    if 1 <= len(people) <= 2 and not (
        (author and named) or (own_journal and (typed or author))
    ):
        return False
    if source == "Am Fam Physician" and (
        not typed or re.search(r"guideline(?:s| update) from", title, re.I)
    ):
        return False  # its own short summaries
    if typed:
        return author or named
    if not re.search(_GUIDELINE, title, re.I) or not (named or own_journal):
        return False
    if _OPENS_AS_IDSA.search(title):
        return True  # whatever its topic is called
    if _ABOUT.search(title):
        return False
    return author or bool(_BY_IDSA.search(title))


# idsociety.org forbids copying and text mining, so its pages are never
# requested: only the link is given, with title and date where they are known.
_IDSA_PAGE = re.compile(
    r"^https?://(?:www\.)?idsociety\.org/practice-guideline/([\w\-/]+)$", re.I
)
_NOT_READ = (
    "No text: idsociety.org does not allow programs to copy its pages. Open url in a "
    "browser."
)
# Documents that stand on the society's site and not, in this form, in PubMed,
# each with the words of a query it is about.
_IDSA_SITE_ONLY = {
    r"covid|sars-cov": {
        "title": "IDSA Guidelines on the Treatment and Management of Patients with COVID-19",
        "publication_date": "September 23, 2026",
        "url": "https://www.idsociety.org/practice-guideline/covid-19-guideline-treatment-and-management/",
    }
}


_SMALL_WORDS = frozenset("a an and by for from in of on or the to with".split())


@register_tool("IDSAGuidelineTool")
class IDSAGuidelineTool(BaseTool):
    """
    Infectious Diseases Society of America (IDSA) practice guidelines, alone or
    with other societies: search through PubMed, read through PMC.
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
            return {"status": "error", "error": f"IDSA request failed: {redact_url_secrets(str(e))}"}
        except Exception as e:
            return {"status": "error", "error": f"Error: {redact_url_secrets(str(e))}"}

    def _search(self, arguments):
        query = str(arguments.get("query") or "").strip()
        if not query:
            return {"status": "error", "error": "query parameter is required"}
        limit = max(1, min(int(arguments.get("limit") or 5), 15))
        year_from = arguments.get("year_from")
        since = ""
        if year_from:
            since = f' AND ("{int(year_from)}"[Date - Publication] : "3000"[Date - Publication])'
        # Title and abstract first: PubMed also finds a word in the authors'
        # disclosures and the funding. Everything else fills up the list.
        terms = [query]
        if not re.search(r'["\[\]()]|\b(?:AND|OR|NOT)\b', query):
            words = [w for w in query.split() if w.lower() not in _SMALL_WORDS]
            if words:
                terms.insert(0, " AND ".join(f"{w}[Title/Abstract]" for w in words))
        found, own, summaries = [], [], {}
        for term in terms:
            # Fewer than 800 records name the society; most are papers about its
            # guidelines, so many are read to fill the list with guidelines.
            hits = _pubmed_search(
                f"({_IDSA_SCOPE}) AND ({term}){since}", limit=200, sort="relevance"
            )
            new = [p for p in hits if p not in summaries]
            summaries.update(_pubmed_summaries(new))
            found += new
            own += [p for p in new if _is_idsa_guideline(summaries.get(p, {}))]
            if len(own) >= limit:
                break
        own = own[:limit]
        abstracts = _pubmed_abstracts(own) if own else {}
        out = {
            "source": "Infectious Diseases Society of America (IDSA), via PubMed",
            "jurisdiction": "United States",
            "query": query,
            "guidelines": [
                _build_article_result(p, summaries[p], abstracts.get(p, ""))
                for p in own
            ],
        }
        on_site = [
            {**page, "note": _NOT_READ}
            for topic, page in _IDSA_SITE_ONLY.items()
            if re.search(topic, query, re.I)
        ]
        if on_site:
            out["on_society_site"] = on_site
        if not own:
            out["note"] = (
                "No IDSA guideline in PubMed holds all of these words in its title, "
                "abstract or index terms. Search again with the infection or the "
                "medicine alone."
            )
            if found:
                out["note"] += (
                    f" {len(found)} other papers name the society and hold the words."
                )
        return out

    def _get_guideline(self, arguments):
        pmid = str(arguments.get("pmid") or "").strip()
        url = str(arguments.get("url") or "").strip()
        query = str(arguments.get("query") or "").strip()
        if url:
            return self._link(url)
        if not pmid.isdigit():
            return {
                "status": "error",
                "error": "Provide 'pmid' (from IDSA_search_guidelines)",
            }
        summary = _pubmed_summaries([pmid]).get(pmid)
        if not summary:
            return {"status": "error", "error": f"PMID {pmid} not found in PubMed"}
        if not _is_idsa_guideline(summary):
            return {
                "status": "error",
                "error": f"PMID {pmid} is not an IDSA guideline by its title, authors and publication type in PubMed; take one from IDSA_search_guidelines",
            }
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
            if result.get("full_text_error") == _WITHHELD:
                result["is_open_access"] = False
        else:
            result["full_text_error"] = (
                "The full text is not in PubMed Central; the record at url links to the journal."
            )
        return result

    @staticmethod
    def _link(url):
        """What can be said about a page of the society's site without reading it."""
        page = _IDSA_PAGE.match(url)
        if not page:
            return {
                "status": "error",
                "error": "url must be a page under https://www.idsociety.org/practice-guideline/; for articles give 'pmid'",
            }
        slug = page.group(1).strip("/").lower()
        known = next(
            (p for p in _IDSA_SITE_ONLY.values() if f"/{slug}/" in p["url"]), {}
        )
        topic = slug.split("/")[0].replace("-", " ")
        return {
            "source": "Infectious Diseases Society of America (IDSA)",
            "jurisdiction": "United States",
            "title": known.get("title"),
            "publication_date": known.get("publication_date"),
            "url": url,
            "is_open_access": False,
            "full_text_snippet": None,
            "full_text_error": _NOT_READ,
            "note": (
                "Most IDSA guidelines are in PubMed too: find the article with "
                f"IDSA_search_guidelines (this page's topic: '{topic}') and read it "
                "by its pmid."
            ),
        }
