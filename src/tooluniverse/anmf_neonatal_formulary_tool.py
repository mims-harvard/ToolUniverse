"""
Australasian Neonatal Medicines Formulary (ANMF) Tool.

Retrieves consensus neonatal drug monographs openly published by the
Australasian Neonatal Medicines Formulary (https://www.anmfonline.org/clinical-resources/).
Attribution: © State of New South Wales (NSW Health), Creative Commons
Attribution-NonCommercial 4.0 (CC BY-NC 4.0) — non-commercial research use only.
Do not commit cached monographs or PDFs to public repositories.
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
from urllib.parse import unquote

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

try:
    import pdfplumber
except ImportError:
    pdfplumber = None  # type: ignore

ANMF_INDEX_URL = "https://www.anmfonline.org/clinical-resources/"
ANMF_ATTRIBUTION = (
    "Australasian Neonatal Medicines Formulary (ANMF), © State of New South Wales "
    "(NSW Health), CC BY-NC 4.0 (non-commercial research use only)."
)
_UA = "Mozilla/5.0 (compatible; ToolUniverse-ClinicalFormulary/1.0)"
_INDEX_TTL_SECS = 24 * 3600
_PDF_TTL_SECS = 7 * 24 * 3600
_MIN_REQ_INTERVAL = 1.0
_LAST_REQ_TS = 0.0

_ALIASES = {
    "pip-tazo": "piperacillin-tazobactam",
    "piptazo": "piperacillin-tazobactam",
    "pip/tazo": "piperacillin-tazobactam",
    "zosyn": "piperacillin-tazobactam",
    "tazocin": "piperacillin-tazobactam",
    "vanc": "vancomycin",
    "gent": "gentamicin",
    "amp": "ampicillin",
    "flagyl": "metronidazole",
    "ampho": "amphotericin",
    "acetaminophen": "paracetamol",
    "epinephrine": "adrenaline",
    "norepinephrine": "noradrenaline",
    "albuterol": "salbutamol",
}

# Known left-column monograph section labels in ANMF two-column PDFs.
# Matched ONLY when unindented (<= 2 leading spaces) at column 0 in pdftotext -layout
# output, so indented table column headers (e.g. "Route", "Dosing interval", "Dose")
# inside dosing tables are NEVER misclassified as section breaks.
_LEFT_COL_HEADERS = (
    "Alert",
    "Indication",
    "Indications",
    "Action",
    "Drug type",
    "Trade name",
    "Presentation",
    "Dose",
    "Dosage",
    "Dose Adjustment",
    "Dose adjustment",
    "Maximum dose",
    "Maximum daily dose",
    "Route",
    "Preparation",
    "Administration",
    "Monitoring",
    "Therapeutic Drug Monitoring",
    "Contraindications",
    "Precautions",
    "Drug Interactions",
    "Adverse Reactions",
    "Compatibility",
    "Incompatibility",
    "Stability",
    "Storage",
    "Excipients",
    "Special Comments",
    "Special comments",
    "Evidence",
    "Practice Points",
    "Practice points",
    "References",
)


def _cache_dir() -> str:
    base = os.environ.get("TOOLUNIVERSE_TMPDIR") or tempfile.gettempdir()
    d = os.path.join(base, "tu_anmf_cache")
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


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _parse_monograph_meta(url: str) -> Dict[str, Any]:
    fname = unquote(url.rsplit("/", 1)[-1])
    stem = re.sub(r"\.pdf$", "", fname, flags=re.I)
    vm = re.search(r"(?:ANMF)?v(\d+(?:\.\d+)?)", stem, re.I)
    version = vm.group(1) if vm else None
    ym = re.search(r"(20[12]\d)", stem) or re.search(r"/uploads/(20[12]\d)/", url)
    year = int(ym.group(1)) if ym else 0
    drug_raw = re.sub(r"[_\-\s]+(?:ANMF)?v?\d+(?:\.\d+)?.*$", "", stem, flags=re.I)
    drug_raw = re.sub(r"[_\-\s]+\d{6,8}.*$", "", drug_raw)
    drug_raw = re.sub(r"[_]+", " ", drug_raw).strip(" -_")
    drug_title = re.sub(r"\s+", " ", drug_raw).strip() or stem
    return {
        "drug": drug_title,
        "drug_norm": _norm(drug_title),
        "version": version,
        "year": year,
        "filename": fname,
        "url": url,
    }


def _version_tuple(v: Optional[str]) -> Tuple[int, ...]:
    if not v:
        return (0,)
    try:
        return tuple(int(x) for x in v.split("."))
    except ValueError:
        return (0,)


def _load_index(force_refresh: bool = False) -> List[Dict[str, Any]]:
    cpath = os.path.join(_cache_dir(), "anmf_index.json")
    if not force_refresh and os.path.isfile(cpath):
        if (time.time() - os.path.getmtime(cpath)) < _INDEX_TTL_SECS:
            try:
                data = json.load(open(cpath, "r", encoding="utf-8"))
                if isinstance(data, list) and data:
                    return data
            except Exception:
                pass

    resp = _polite_get(ANMF_INDEX_URL, timeout=25)
    urls = sorted(
        set(
            re.findall(
                r"https?://(?:www\.)?anmfonline\.org/wp-content/uploads/[^\s\"'<>]+\.pdf",
                resp.text,
                re.I,
            )
        )
    )
    best: Dict[str, Dict[str, Any]] = {}
    for u in urls:
        meta = _parse_monograph_meta(u)
        key = meta["drug_norm"]
        if not key:
            continue
        prev = best.get(key)
        if prev is None or (meta["year"], _version_tuple(meta["version"]), meta["url"]) > (
            prev["year"],
            _version_tuple(prev["version"]),
            prev["url"],
        ):
            best[key] = meta

    items = sorted(best.values(), key=lambda x: x["drug_norm"])
    try:
        tmp = cpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=1)
        os.chmod(tmp, 0o600)
        os.replace(tmp, cpath)
    except Exception:
        pass
    return items


def _extract_pdf_text(pdf_bytes: bytes) -> Tuple[str, int]:
    """Extract layout-preserving text via pdftotext -layout (with pdfplumber fallback)."""
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
        tf.write(pdf_bytes)
        tmp_path = tf.name
    try:
        out = subprocess.check_output(
            ["pdftotext", "-layout", tmp_path, "-"],
            stderr=subprocess.DEVNULL,
            timeout=25,
        ).decode("utf-8", "ignore")
        if len(out.strip()) > 200:
            return out, max(1, out.count("\x0c"))
    except Exception:
        pass
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass

    if pdfplumber is not None:
        try:
            pages: List[str] = []
            with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
                n_pages = len(pdf.pages)
                for p in pdf.pages:
                    t = p.extract_text(x_tolerance=1, y_tolerance=3) or ""
                    if t.strip():
                        pages.append(t)
            if pages:
                return "\n\n".join(pages), n_pages
        except Exception:
            pass
    return "", 0


def _fetch_monograph_text(url: str) -> Tuple[str, int, str]:
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    cpath = os.path.join(_cache_dir(), f"mono_v2_{h}.json")
    if os.path.isfile(cpath) and (time.time() - os.path.getmtime(cpath)) < _PDF_TTL_SECS:
        try:
            cached = json.load(open(cpath, "r", encoding="utf-8"))
            if cached.get("text"):
                return cached["text"], int(cached.get("pages", 1)), cpath
        except Exception:
            pass

    resp = _polite_get(url, timeout=30)
    text, n_pages = _extract_pdf_text(resp.content)
    # Strip trailing References section (column-0 header)
    ref_m = re.search(r"\n[ ]{0,2}References(?:[ ]{2,}|\s*\n)", text)
    if ref_m and ref_m.start() > 400:
        text = text[: ref_m.start()].rstrip()
    try:
        tmp = cpath + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"url": url, "pages": n_pages, "text": text}, f)
        os.chmod(tmp, 0o600)
        os.replace(tmp, cpath)
    except Exception:
        pass
    return text, n_pages, cpath


def _parse_sections(layout_text: str) -> Dict[str, str]:
    """Split ANMF two-column PDF layout text using ONLY unindented column-0 section labels.

    Because table headers and rows inside Dose/Monitoring are indented (leading spaces >= 4),
    requiring <= 2 leading spaces prevents table columns like 'Route' or 'Dosing interval'
    from ever breaking a dosing table or dropping rows.
    """
    hdr_re = re.compile(
        r"^[ ]{0,2}("
        + "|".join(re.escape(h) for h in sorted(_LEFT_COL_HEADERS, key=len, reverse=True))
        + r")(?:[ ]{2,}(.*)|\s*)$",
        re.I,
    )
    sections: Dict[str, List[str]] = {}
    cur = "Overview"
    sections[cur] = []

    for raw_line in layout_text.replace("\x0c", "\n").splitlines():
        if not raw_line.strip():
            continue
        stripped = re.sub(r"[ \t]{2,}", " ", raw_line.strip())
        # Skip repetitive page footers / titles
        if re.match(
            r"^(?:ANMF consensus group.*|Page \d+ of \d+|Newborn use only|\d{4}|This is a printed copy.*)$",
            stripped,
            re.I,
        ):
            continue
        m = hdr_re.match(raw_line)
        if m:
            lbl = m.group(1).strip()
            # Normalize canonical casing
            canon = next(
                (h for h in _LEFT_COL_HEADERS if h.lower() == lbl.lower()),
                lbl,
            )
            if canon.lower() == "indications":
                canon = "Indication"
            elif canon.lower() == "dosage":
                canon = "Dose"
            elif canon.lower() == "dose adjustment":
                canon = "Dose Adjustment"
            elif canon.lower() == "special comments":
                canon = "Special Comments"
            elif canon.lower() == "practice points":
                canon = "Practice Points"
            cur = canon
            sections.setdefault(cur, [])
            rest = re.sub(r"[ \t]{2,}", " ", (m.group(2) or "").strip())
            if rest:
                sections[cur].append(rest)
        else:
            # Preserve clean table-row readability by collapsing multi-space gaps to " | " when multi-column
            row = re.sub(r"[ \t]{3,}", " | ", raw_line.strip())
            row = re.sub(r"[ \t]{2}", " ", row)
            sections.setdefault(cur, []).append(row)

    return {k: "\n".join(v).strip() for k, v in sections.items() if v}


def _chunk_tagged_section(tag: str, heading: str, body: str, chunk_limit: int = 650) -> List[str]:
    """Emit one or more blocks, each prefixed with ``tag`` and sized <= chunk_limit so
    2000-char downstream chunkers preserve drug + neonatal context on EVERY chunk."""
    prefix = f"{tag} {heading}: "
    if len(prefix) + len(body) <= chunk_limit:
        return [prefix + body]
    out: List[str] = []
    cur_lines: List[str] = []
    cur_len = len(prefix)
    for line in body.splitlines():
        if cur_lines and cur_len + len(line) + 1 > chunk_limit:
            cont_tag = f"{tag} {heading} (cont.): " if out else prefix
            out.append(cont_tag + "\n".join(cur_lines))
            cur_lines = [line]
            cur_len = len(f"{tag} {heading} (cont.): ") + len(line)
        else:
            cur_lines.append(line)
            cur_len += len(line) + 1
    if cur_lines:
        cont_tag = f"{tag} {heading} (cont.): " if out else prefix
        out.append(cont_tag + "\n".join(cur_lines))
    return out


def _select_relevant_content(
    drug: str,
    year: int,
    full_text: str,
    sections: Dict[str, str],
    query: Optional[str] = None,
    max_chars: int = 6200,
) -> str:
    """Build a compact, tagged neonatal dosing & monitoring excerpt where every chunk
    carries the [ANMF neonatal monograph: ...] provenance tag."""
    yr_str = str(year) if year else "current"
    tag = f"[ANMF neonatal monograph: {drug}, {yr_str}, AU/NZ newborn/preterm]"

    core_keys = [
        "Alert",
        "Indication",
        "Dose",
        "Dose Adjustment",
        "Maximum dose",
        "Maximum daily dose",
        "Route",
        "Monitoring",
        "Therapeutic Drug Monitoring",
    ]
    secondary_keys = [
        "Drug Interactions",
        "Precautions",
        "Contraindications",
        "Administration",
        "Practice Points",
        "Special Comments",
    ]
    included: set = set()
    blocks: List[str] = []
    used = 0

    def add_section(k: str) -> bool:
        nonlocal used
        if k in included or k not in sections or not sections[k]:
            return False
        sec_blocks = _chunk_tagged_section(tag, k, sections[k])
        added_any = False
        for blk in sec_blocks:
            if used + len(blk) + 2 > max_chars:
                rem = max_chars - used - 20
                if rem >= 260:
                    blocks.append(blk[:rem] + "...")
                    used += rem + 5
                    added_any = True
                break
            blocks.append(blk)
            used += len(blk) + 2
            added_any = True
        if added_any:
            included.add(k)
        return added_any

    # 1. Core dosing, alert, indication, and TDM sections first (never crowded out)
    for k in core_keys:
        add_section(k)

    # 2. Query-matched non-core sections
    q_tokens = [t for t in _norm(query or "").split() if len(t) >= 3]
    if q_tokens and used < max_chars - 300:
        scored = []
        for k, body in sections.items():
            if k in included:
                continue
            low = (k + " " + body).lower()
            hits = sum(1 for t in q_tokens if t in low)
            if hits:
                scored.append((hits, k))
        scored.sort(key=lambda x: (-x[0], x[1]))
        for _, k in scored:
            if used >= max_chars - 300:
                break
            add_section(k)

    # 3. Remaining clinical safety sections
    for k in secondary_keys:
        if used >= max_chars - 300:
            break
        add_section(k)

    if not blocks:
        clean = re.sub(r"[ \t]{2,}", " ", full_text).strip()
        blocks = _chunk_tagged_section(tag, "Monograph", clean[: max_chars - 100])

    joined = "\n\n".join(blocks)
    # Ensure even a short final tail chunk split by 2000-char chunkers retains the monograph tag
    if len(joined) - joined.rfind(tag) > 150:
        joined = joined + f" {tag}"
    return joined


def _rank_monographs(items: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    qn = _norm(query)
    qn = _ALIASES.get(qn, qn)
    q_tokens = [t for t in qn.split() if len(t) >= 2]
    scored: List[Tuple[int, int, Dict[str, Any]]] = []
    for it in items:
        dn = it["drug_norm"]
        score = 0
        if dn == qn:
            score = 100
        elif dn.startswith(qn) or qn in dn:
            score = 80
        elif q_tokens and all(t in dn for t in q_tokens):
            score = 70
        elif q_tokens:
            hits = sum(1 for t in q_tokens if t in dn)
            if hits:
                score = 20 * hits
        if score > 0:
            if "continuous" in dn and "continuous" not in qn:
                score -= 5
            scored.append((score, it["year"], it))
    scored.sort(key=lambda x: (-x[0], -x[1], x[2]["drug_norm"]))
    return [x[2] for x in scored]


@register_tool("ANMFNeonatalFormularyTool")
class ANMFNeonatalFormularyTool(BaseTool):
    """
    Search and retrieve neonatal drug monographs from the Australasian Neonatal
    Medicines Formulary (ANMF; Australia / New Zealand consensus practice).
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.operation = tool_config.get("fields", {}).get("operation", "search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            if self.operation == "search":
                return self._search(arguments)
            if self.operation == "get_monograph":
                return self._get_monograph(arguments)
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"ANMF request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"ANMF tool error: {e}"}

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = str(arguments.get("query") or "").strip()
        limit = max(1, min(int(arguments.get("limit") or 10), 25))
        items = _load_index()
        matches = items[:limit] if not query else _rank_monographs(items, query)[:limit]
        return {
            "source": "Australasian Neonatal Medicines Formulary (ANMF)",
            "jurisdiction": "Australia / New Zealand",
            "population": "Newborns and preterm neonates",
            "attribution": ANMF_ATTRIBUTION,
            "query": query,
            "total_monographs_indexed": len(items),
            "matches": [
                {
                    "drug": m["drug"],
                    "version": m["version"],
                    "year": m["year"],
                    "url": m["url"],
                }
                for m in matches
            ],
        }

    def _get_monograph(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        drug = str(arguments.get("drug") or "").strip()
        url = str(arguments.get("url") or "").strip()
        query = str(arguments.get("query") or "").strip() or None
        if not drug and not url:
            return {
                "status": "error",
                "error": "Either 'drug' (e.g., 'gentamicin', 'piperacillin-tazobactam', 'vancomycin') or 'url' is required.",
            }

        also: List[Dict[str, Any]] = []
        if url:
            if not re.match(r"^https?://(?:www\.)?anmfonline\.org/", url, re.I):
                return {"status": "error", "error": "URL must be from anmfonline.org"}
            meta = _parse_monograph_meta(url)
        else:
            items = _load_index()
            ranked = _rank_monographs(items, drug)
            if not ranked:
                return {
                    "status": "not_found",
                    "source": "Australasian Neonatal Medicines Formulary (ANMF)",
                    "drug_requested": drug,
                    "error": f"No ANMF neonatal monograph found matching '{drug}'. Use ANMF_search_monographs to list available monographs.",
                }
            meta = ranked[0]
            also = [
                {"drug": r["drug"], "year": r["year"], "url": r["url"]}
                for r in ranked[1:4]
            ]

        full_text, n_pages, _ = _fetch_monograph_text(meta["url"])
        sections = _parse_sections(full_text)
        summary_text = _select_relevant_content(
            meta["drug"], meta["year"], full_text, sections, query=query
        )
        res: Dict[str, Any] = {
            "source": "Australasian Neonatal Medicines Formulary (ANMF)",
            "jurisdiction": "Australia / New Zealand",
            "population": "Newborns and preterm neonates",
            "attribution": ANMF_ATTRIBUTION,
            "drug": meta["drug"],
            "version": meta["version"],
            "year": meta["year"],
            "pages": n_pages,
            "url": meta["url"],
            "available_sections": list(sections.keys()),
        }
        if also:
            res["related_monographs"] = also
        res["summary_text"] = summary_text
        return res
