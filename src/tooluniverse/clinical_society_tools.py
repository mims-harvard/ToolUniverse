"""
Clinical Society Guideline Tools (ADA, AHA/ACC, NCCN).

Provides PubMed-based searches for clinical practice guidelines from
the American Diabetes Association (ADA), American Heart Association (AHA),
American College of Cardiology (ACC), and National Comprehensive Cancer
Network (NCCN).  Also provides web scraping for NCCN patient guidelines.
"""

import io
import re
import time
import xml.etree.ElementTree as ET

try:
    import pdfplumber
except ImportError:
    pdfplumber = None
import requests
from bs4 import BeautifulSoup

from .base_tool import BaseTool
from .credentials import get_credential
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


def _rate_limit():
    """Respect NCBI rate limit (3 requests/sec without key, 10 with key)."""
    if get_credential("NCBI_API_KEY"):
        time.sleep(0.15)
    else:
        time.sleep(0.4)


def _eutils_get(url, params=None, timeout=25, retries=3):
    """GET with polite rate limiting and exponential backoff on NCBI HTTP 429 / 5xx."""
    last_resp = None
    for attempt in range(retries + 1):
        _rate_limit()
        resp = requests.get(url, params=params, timeout=timeout)
        last_resp = resp
        if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
            time.sleep(0.8 * (2 ** attempt))
            continue
        resp.raise_for_status()
        return resp
    last_resp.raise_for_status()
    return last_resp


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
    resp = _eutils_get(f"{EUTILS_BASE}/esearch.fcgi", params=params, timeout=20)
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
    resp = _eutils_get(f"{EUTILS_BASE}/esummary.fcgi", params=params, timeout=20)
    data = resp.json()
    result = data.get("result", {})
    # Remove the 'uids' key if present
    result.pop("uids", None)
    return result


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
    resp = _eutils_get(f"{EUTILS_BASE}/efetch.fcgi", params=params, timeout=30)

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



def _fetch_pmc_passages(pmc_id, query=None, max_chars=6000, header=None):
    """Fetch open-access full-text passages from PMC (BioC JSON with efetch XML fallback).

    When ``query`` is given, scores all non-reference passages by keyword overlap
    (prioritizing recommendations/dosing tables) instead of returning only the
    introductory pages.
    """
    passages = []
    # 1. Try PMC OA BioC JSON
    try:
        ft_url = (
            f"https://www.ncbi.nlm.nih.gov/research/bionlp/RESTful/"
            f"pmcoa.cgi/BioC_json/{pmc_id}/unicode"
        )
        ft_resp = requests.get(ft_url, timeout=30)
        if ft_resp.status_code == 200:
            ft_data = ft_resp.json()
            for doc in ft_data.get("documents", []):
                for passage in doc.get("passages", []):
                    text = (passage.get("text") or "").strip()
                    section = passage.get("infons", {}).get("section_type", "")
                    ptype = passage.get("infons", {}).get("type", "")
                    if text and ptype != "ref" and section not in ("REF", "COMP_INT"):
                        passages.append(text)
    except Exception:
        pass

    # 2. Fallback to NCBI efetch PMC XML when BioC JSON is absent
    if not passages:
        try:
            _rate_limit()
            xml_resp = requests.get(
                f"{EUTILS_BASE}/efetch.fcgi",
                params=_eutils_params({"db": "pmc", "id": str(pmc_id).replace("PMC", ""), "retmode": "xml"}),
                timeout=30,
            )
            if xml_resp.status_code == 200 and xml_resp.content:
                root = ET.fromstring(xml_resp.content)
                for elem in root.findall(".//body//p") + root.findall(".//body//table-wrap"):
                    txt = " ".join(ET.tostring(elem, encoding="unicode", method="text").split())
                    if len(txt) >= 35:
                        passages.append(txt)
        except Exception:
            pass

    if not passages:
        return None

    tag = header or ""
    budget = max(500, max_chars)

    def _tag_chunks(items):
        out_chunks, used = [], 0
        for p in items:
            seg = p[:850] + ("..." if len(p) > 850 else "")
            blk = f"{tag} {seg}".strip() if tag else seg
            if used + len(blk) + 2 > budget:
                if not out_chunks:
                    out_chunks.append(blk[:budget])
                break
            out_chunks.append(blk)
            used += len(blk) + 2
        return "\n\n".join(out_chunks)

    if query and str(query).strip():
        import math
        stop = {"for", "the", "and", "with", "in", "of", "to", "a", "an", "or", "on", "is", "are", "use", "using"}
        q_tokens = [t for t in re.findall(r"[a-z0-9]+", str(query).lower()) if len(t) >= 2 and t not in stop]
        if q_tokens:
            n_p = max(1, len(passages))
            lows = [p.lower() for p in passages]
            idfs = [math.log((n_p + 1.0) / (sum(1 for text_low in lows if t in text_low) + 1.0)) + 0.5 for t in q_tokens]
            scored = []
            for idx, (p, low) in enumerate(zip(passages, lows)):
                m_idfs = [idf for t, idf in zip(q_tokens, idfs) if t in low]
                if m_idfs:
                    bonus = 0.6 if re.search(r"\b(?:recommend|class\s+[i12]|mg|dose|dosing|target|trough|auc|monitor)\b", low) else 0.0
                    scored.append((sum(m_idfs) + 0.5 * len(m_idfs) + bonus, -idx, p))
            if scored:
                scored.sort(reverse=True)
                return _tag_chunks([p for _, _, p in scored])

    return _tag_chunks(passages)


_PUBMED_FILLER_WORDS = frozenset(
    {
        "a", "an", "and", "or", "of", "the", "in", "on", "for", "to", "with",
        "by", "at", "as", "from", "is", "are", "was", "were", "be",
        "guideline", "guidelines", "guidance", "recommendation", "recommendations",
        "clinical", "practice", "consensus", "statement", "treatment", "therapy",
        "management", "approach", "strategy", "options", "option", "choice",
        "selection", "decisions", "decision", "empirical", "empiric", "initial",
        "first", "line", "duration", "timing", "coverage", "monotherapy",
        "combination", "regimen", "regimens", "dosing", "dose", "dosage",
        "protocol", "evidence", "review", "update", "patient", "patients",
        "adult", "adults", "use", "using", "vs", "versus",
    }
)


def _reduced_query_candidates(query_text, max_candidates=3):
    """Build progressively shorter PubMed fallback queries when a long AND-query returns 0 hits.

    Strips generic meta/filler words (e.g. 'guidelines', 'empirical', 'treatment',
    'duration') and tries progressively shorter leading content-token prefixes down
    to a minimum of 2 tokens so unrelated queries do not match noise.
    """
    raw_tokens = re.findall(r"[A-Za-z0-9][A-Za-z0-9\-/]*", str(query_text or ""))
    content = []
    seen_low = set()
    for tok in raw_tokens:
        low = tok.lower()
        if len(low) < 2 or low in _PUBMED_FILLER_WORDS or low in seen_low:
            continue
        seen_low.add(low)
        content.append(tok)
    if len(content) < 2:
        return []
    orig_norm = " ".join(raw_tokens).lower()
    candidates = []
    seen_q = {orig_norm}

    def _add(toks):
        if len(toks) < 2:
            return
        q = " ".join(toks)
        ql = q.lower()
        if ql not in seen_q:
            seen_q.add(ql)
            candidates.append(q)

    if len(content) <= 5:
        _add(content)
    for k in (4, 3, 2):
        if len(content) >= k:
            _add(content[:k])
    return candidates[:max_candidates]


def _search_and_fetch_with_fallback(
    scope_clause, query_text, limit=5, sort="relevance", date_filter=""
):
    """Run scoped PubMed search with progressive term-reduction fallback on 0 hits.

    Returns (results, matched_query, fallback_used, fallback_note).
    """
    full_q = f"({scope_clause}) AND ({query_text}){date_filter}"
    results = _search_and_fetch(full_q, limit=limit, sort=sort)
    if results:
        return results, query_text, False, None

    for reduced in _reduced_query_candidates(query_text, max_candidates=3):
        _rate_limit()
        fb_q = f"({scope_clause}) AND ({reduced}){date_filter}"
        fb_results = _search_and_fetch(fb_q, limit=limit, sort=sort)
        if fb_results:
            note = (
                f"Full query returned 0 PubMed matches; matched using reduced terms '{reduced}'."
            )
            return fb_results, reduced, True, note

    return [], query_text, False, None


def _search_and_fetch(query, limit=5, sort="relevance"):
    """Combined search + summary + abstract fetch pipeline.

    Ranked by relevance; listings of an organisation's newest guidelines pass
    sort="date".
    """
    pmids = _pubmed_search(query, limit=limit, sort=sort)
    if not pmids:
        return []

    _rate_limit()
    summaries = _pubmed_summaries(pmids)

    _rate_limit()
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

        _rate_limit()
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

        scope_clause = '"American Diabetes Association"[Corporate Author]'
        results, matched_q, fb_used, fb_note = _search_and_fetch_with_fallback(
            scope_clause, query_text, limit=limit
        )
        if fb_used:
            for item in results:
                if isinstance(item, dict):
                    item["matched_query"] = matched_q
                    item["fallback_note"] = fb_note
        return results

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

        _rate_limit()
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
        query = arguments.get("query")
        if pmc_ids:
            pmc_id = pmc_ids[0]
            result["pmc_url"] = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/"
            _rate_limit()
            short_title = (result["title"] or "ADA Standards")[:70].rstrip(". ")
            hdr = f"[ADA Standards: {short_title}, {result['publication_date'] or 'current'}, US]"
            result["full_text_snippet"] = _fetch_pmc_passages(pmc_id, query=query, max_chars=5500, header=hdr)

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
        scope_clause = (
            '("American Heart Association"[Corporate Author] OR '
            '"American College of Cardiology"[Corporate Author] OR '
            '"American Heart Association"[Title] OR '
            '"American College of Cardiology"[Title]) AND '
            '("guideline"[Title] OR "practice guideline"[Publication Type])'
        )
        results, matched_q, fb_used, fb_note = _search_and_fetch_with_fallback(
            scope_clause, query_text, limit=limit, date_filter=date_filter
        )
        if fb_used:
            for item in results:
                if isinstance(item, dict):
                    item["matched_query"] = matched_q
                    item["fallback_note"] = fb_note
        return results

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

        _rate_limit()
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

        query = arguments.get("query")
        if pmc_ids:
            pmc_id = pmc_ids[0]
            result["pmc_url"] = f"https://www.ncbi.nlm.nih.gov/pmc/articles/{pmc_id}/"
            _rate_limit()
            short_title = (result["title"] or "AHA/ACC Guideline")[:70].rstrip(". ")
            hdr = f"[AHA/ACC guideline: {short_title}, {result['publication_date'] or 'current'}, US]"
            result["full_text_snippet"] = _fetch_pmc_passages(pmc_id, query=query, max_chars=6000, header=hdr)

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
# IDSA (Infectious Diseases Society of America) Clinical Practice Guidelines
# ---------------------------------------------------------------------------


@register_tool("IDSAGuidelineTool")
class IDSAGuidelineTool(BaseTool):
    """
    Infectious Diseases Society of America (IDSA) clinical practice guideline tools.
    Searches IDSA / ASHP-IDSA-PIDS-SIDP guidelines via PubMed/PMC and retrieves
    abstracts plus open-access PMC full text (with optional keyword passage filtering)
    or open-access idsociety.org guideline pages.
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
        query_text = str(arguments.get("query") or "").strip()
        limit = max(1, min(int(arguments.get("limit") or 5), 15))
        year_from = arguments.get("year_from")
        if not query_text:
            return {"status": "error", "error": "query parameter is required"}

        date_filter = (
            f' AND ("{year_from}"[Date - Publication] : "3000"[Date - Publication])'
            if year_from
            else ""
        )
        scope_clause = (
            '"Infectious Diseases Society of America"[Corporate Author] OR '
            '"Infectious Diseases Society of America"[Title] OR '
            '"IDSA"[Title] OR '
            '("Clin Infect Dis"[Journal] AND ("guideline"[Title] OR "guidance"[Title] OR "practice guideline"[Publication Type])) OR '
            '("Am J Health Syst Pharm"[Journal] AND "Infectious Diseases Society of America"[All Fields] AND "consensus"[Title])'
        )
        results, matched_q, fb_used, fb_note = _search_and_fetch_with_fallback(
            scope_clause, query_text, limit=limit, sort="relevance", date_filter=date_filter
        )
        out = {
            "source": "Infectious Diseases Society of America (IDSA)",
            "jurisdiction": "United States",
            "query": query_text,
            "matched_query": matched_q,
            "fallback_used": fb_used,
            "guidelines": results,
        }
        if fb_note:
            out["fallback_note"] = fb_note
        return out

    def _get_guideline(self, arguments):
        pmid = str(arguments.get("pmid") or "").strip()
        url = str(arguments.get("url") or "").strip()
        query = arguments.get("query")

        if url and re.match(r"^https?://(?:www\.)?idsociety\.org/practice-guideline/", url, re.I):
            resp = requests.get(url, headers={"User-Agent": _UA}, timeout=25)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "nav", "footer", "header"]):
                tag.decompose()
            title = (soup.title.get_text(strip=True) if soup.title else url)
            blocks = [
                " ".join(el.get_text(" ", strip=True).split())
                for el in soup.find_all(["h1", "h2", "h3", "p", "li"])
            ]
            blocks = [b for b in blocks if len(b) >= 40]
            short_title = title[:70].rstrip(". ")
            hdr = f"[IDSA guideline: {short_title}, US]"
            if query and str(query).strip():
                q_tokens = [t for t in re.findall(r"[a-z0-9]+", str(query).lower()) if len(t) >= 2]
                scored = sorted(
                    ((sum(1 for t in q_tokens if t in b.lower()), -i, b) for i, b in enumerate(blocks) if any(t in b.lower() for t in q_tokens)),
                    reverse=True,
                )
                chosen = [b for _, _, b in scored[:10]]
                snippet = "\n\n".join(f"{hdr} {b[:850]}" for b in (chosen or blocks[:8]))
            else:
                snippet = "\n\n".join(f"{hdr} {b[:850]}" for b in blocks[:10])
            return {
                "source": "Infectious Diseases Society of America (IDSA)",
                "jurisdiction": "United States",
                "title": title,
                "url": url,
                "full_text_snippet": snippet[:6000],
            }

        if not pmid:
            return {"status": "error", "error": "Provide 'pmid' (from IDSA_search_guidelines) or an open idsociety.org 'url'."}

        summaries = _pubmed_summaries([pmid])
        if pmid not in summaries:
            return {"status": "error", "error": f"PMID {pmid} not found in PubMed"}
        summary = summaries[pmid]
        articleids = summary.get("articleids", [])
        pmc_ids = [a["value"] for a in articleids if a.get("idtype") == "pmc"]
        _rate_limit()
        abstracts = _pubmed_abstracts([pmid])
        result = {
            "source": "Infectious Diseases Society of America (IDSA)",
            "jurisdiction": "United States",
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
            _rate_limit()
            short_title = (result["title"] or "IDSA Guideline")[:70].rstrip(". ")
            hdr = f"[IDSA guideline: {short_title}, {result['publication_date'] or 'current'}, US]"
            result["full_text_snippet"] = _fetch_pmc_passages(pmc_id, query=query, max_chars=6000, header=hdr)
        return result
