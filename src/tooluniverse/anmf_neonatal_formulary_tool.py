"""
Australasian Neonatal Medicines Formulary (ANMF) Tool.

Retrieves consensus neonatal drug monographs openly published by the
Australasian Neonatal Medicines Formulary (https://www.anmfonline.org/clinical-resources/).
Attribution: © State of New South Wales (NSW Health), Creative Commons
Attribution-NonCommercial 4.0 (CC BY-NC 4.0) — non-commercial research use only.
Do not commit cached monographs or PDFs to public repositories.
"""

from __future__ import annotations

import difflib
import hashlib
import io
import json
import os
import re
import subprocess
import tempfile
import time
from datetime import date
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import get_user_cache_dir

ANMF_INDEX_URL = "https://www.anmfonline.org/clinical-resources/"
ANMF_ATTRIBUTION = (
    "Australasian Neonatal Medicines Formulary (ANMF), © State of New South Wales "
    "(NSW Health), CC BY-NC 4.0 (non-commercial research use only)."
)
_UA = "Mozilla/5.0 (compatible; ToolUniverse-ClinicalFormulary/1.0)"
_INDEX_TTL_SECS = 24 * 3600
_PDF_TTL_SECS = 7 * 24 * 3600
_ANMF_URL = re.compile(r"^https?://(?:www\.)?anmfonline\.org/", re.I)
_PDF_URL = re.compile(
    r"^https?://(?:www\.)?anmfonline\.org/wp-content/uploads/[^?#]+\.pdf$", re.I
)
_MIN_REQ_INTERVAL = 10.0  # the Crawl-delay of its robots.txt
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
    "magnesium sulfate": "magnesium",
    "magnesium sulphate": "magnesium",
    "indomethacin": "indometacin",
    "frusemide": "furosemide",
    "lignocaine": "lidocaine",
    "cephalexin": "cefalexin",
    "cephazolin": "cefazolin",
    "acyclovir": "aciclovir",
    "isoproterenol": "isoprenaline",
    "nitroglycerin": "glyceryl trinitrate",
    "penicillin g": "benzylpenicillin",
    "amoxicillin clavulanic acid": "amoxicillin clavulanate",
    "tmp smx": "trimethoprim sulfamethoxazole",
}

_ALIASES_NORM = {
    re.sub(r"[^a-z0-9]+", " ", k): re.sub(r"[^a-z0-9]+", " ", v)
    for k, v in _ALIASES.items()
}
# Salt names a caller may add ("gentamicin sulfate"); ANMF names carry none.
_SALTS = frozenset(
    "sulfate sulphate hydrochloride hcl phosphate succinate citrate maleate mesylate".split()
)
_MINERALS = frozenset("sodium potassium calcium magnesium".split())
# Companion sheets of a medicine (infusion strengths, local forms): never the
# newer edition of its main monograph.
_COMPANION = re.compile(
    r"standard concentration|fixed concentration|topical|eye ?drops|ointment|cream"
)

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
    "Total cumulative dose",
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


_AFTER_EVIDENCE = ("practice points", "references")
# Labels printed over two lines: the first line as printed -> the section.
_WRAPPED_HEADERS = {
    "adverse": "Adverse Reactions",
    "drug": "Drug Interactions",
    "maximum daily": "Maximum daily dose",
    "total cumulative": "Total cumulative dose",
}


def _cache_dir() -> str:
    d = os.path.join(get_user_cache_dir(), "anmf")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _polite_get(url: str, timeout: int = 25, retries: int = 1) -> requests.Response:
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
                time.sleep(1.0 * (2**attempt))
                continue
            resp.raise_for_status()
            if not _ANMF_URL.match(resp.url):
                raise requests.exceptions.InvalidURL(
                    f"redirected away from anmfonline.org to {resp.url}"
                )
            return resp
        except requests.exceptions.InvalidURL:
            raise
        except requests.exceptions.RequestException as e:
            _LAST_REQ_TS = time.time()
            last_err = e
            if attempt < retries:
                time.sleep(1.0 * (2**attempt))
                continue
            raise
    assert last_err is not None
    raise last_err


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _file_date(name: str) -> Optional[date]:
    """The date in a monograph's file name (20240424 or 24042024). A date still
    to come is a slip or a review date and tells nothing about the edition."""
    for digits in re.findall(r"(?<!\d)\d{8}(?!\d)", name):
        for y, m, d in (
            (digits[:4], digits[4:6], digits[6:]),
            (digits[4:], digits[2:4], digits[:2]),
        ):
            try:
                found = date(int(y), int(m), int(d))
            except ValueError:
                continue
            if 2000 <= found.year and found <= date.today():
                return found
    return None


def _parse_monograph_meta(url: str) -> Dict[str, Any]:
    fname = unquote(url.rsplit("/", 1)[-1])
    stem = re.sub(r"\.pdf$", "", fname, flags=re.I)
    vm = re.search(r"ANMF[\s_]*v?\.?(\d+(?:\.\d+)?)", stem, re.I) or re.search(
        r"\d{8}-(\d+\.\d+)", stem
    )
    file_date = _file_date(stem)
    drug = re.sub(r"[_\-\s]+(?:ANMF[\s_]*v?\.?|v)\d.*$", "", stem, flags=re.I)
    drug = re.sub(r"[_\-\s]+\d{6,8}.*$", "", drug)
    drug = re.sub(r"[_\-\s]+ANMF$", "", drug, flags=re.I)
    drug = re.sub(r"[_\s]+", " ", drug).strip(" -") or stem
    return {
        "drug": drug,
        "drug_norm": _norm(drug),
        "version": vm.group(1) if vm else None,
        "year": file_date.year if file_date else None,
        "file_date": file_date.isoformat() if file_date else None,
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


def _edition(meta: Dict[str, Any]) -> Tuple[Any, ...]:
    """Sort key: the newest edition is the largest. One whose file name gives no
    usable date may be the newest, so it is never passed over in silence."""
    return (meta["file_date"] or "9999", _version_tuple(meta["version"]), meta["url"])


def _load_index(force_refresh: bool = False) -> List[Dict[str, Any]]:
    cpath = os.path.join(_cache_dir(), "index_v4.json")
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
        if prev is None or (_version_tuple(meta["version"]), _edition(meta)) > (
            _version_tuple(prev["version"]),
            _edition(prev),
        ):
            best[key] = meta

    items = sorted(best.values(), key=lambda x: x["drug_norm"])
    if not items:
        raise ValueError(
            f"no monograph links found on {ANMF_INDEX_URL}; the page may have changed"
        )
    _write_cache(cpath, items)
    return items


def _write_cache(path: str, value: Any) -> None:
    """Best effort: without a cache the tool only asks the site again."""
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf-8", dir=os.path.dirname(path), delete=False
        ) as f:
            json.dump(value, f)
        os.replace(f.name, path)
    except OSError:
        pass


def _page_layout(words: List[Dict[str, Any]]) -> str:
    """Lines of whole words at their place across the page. (pdfplumber's own
    layout mode tears words: "10 mg/mL" came out as "1 0 mg/mL".)"""
    rows: List[List[Dict[str, Any]]] = []
    for w in sorted(words, key=lambda w: (w["bottom"], w["x0"])):
        if rows and abs(w["bottom"] - rows[-1][0]["bottom"]) <= 3:
            rows[-1].append(w)
        else:
            rows.append([w])
    lines = []
    for row in rows:
        line, end = "", None
        for w in sorted(row, key=lambda w: w["x0"]):
            if end is None or w["x0"] - end > 6:  # a new cell, not a word space
                line = line.ljust(int(w["x0"] / 5))
                if end is not None and not line.endswith("  "):
                    line = line.rstrip() + "  "
            else:
                line += " "
            line += w["text"]
            end = w["x1"]
        lines.append(line)
    return "\n".join(lines)


def _extract_pdf_text(pdf_bytes: bytes) -> Tuple[str, int]:
    """Text that keeps the page's columns: pdftotext -layout where it is
    installed, else pdfplumber."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "monograph.pdf")
        with open(path, "wb") as f:
            f.write(pdf_bytes)
        try:
            out = subprocess.check_output(
                ["pdftotext", "-layout", path, "-"],
                stderr=subprocess.DEVNULL,
                timeout=25,
            ).decode("utf-8", "ignore")
            if len(out.strip()) > 200:
                return out, max(1, out.count("\x0c"))
        except (OSError, subprocess.SubprocessError):
            pass

    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        pages = [_page_layout(p.extract_words(use_text_flow=True)) for p in pdf.pages]
    return "\x0c".join(pages), len(pages)


def _monograph_dates(text: str) -> Dict[str, Optional[str]]:
    """Version, date and next review date from the version table that ends a
    monograph; the date in the file name is often another one."""
    out: Dict[str, Optional[str]] = {"version": None, "dated": None, "review": None}

    def iso(day: str) -> Optional[str]:
        try:
            d, m, y = (int(x) for x in day.split("/"))
            return date(y, m, d).isoformat()
        except ValueError:
            return None

    review = re.search(r"^ *REVIEW\b[^\n]*?(\d{1,2}/\d{1,2}/20\d\d)", text, re.M | re.I)
    if not review:
        return out
    out["review"] = iso(review.group(1))
    rows = re.findall(
        r"^ *(?:Original|Version|Current)?(?: version)? *(\d+(?:\.\d+)?)\b[^\n/]*?"
        r"(\d{1,2}/\d{1,2}/20\d\d)",
        text[max(0, review.start() - 2500) : review.start()],
        re.M | re.I,
    )
    if rows:
        out["version"], out["dated"] = rows[-1][0], iso(rows[-1][1])
    return out


def _fetch_monograph(url: str) -> Dict[str, Any]:
    """{text without the references, pages, version, dated, review} of one PDF."""
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    cpath = os.path.join(_cache_dir(), f"monograph_v3_{h}.json")
    if (
        os.path.isfile(cpath)
        and (time.time() - os.path.getmtime(cpath)) < _PDF_TTL_SECS
    ):
        try:
            with open(cpath, encoding="utf-8") as f:
                cached = json.load(f)
            if cached.get("text"):
                return cached
        except (OSError, ValueError, AttributeError):
            pass

    resp = _polite_get(url, timeout=30)
    if not resp.content.startswith(b"%PDF"):
        raise ValueError(f"{url} did not return a PDF")
    text, n_pages = _extract_pdf_text(resp.content)
    if len(text.strip()) < 200:
        raise ValueError(f"no text could be read from {url}; open the PDF itself")
    out = {"url": url, "pages": n_pages, **_monograph_dates(text)}
    # Strip the trailing References section (label in the left column)
    ref_m = re.search(r"\n[ ]{0,12}References(?:[ ]{2,}|\s*\n)", text)
    if ref_m and ref_m.start() > 400:
        text = text[: ref_m.start()].rstrip()
    out["text"] = text
    _write_cache(cpath, out)
    return out


def _parse_sections(layout_text: str) -> Dict[str, str]:
    """Split ANMF two-column PDF layout text using ONLY unindented column-0 section labels.

    Because table headers and rows inside Dose/Monitoring are indented (leading spaces >= 4),
    requiring <= 2 leading spaces prevents table columns like 'Route' or 'Dosing interval'
    from ever breaking a dosing table or dropping rows.
    """
    hdr_re = re.compile(
        r"^[ ]{0,2}("
        + "|".join(
            re.escape(h)
            for h in sorted(
                (*_LEFT_COL_HEADERS, *_WRAPPED_HEADERS), key=len, reverse=True
            )
        )
        + r")(?:[ ]{2,}(.*)|\s*)$",
        re.I,
    )
    sections: Dict[str, List[str]] = {}
    cur = "Overview"
    sections[cur] = []

    lines: List[str] = []
    for page in layout_text.split("\x0c"):
        page_lines = [x for x in page.splitlines() if x.strip()]
        margin = min((len(x) - len(x.lstrip()) for x in page_lines), default=0)
        lines += [x[margin:] for x in page_lines]

    wrapped = False  # the label of the last line goes on in the next one
    for raw_line in lines:
        stripped = re.sub(r"[ \t]{2,}", " ", raw_line.strip())
        # Skip repetitive page footers / titles
        if re.match(
            r"^(?:ANMF consensus group.*|Page \d+ of \d+|Newborn use only|\d{4}|This is a printed copy.*|[^|]{3,70}\s20\d\d)$",
            stripped,
            re.I,
        ):
            continue
        if wrapped:
            wrapped = False
            raw_line = re.sub(
                r"(?i)^[ ]{0,2}(?:reactions|interactions|dose)(?=[ ]{2}|\s*$)",
                "  ",
                raw_line,
            )
            if not raw_line.strip():
                continue
        m = hdr_re.match(raw_line)
        if m and cur == "Evidence" and m.group(1).lower() not in _AFTER_EVIDENCE:
            m = None  # a heading inside the evidence summary ("Route", "Dose")
        if m:
            wrapped = m.group(1).lower() in _WRAPPED_HEADERS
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
            cur = _WRAPPED_HEADERS.get(canon.lower(), canon)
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


def _chunk_tagged_section(
    tag: str, heading: str, body: str, chunk_limit: int = 650
) -> List[str]:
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
    year: str,
    full_text: str,
    sections: Dict[str, str],
    query: Optional[str] = None,
    max_chars: int = 6200,
) -> Tuple[str, List[str]]:
    """Build a compact, tagged neonatal dosing & monitoring excerpt where every chunk
    carries the [ANMF neonatal monograph: ...] provenance tag. Also returns the
    sections shown in full."""
    yr_str = year or "date not stated"
    tag = f"[ANMF neonatal monograph: {drug}, {yr_str}, AU/NZ newborn/preterm]"

    core_keys = [
        "Alert",
        "Indication",
        "Dose",
        "Dose Adjustment",
        "Maximum dose",
        "Maximum daily dose",
        "Total cumulative dose",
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
    never_cut = ("Dose", "Dose Adjustment", "Maximum dose", "Maximum daily dose")
    included: set = set()
    complete: List[str] = []
    blocks: List[str] = []
    used = 0

    def add_section(k: str) -> bool:
        nonlocal used
        if k in included or k not in sections or not sections[k]:
            return False
        sec_blocks = _chunk_tagged_section(tag, k, sections[k])
        added_any = False
        for blk in sec_blocks:
            if used + len(blk) + 2 > max_chars and k not in never_cut:
                rem = max_chars - used - 20
                if rem >= 260:  # end at a whole line: half a line may be half a dose
                    blocks.append(blk[:rem].rsplit("\n", 1)[0] + "\n[...]")
                    used += rem + 5
                    added_any = True
                break
            blocks.append(blk)
            used += len(blk) + 2
            added_any = True
        else:
            complete.append(k)
        if added_any:
            included.add(k)
        return added_any

    # A section the caller names comes right after the dose.
    named = [
        k for k in sections if query and _norm(k) in _norm(query) and k not in core_keys
    ]
    core_keys[core_keys.index("Route") : core_keys.index("Route")] = named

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
    return joined, complete


def _query_words(query: str) -> List[str]:
    text = _norm(query)
    text = _ALIASES_NORM.get(text, text)
    words = [_ALIASES_NORM.get(w, w) for w in text.split() if w != "and"]
    bare = [w for w in words if w not in _SALTS]
    if set(bare) & _MINERALS:  # potassium phosphate is not potassium chloride
        bare = words
    return " ".join(bare or words).split()


def _rank_monographs(items: List[Dict[str, Any]], query: str) -> List[Dict[str, Any]]:
    """Monographs whose name holds every word of the query, the exact name first,
    then by edition. A name sharing only some words is another medicine:
    "potassium phosphate" must not bring the potassium chloride dose."""
    words = _query_words(query)
    if not words:
        return []
    joined = "".join(words)
    exact, others = [], []
    for it in items:
        name = it["drug_norm"]
        # some file names run the words together ("Tranexamicacid")
        if name.replace(" ", "") == joined or name == " ".join(words):
            exact.append(it)
        elif set(words) <= set(name.split()) or (
            len(joined) >= 8 and name.replace(" ", "").startswith(joined)
        ):
            others.append(it)
    others.sort(key=_edition, reverse=True)
    others.sort(key=lambda it: bool(_COMPANION.search(it["drug_norm"])))
    return sorted(exact, key=_edition, reverse=True) + others


def _similar(items: List[Dict[str, Any]], query: str) -> List[str]:
    words = set(_query_words(query))
    names = {it["drug_norm"]: it["drug"] for it in items}
    near = [n for k, n in names.items() if words & set(k.split())]
    near += [
        names[k]
        for k in difflib.get_close_matches(" ".join(words), names, n=5, cutoff=0.7)
    ]
    return list(dict.fromkeys(near))[:10]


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
        limit = max(1, min(int(arguments.get("limit") or 10), 300))
        items = _load_index()
        found = _rank_monographs(items, query) if query else items
        matches = found[:limit]
        out = {
            "source": "Australasian Neonatal Medicines Formulary (ANMF)",
            "jurisdiction": "Australia / New Zealand",
            "population": "Newborns and preterm neonates",
            "attribution": ANMF_ATTRIBUTION,
            "query": query,
            "total_monographs_indexed": len(items),
            "total_matches": len(found),
            "matches": [_listing(m) for m in matches],
        }
        if len(found) > len(matches):
            out["note"] = (
                f"Showing {len(matches)} of {len(found)}; pass a larger limit for all."
            )
        elif query and not found:
            out["similar_names"] = _similar(items, query)
        return out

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
            if not _PDF_URL.match(url):
                return {
                    "status": "error",
                    "error": "url must be a monograph PDF on anmfonline.org, as returned by ANMF_search_monographs",
                }
            meta = _parse_monograph_meta(url)
        else:
            items = _load_index()
            ranked = _rank_monographs(items, drug)
            if not ranked:
                return {
                    "status": "not_found",
                    "source": "Australasian Neonatal Medicines Formulary (ANMF)",
                    "drug_requested": drug,
                    "similar_names": _similar(items, drug),
                    "error": f"No ANMF neonatal monograph is named '{drug}'. The names in similar_names are other medicines or other spellings; check before using one.",
                }
            meta, rest = ranked[0], ranked[1:]
            is_exact = meta["drug_norm"].replace(" ", "") == "".join(_query_words(drug))
            newer = [
                r
                for r in rest
                if _edition(r)[0] > _edition(meta)[0]
                and not _COMPANION.search(r["drug_norm"])
            ]
            if rest and (newer or not is_exact):
                return {
                    "status": "choose_monograph",
                    "source": "Australasian Neonatal Medicines Formulary (ANMF)",
                    "drug_requested": drug,
                    "monographs": [_listing(r) for r in ranked[:15]],
                    "note": f"ANMF has {len(ranked)} monographs for '{drug}', for different routes, regimens or editions with different doses. Call again with 'drug' or 'url' of the one that fits; prefer the newest edition.",
                }
            also = [_listing(r) for r in rest[:5]]

        got = _fetch_monograph(meta["url"])
        sections = _parse_sections(got["text"])
        dated = got["dated"] or meta["file_date"]
        summary_text, shown = _select_relevant_content(
            meta["drug"], (dated or "")[:4], got["text"], sections, query=query
        )
        res: Dict[str, Any] = {
            "source": "Australasian Neonatal Medicines Formulary (ANMF)",
            "jurisdiction": "Australia / New Zealand",
            "population": "Newborns and preterm neonates",
            "attribution": ANMF_ATTRIBUTION,
            "drug": meta["drug"],
            "version": got["version"] or meta["version"],
            "dated": dated,
            "review_due": got["review"],
            "pages": got["pages"],
            "url": meta["url"],
            "available_sections": list(sections.keys()),
        }
        remarks = [
            "Text read from the PDF: reference numbers may follow a word or value "
            "directly ('5 mg/kg as follows:2-5'), and cells of a table row may be on "
            "neighbouring lines. Check a dose against the PDF at url before use."
        ]
        if got["review"] and got["review"] < date.today().isoformat():
            remarks.append(f"This monograph was due for review on {got['review']}.")
        hidden = [k for k in sections if k not in shown]
        if hidden:
            res["sections_not_shown_in_full"] = hidden
            remarks.append(
                "summary_text leaves out or shortens the sections in "
                "sections_not_shown_in_full; name one in query to see it."
            )
        if also:
            res["related_monographs"] = also
        res["note"] = " ".join(remarks)
        res["summary_text"] = summary_text
        return res


def _listing(meta: Dict[str, Any]) -> Dict[str, Any]:
    return {k: meta[k] for k in ("drug", "version", "year", "url")}
