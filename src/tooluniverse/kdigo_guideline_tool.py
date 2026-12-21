"""
KDIGO (Kidney Disease: Improving Global Outcomes) Clinical Practice Guideline Tool.

Retrieves published KDIGO clinical practice guideline executive summaries and
recommendation PDFs from https://kdigo.org/guidelines/ (published in Kidney
International; internal research use only — do not redistribute or commit cached PDFs).
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

try:
    import pdfplumber
except ImportError:
    pdfplumber = None  # type: ignore

KDIGO_INDEX_URL = "https://kdigo.org/guidelines/"
KDIGO_USAGE_NOTE = (
    "KDIGO (Kidney Disease: Improving Global Outcomes), published in Kidney "
    "International; internal research retrieval only — do not redistribute PDFs."
)
_UA = "Mozilla/5.0 (compatible; ToolUniverse-ClinicalGuideline/1.0)"
_INDEX_TTL_SECS = 24 * 3600
_PDF_TTL_SECS = 7 * 24 * 3600
_MIN_REQ_INTERVAL = 1.0
_LAST_REQ_TS = 0.0

_TOPIC_ALIASES = {
    "diabetes in ckd": "diabetes-ckd",
    "diabetes management in ckd": "diabetes-ckd",
    "diabetic kidney disease": "diabetes-ckd",
    "diabetic kidney": "diabetes-ckd",
    "blood pressure in ckd": "blood-pressure-in-ckd",
    "hypertension in ckd": "blood-pressure-in-ckd",
    "anemia in ckd": "anemia-in-ckd",
    "lipids in ckd": "lipids-in-ckd",
    "chronic kidney disease": "ckd-evaluation-and-management",
    "acute kidney injury": "acute-kidney-injury",
    "blood pressure": "blood-pressure-in-ckd",
    "hypertension": "blood-pressure-in-ckd",
    "diabetes": "diabetes-ckd",
    "t2dm": "diabetes-ckd",
    "metformin": "diabetes-ckd",
    "sglt2": "diabetes-ckd",
    "anemia": "anemia-in-ckd",
    "lipids": "lipids-in-ckd",
    "statin": "lipids-in-ckd",
    "glomerular": "gd",
    "contrast": "acute-kidney-injury",
    "aki": "acute-kidney-injury",
    "cin": "acute-kidney-injury",
    "ckd": "ckd-evaluation-and-management",
    "renal": "ckd-evaluation-and-management",
    "egfr": "ckd-evaluation-and-management",
    "bp": "blood-pressure-in-ckd",
}


def _cache_dir() -> str:
    base = os.environ.get("TOOLUNIVERSE_TMPDIR") or tempfile.gettempdir()
    d = os.path.join(base, "tu_kdigo_cache")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _polite_get(url: str, timeout: int = 25, retries: int = 3) -> requests.Response:
    """HTTP GET with polite rate limit and exponential backoff on 429/5xx/transient errors."""
    global _LAST_REQ_TS
    last_err: Optional[BaseException] = None
    for attempt in range(retries + 1):
        wait = _MIN_REQ_INTERVAL - (time.time() - _LAST_REQ_TS)
        if wait > 0:
            time.sleep(wait)
        try:
            resp = requests.get(url, headers={"User-Agent": _UA}, timeout=timeout)
            _LAST_REQ_TS = time.time()
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < retries:
                time.sleep(1.0 * (2 ** attempt))
                continue
            resp.raise_for_status()
            return resp
        except requests.exceptions.RequestException as e:
            _LAST_REQ_TS = time.time()
            last_err = e
            if attempt < retries:
                time.sleep(1.0 * (2 ** attempt))
                continue
            raise
    assert last_err is not None
    raise last_err


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def _load_guideline_index(force_refresh: bool = False) -> List[Dict[str, Any]]:
    cpath = os.path.join(_cache_dir(), "kdigo_index.json")
    if not force_refresh and os.path.isfile(cpath):
        if (time.time() - os.path.getmtime(cpath)) < _INDEX_TTL_SECS:
            try:
                data = json.load(open(cpath, "r", encoding="utf-8"))
                if isinstance(data, list) and data:
                    return data
            except Exception:
                pass

    resp = _polite_get(KDIGO_INDEX_URL, timeout=25)
    slugs = sorted(
        set(
            re.findall(
                r"https?://kdigo\.org/guidelines/([a-z0-9-]+)/",
                resp.text,
                re.I,
            )
        )
    )
    items = [
        {
            "slug": sl.lower(),
            "title": sl.replace("-", " ").title(),
            "url": f"https://kdigo.org/guidelines/{sl.lower()}/",
        }
        for sl in slugs
        if sl.lower() not in ("", "guidelines")
    ]
    try:
        tmp = cpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, cpath)
    except Exception:
        pass
    return items


def _find_best_pdf_on_page(page_url: str) -> Tuple[Optional[str], List[str]]:
    h = hashlib.sha256(page_url.encode("utf-8")).hexdigest()[:12]
    cpath = os.path.join(_cache_dir(), f"page_{h}.json")
    pdfs: List[str] = []
    if os.path.isfile(cpath) and (time.time() - os.path.getmtime(cpath)) < _INDEX_TTL_SECS:
        try:
            pdfs = json.load(open(cpath, "r", encoding="utf-8")).get("pdfs") or []
        except Exception:
            pdfs = []
    if not pdfs:
        resp = _polite_get(page_url, timeout=25)
        pdfs = sorted(
            set(
                re.findall(
                    r"https?://(?:www\.)?kdigo\.org/wp-content/uploads/[^\s\"'<>]+\.pdf",
                    resp.text,
                    re.I,
                )
            )
        )
        try:
            tmp = cpath + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"url": page_url, "pdfs": pdfs}, f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, cpath)
        except Exception:
            pass

    if not pdfs:
        return None, []

    def rank_pdf(u: str) -> Tuple[int, int, int, str]:
        fname = u.rsplit("/", 1)[-1]
        low = fname.lower()
        # Exclude non-English translations, drafts, supplements, slides, infographics
        non_en = (
            "italian", "spanish", "chinese", "japanese", "korean", "portuguese",
            "french", "german", "russian", "arabic", "turkish", "polish", "dutch",
            "vietnamese", "thai", "hindi", "indonesian", "greek", "czech", "romanian",
            "ukrainian", "hebrew", "persian", "farsi", "hungarian", "swedish", "danish",
            "norwegian", "finnish", "brasil", "brazil", "mandarin", "cantonese",
            "translation", "translated", "espanol", "francais", "deutsch", "italiano",
        )
        lang_code = bool(re.search(r"[_\-\.](?:it|es|fr|de|pt|zh|ja|ko|ru|ar|tr|pl|nl|vi|th|el|cs|ro|uk|he|hu|sv|da|no|fi)(?:[_\-\.]|\.pdf$)", low))
        penalty = 0
        if any(x in low for x in non_en) or lang_code:
            penalty -= 200
        if any(x in low for x in ("draft", "public-review", "supplement", "slide", "infographic", "podcast", "webinar")):
            penalty -= 60
        score = 0
        if "executive-summary" in low or "executive_summary" in low:
            score += 45
        elif "summary-of-rec" in low or "recommendations" in low:
            score += 35
        elif "guideline" in low:
            score += 25
        elif "takeaway" in low:
            score += 15
        ym = re.findall(r"(20[12]\d)", fname)
        year = max((int(y) for y in ym), default=2000)
        # Prefer canonical shorter English filename when score & year tie
        return (score + penalty, year, -len(fname), u)

    ranked = sorted(pdfs, key=rank_pdf, reverse=True)
    # Only return non-translation candidates (score + penalty > -100)
    en_only = [u for u in ranked if rank_pdf(u)[0] > -100]
    if not en_only:
        return None, ranked[:6]
    return en_only[0], en_only[:6]


def _extract_pdf_text(pdf_bytes: bytes) -> Tuple[str, int]:
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        tf.write(pdf_bytes)
        tmp_path = tf.name
    try:
        out = subprocess.check_output(
            ["pdftotext", "-layout", tmp_path, "-"],
            stderr=subprocess.DEVNULL,
            timeout=30,
        ).decode("utf-8", "ignore")
        if len(out.strip()) > 200:
            # Repair Elsevier/Kidney International Symbol-font glyph where '≥' extracts as '$' before eGFR/GFR thresholds
            out = re.sub(r"(\b(?:eGFR|GFR|CrCl|ACR)\b[^\n.]{0,14}?)\$(\d+)", r"\1≥\2", out)
            return out, max(1, out.count("\x0c"))
    except Exception:
        pass
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    if pdfplumber is not None:
        pages: List[str] = []
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            n_pages = len(pdf.pages)
            for p in pdf.pages:
                t = p.extract_text(x_tolerance=1, y_tolerance=3) or ""
                if t.strip():
                    pages.append(t)
        return "\n\n".join(pages), n_pages
    return "", 0


def _fetch_pdf_text(pdf_url: str) -> Tuple[str, int]:
    h = hashlib.sha256(pdf_url.encode("utf-8")).hexdigest()[:16]
    cpath = os.path.join(_cache_dir(), f"pdf_{h}.json")
    if os.path.isfile(cpath) and (time.time() - os.path.getmtime(cpath)) < _PDF_TTL_SECS:
        try:
            c = json.load(open(cpath, "r", encoding="utf-8"))
            if c.get("text"):
                return c["text"], int(c.get("pages", 1))
        except Exception:
            pass

    resp = _polite_get(pdf_url, timeout=35)
    text, n_pages = _extract_pdf_text(resp.content)
    try:
        tmp = cpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"url": pdf_url, "pages": n_pages, "text": text}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, cpath)
    except Exception:
        pass
    return text, n_pages


def _is_english_guideline(text: str) -> bool:
    """Verify extracted guideline text is English (rejects unlabeled foreign translations)."""
    sample = text[:8000].lower()
    en_hits = sum(1 for w in (" the ", " and ", " patients ", " kidney ", " with ", " recommendation", " practice point", " treatment ") if w in sample)
    non_en_hits = sum(1 for w in (" raccomandazioni", " recomendaciones", " recommandations", " empfehlungen", " tabella ", " pacientes ", " doença ") if w in sample)
    return en_hits >= 4 and non_en_hits == 0


def _is_toc_or_frontmatter(b: str) -> bool:
    """Filter out Table of Contents, List of Figures/Tables, and Abbreviation glossaries."""
    low = b.lower()
    if any(
        h in low
        for h in (
            "abbreviations and acronyms",
            "table of contents",
            "contents",
            "biographical and disclosure",
            "work group membership",
            "acknowledgments",
        )
    ) and len(b) < 1200:
        if any(x in low for x in ("section 1:", "figure 1.", "table 1.", "akin ", "kdigo ")):
            return True
    # Multiple Figure/Table TOC listings (e.g. "Figure 14. ... Figure 15. ...")
    if len(re.findall(r"\b(?:Figure|Table)\s+\d+\.", b)) >= 2:
        return True
    # Multiple Section listings with page numbers ("13 Section 1: ... 19 Section 2: ...")
    if len(re.findall(r"\bSection\s+\d+[:.]", b)) >= 2:
        return True
    # Dense acronym-definition list (e.g. "AKIN Acute Kidney Injury Network ... CI-AKI Contrast-induced ...")
    if len(re.findall(r"\b[A-Z]{2,6}(?:-[A-Z]{2,5})?\s+[A-Z][a-z]+", b)) >= 5 and "." not in b[:250]:
        return True
    # Dotted TOC leaders or many trailing page numbers
    if b.count("....") >= 2 or len(re.findall(r"\b\d{1,3}\s+(?:Section|Chapter|Appendix)\b", b)) >= 2:
        return True
    return False


def _split_chunks(text: str) -> List[str]:
    cleaned_lines = [re.sub(r"[ \t]{2,}", " ", line).strip() for line in text.splitlines()]
    raw = "\n".join(cleaned_lines)
    # Split on KDIGO Recommendation / Practice Point headers (both 2020+ and 2012 "4.1.1:" formats) or blank lines
    blocks = re.split(
        r"\n(?=(?:Recommendation|Practice\s+Point)\s+\d+(?:\.\d+)*[:\s]|\d+\.\d+\.\d+[:\s])|\n{2,}",
        raw,
    )
    chunks: List[str] = []
    for b in blocks:
        b = re.sub(r"\s+", " ", b).strip()
        if len(b) < 35:
            continue
        if re.match(
            r"^(?:\d+\.\s+[A-Z][a-z]+\s+[A-Z]{1,3},|DISCLOSURE|ACKNOWLEDGMENTS|Copyright|VOL\s+\d+|Kidney International)",
            b,
        ):
            continue
        if _is_toc_or_frontmatter(b):
            continue
        if len(b) > 850:
            cur = ""
            for s in re.split(r"(?<=[.!?])\s+", b):
                if cur and len(cur) + len(s) + 1 > 800:
                    chunks.append(cur.strip())
                    cur = s
                else:
                    cur = (cur + " " + s).strip()
            if cur:
                chunks.append(cur.strip())
        else:
            chunks.append(b)
    return chunks


def _resolve_topic(items: List[Dict[str, Any]], topic: str) -> Optional[Dict[str, Any]]:
    tn = _norm(topic)
    if tn in _TOPIC_ALIASES:
        target = _TOPIC_ALIASES[tn]
        for it in items:
            if it["slug"] == target:
                return it
    # Match longest/most-specific alias first (so 'diabetes in ckd' matches 'diabetes-ckd', not 'ckd')
    for k, target in sorted(_TOPIC_ALIASES.items(), key=lambda x: -len(x[0])):
        if k in tn:
            for it in items:
                if it["slug"] == target:
                    return it
    q_toks = [t for t in tn.split() if len(t) >= 2]
    best = None
    best_score = 0
    for it in items:
        sn = _norm(it["slug"])
        sc = sum(1 for t in q_toks if t in sn)
        if sc > best_score:
            best_score = sc
            best = it
    return best or next(
        (it for it in items if it["slug"] == "ckd-evaluation-and-management"),
        items[0] if items else None,
    )


@register_tool("KDIGOGuidelineTool")
class KDIGOGuidelineTool(BaseTool):
    """
    Search KDIGO (Kidney Disease: Improving Global Outcomes) international
    nephrology clinical practice guideline summaries and PDFs.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if self.operation == "list":
                return self._list(arguments)
            if self.operation == "search":
                return self._search(arguments)
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"KDIGO request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"KDIGO tool error: {e}"}

    def _list(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        q = _norm(str(arguments.get("query") or ""))
        items = _load_guideline_index()
        if q:
            toks = q.split()
            filtered = [it for it in items if any(t in _norm(it["slug"]) for t in toks)]
            items = filtered or items
        return {
            "source": "KDIGO (Kidney Disease: Improving Global Outcomes)",
            "jurisdiction": "International",
            "population": "Patients with kidney disease (CKD/AKI)",
            "usage_note": KDIGO_USAGE_NOTE,
            "guidelines": items[:25],
        }

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = str(arguments.get("query") or "").strip()
        topic = str(arguments.get("topic") or query).strip()
        max_passages = max(1, min(int(arguments.get("max_passages") or 6), 12))
        if not query:
            return {"status": "error", "error": "query parameter is required"}

        items = _load_guideline_index()
        gu = _resolve_topic(items, topic)
        if not gu:
            return {"status": "error", "error": "Unable to load KDIGO guideline index"}

        pdf_url, candidates = _find_best_pdf_on_page(gu["url"])
        if not pdf_url:
            return {
                "status": "not_found",
                "guideline": gu["title"],
                "page_url": gu["url"],
                "error": f"No English guideline PDF found on {gu['url']}",
            }

        text, n_pages = "", 0
        chosen_url = pdf_url
        for cand in candidates:
            t_cand, p_cand = _fetch_pdf_text(cand)
            if t_cand and _is_english_guideline(t_cand):
                text, n_pages, chosen_url = t_cand, p_cand, cand
                break
        if not text:
            return {
                "status": "not_found",
                "guideline": gu["title"],
                "page_url": gu["url"],
                "error": f"No English-language text extracted from KDIGO PDFs on {gu['url']}",
            }
        pdf_url = chosen_url
        chunks = _split_chunks(text)

        stop = {
            "for", "the", "and", "with", "in", "of", "to", "a", "an",
            "or", "on", "is", "are", "use", "using", "patient", "patients",
            "inhibitor", "inhibitors", "drug", "drugs", "guideline", "ckd", "aki",
        }
        q_tokens = [t for t in _norm(query).split() if len(t) >= 2 and t not in stop]
        if not q_tokens:
            q_tokens = [t for t in _norm(query).split() if len(t) >= 2]

        # Expand standard clinical abbreviations for passage matching (e.g. ras -> ras/rasi/acei/arb)
        token_groups: List[List[str]] = []
        for t in q_tokens:
            if t in ("ras", "rasi", "raas"):
                token_groups.append(["rasi", "ras inhibitor", "raas", "acei", "arb", "angiotensin"])
            elif t in ("acei", "ace"):
                token_groups.append(["acei", "ace inhibitor", "angiotensin-converting", "rasi"])
            elif t == "arb":
                token_groups.append(["arb", "angiotensin receptor", "rasi"])
            elif t == "sglt2":
                token_groups.append(["sglt2", "sglt2i"])
            else:
                token_groups.append([t])

        # IDF-weighted scoring so specific clinical terms (e.g. 'metformin') rank above
        # ubiquitous guideline terms (e.g. 'eGFR') instead of tying on raw hit count.
        import math
        n_chunks = max(1, len(chunks))
        lows = [ch.lower() for ch in chunks]
        idfs: List[float] = []
        for grp in token_groups:
            df = sum(1 for low in lows if any(v in low for v in grp))
            idfs.append(math.log((n_chunks + 1.0) / (df + 1.0)) + 0.5)

        scored: List[Tuple[float, str]] = []
        for ch, low in zip(chunks, lows):
            matched_idfs = [idf for grp, idf in zip(token_groups, idfs) if any(v in low for v in grp)]
            if not matched_idfs:
                continue
            bonus = (
                1.2
                if re.match(r"^(?:Recommendation|Practice\s+Point)\s+\d|^\d+\.\d+\.\d+[:\s]", ch, re.I)
                else 0.0
            )
            scored.append((sum(matched_idfs) + 0.5 * len(matched_idfs) + bonus, ch))

        scored.sort(key=lambda x: -x[0])
        top = [c for _, c in scored[:max_passages]]

        ym = re.findall(r"(20[12]\d)", pdf_url.rsplit("/", 1)[-1])
        year = max(ym) if ym else "current"
        tag = f"[KDIGO guideline: {gu['title']}, {year}, international]"
        tagged_passages = [f"{tag} {p[:850]}" for p in top]
        summary_text = (
            "\n\n".join(tagged_passages)
            if tagged_passages
            else f"{tag} No passages matched '{query}' in {pdf_url.rsplit('/', 1)[-1]}."
        )
        return {
            "source": "KDIGO (Kidney Disease: Improving Global Outcomes)",
            "jurisdiction": "International",
            "population": "Patients with kidney disease (CKD/AKI)",
            "usage_note": KDIGO_USAGE_NOTE,
            "guideline": gu["title"],
            "year": year,
            "page_url": gu["url"],
            "pdf_url": pdf_url,
            "pages": n_pages,
            "query": query,
            "matched_passages": len(top),
            "summary_text": summary_text[:6500],
        }
