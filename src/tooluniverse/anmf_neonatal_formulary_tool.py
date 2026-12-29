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
import html
import io
import json
import os
import re
import tempfile
import threading
import time
from datetime import date
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote

import requests

from .answer_status import with_success_status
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
# Held while the site is asked, so that threads keep the delay between them.
_SITE_LOCK = threading.RLock()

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
    "ambisome": "amphotericin b liposomal",
    "colecalciferol": "cholecalciferol",
    "vitamin d3": "cholecalciferol",
    "frusemide": "furosemide",
    "cephalexin": "cefalexin",
    "cephazolin": "cefazolin",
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
# Medicines whose monographs have another name than the one asked for.
_SEE_ALSO = {
    "phosphate": ("phosphorus",),
    "sodium phosphate": ("phosphorus",),
    "potassium phosphate": ("phosphorus",),
    "vitamin b1": ("thiamine",),
    "vitamin b2": ("riboflavin",),
    "vitamin b6": ("pyridoxine", "pyridoxal 5 phosphate"),
    "vitamin b7": ("biotin",),
    "vitamin b9": ("folic acid", "folinic acid"),
}
# Words of a name that do not make another monograph of it.
_TRIVIAL = frozenset("and solution formulation formulations".split())
# States of an edition, as told by the ANMF page.
_CURRENT = "current"
_SUPERSEDED = "superseded"
_DISCONTINUED = "discontinued"
_ARCHIVED = "archived"
_NO_STATE = "not stated"

# Known left-column monograph section labels in ANMF two-column PDFs.
# Matched ONLY when unindented (<= 2 leading spaces) at column 0,
# so indented table column headers (e.g. "Route", "Dosing interval", "Dose")
# inside dosing tables are NEVER misclassified as section breaks.
_LEFT_COL_HEADERS = (
    "Alert",
    "Key Points",
    "Indication",
    "Indications",
    "Action",
    "Drug type",
    "Trade name",
    "Presentation",
    "Dose",
    "Dosage",
    "Dosage/Interval",
    "Dosage / Interval",
    "Dose Adjustment",
    "Dose adjustment",
    "Maximum dose",
    "Maximum daily dose",
    "Route",
    "Preparation",
    "Preparation/Dilution",
    "Administration",
    "Monitoring",
    "Therapeutic Drug Monitoring",
    "Contraindications",
    "Precautions",
    "Drug Interactions",
    "Adverse Reactions",
    "Overdose",
    "Total cumulative dose",
    "Compatibility",
    "Incompatibility",
    "Stability",
    "Storage",
    "Excipients",
    "Special Comments",
    "Special comments",
    "Evidence",
    "Evidence summary",
    "Practice Points",
    "Practice points",
    "References",
)


# Stands between the monograph and its appendix in the text that is kept.
_APPENDIX = "\n\x0b\n"
_AFTER_EVIDENCE = ("practice points", "references")
# Labels of one section -> its name here.
_SAME_SECTION = {
    "indications": "Indication",
    "dosage": "Dose",
    "dosage/interval": "Dose",
    "dosage / interval": "Dose",
    "dose adjustment": "Dose Adjustment",
    "preparation/dilution": "Preparation",
    "special comments": "Special Comments",
    "practice points": "Practice Points",
    "evidence summary": "Evidence",
}
# Labels printed over two lines: the first line as printed -> the section.
_WRAPPED_HEADERS = {
    "adverse": "Adverse Reactions",
    "drug": "Drug Interactions",
    "special": "Special Comments",
    "maximum daily": "Maximum daily dose",
    "total cumulative": "Total cumulative dose",
}


def _cache_dir() -> str:
    d = os.path.join(get_user_cache_dir(), "anmf")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def _polite_get(url: str, timeout: int = 25, retries: int = 1) -> requests.Response:
    """HTTP GET with the site's crawl delay, also between threads, and one more
    try after a 429, a 5xx or a dropped connection."""
    global _LAST_REQ_TS
    with _SITE_LOCK:
        for attempt in range(retries + 1):
            wait = _MIN_REQ_INTERVAL - (time.monotonic() - _LAST_REQ_TS)
            if _LAST_REQ_TS and wait > 0:
                time.sleep(wait)
            try:
                resp = requests.get(url, headers={"User-Agent": _UA}, timeout=timeout)
            except requests.exceptions.RequestException:
                if attempt == retries:
                    raise
                continue
            finally:
                _LAST_REQ_TS = time.monotonic()
            if resp.status_code not in (429, 500, 502, 503, 504) or attempt == retries:
                break
    resp.raise_for_status()
    if not _ANMF_URL.match(resp.url):
        raise requests.exceptions.InvalidURL(
            f"redirected away from anmfonline.org to {resp.url}"
        )
    return resp


def _cached(path: str, ttl: float, make: Callable[[], Any]) -> Any:
    """The value kept at ``path``, or a new one; threads asking for the same
    page fetch it once."""

    def kept() -> Any:
        try:
            if time.time() - os.path.getmtime(path) < ttl:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
        except (OSError, ValueError):
            pass
        return None

    value = kept()
    if value:
        return value
    with _SITE_LOCK:
        value = kept()
        if not value:
            value = make()
            _write_cache(path, value)
    return value


def _norm(text: str) -> str:
    """Lower-case words; British and American spellings become one."""
    text = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    return text.replace("aemi", "emi").replace("haem", "hem").replace("sulph", "sulf")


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
    """What the file name tells: medicine, version, date."""
    fname = unquote(url.rsplit("/", 1)[-1])
    stem = re.sub(r"\.pdf$", "", fname, flags=re.I)
    vm = re.search(r"(?:ANMF|NMF)[\s_]*v?\.?(\d+(?:\.\d+)?)", stem, re.I) or re.search(
        r"\d{8}-(\d+\.\d+)", stem
    )
    file_date = _file_date(stem)
    drug = re.sub(r"[_\-\s]+(?:A?NMF[\s_]*v?\.?|v)\d.*$", "", stem, flags=re.I)
    drug = re.sub(r"[_\-\s]+\d{6,8}.*$", "", drug)
    drug = re.sub(r"[_\-\s]+ANMF$", "", drug, flags=re.I)
    drug = re.sub(r"[_\s]+", " ", drug).strip(" -") or stem
    return {
        "drug": drug,
        "version": vm.group(1) if vm else None,
        "year": file_date.year if file_date else None,
        "file_date": file_date.isoformat() if file_date else None,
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
    return (_version_tuple(meta["version"]), meta["file_date"] or "9999", meta["url"])


def _whole_names(title: str) -> List[str]:
    """The names a monograph can be asked by: "Vitamin K1 (Phytomenadione)" is
    "vitamin k1" and "phytomenadione"; "Adrenaline (Epinephrine) Nebulised" is
    "adrenaline nebulised" and "epinephrine nebulised"."""
    names = [title, re.sub(r"\([^)]*\)", " ", title)]
    names += [
        inside + " " + after
        for inside, after in re.findall(r"^[^(]*\(([^)]*)\)([^(]*)", title)
        if not re.search(r"\d%|consensus|discontinued", inside, re.I)
    ]
    out = []
    for name in names:
        out.append(" ".join(_plain_words(name)))
    return list(dict.fromkeys(n for n in out if n))


def _plain_words(name: str) -> List[str]:
    """The words of a name once each, with one spelling for each medicine."""
    words = " ".join(_ALIASES_NORM.get(w, w) for w in _norm(name).split()).split()
    words = list(dict.fromkeys(words))
    return [w for w in words if w not in _TRIVIAL] or words


def _page_links(page: str) -> List[Tuple[str, str, str]]:
    """(state, title, url) of every monograph linked on the page. The state is
    told by the heading of its list and by the link's own words."""
    links, state, lists = [], _NO_STATE, set()
    for m in re.finditer(
        r"<h[1-6]\b[^>]*>(?P<head>.*?)</h[1-6]>"
        r"|<a\b[^>]*?href=[\"'](?P<url>[^\"']+?\.pdf)[\"'][^>]*>(?P<title>.*?)</a>",
        page,
        re.S | re.I,
    ):
        text = html.unescape(re.sub(r"<[^>]+>", " ", m["head"] or m["title"] or ""))
        text = re.sub(r"\s+", " ", text).strip()
        if m["url"] is None:
            kind = re.search(
                r"(?i)archiv|\bnew\b.*monograph|\bcurrent\b.*monograph", text
            )
            if kind:
                kind = kind[0].lower()[:3]  # arc, new, cur
                state = _ARCHIVED if kind == "arc" else _CURRENT
                lists.add(kind)
            elif text:
                state = _NO_STATE
        elif _PDF_URL.match(m["url"]):
            of_link = state
            if state == _CURRENT and re.search(r"supers?eded", text, re.I):
                of_link = _SUPERSEDED
            elif state == _CURRENT and re.search(r"discontinued", text, re.I):
                of_link = _DISCONTINUED
            text = re.sub(r"\s*\([^()]*supers?eded[^()]*\)", "", text, flags=re.I)
            links.append((of_link, text, m["url"]))
    states = {state for state, _t, _u in links}
    if lists != {"arc", "new", "cur"} or not {_CURRENT, _ARCHIVED} <= states:
        raise ValueError(
            "the lists of current, new and archived monographs were not all found on "
            f"{ANMF_INDEX_URL}, so current editions cannot be told from old ones; "
            "the page may have changed"
        )
    return links


def _load_index() -> List[Dict[str, Any]]:
    """Every edition on the page with its names and whether it is current."""
    return _cached(
        os.path.join(_cache_dir(), "index_v5.json"),
        _INDEX_TTL_SECS,
        lambda: _build_index(_polite_get(ANMF_INDEX_URL).text),
    )


def _build_index(page: str) -> List[Dict[str, Any]]:
    links = _page_links(page)
    seen = {url for _s, _t, url in links}
    for url in re.findall(r"https?://[^\s\"'<>]+?\.pdf", page, re.I):
        if _PDF_URL.match(url) and url not in seen:
            links.append((_NO_STATE, "", url))
    items: Dict[str, Dict[str, Any]] = {}
    for state, title, url in links:
        # one file may be linked twice, also from two folders
        meta = items.setdefault(
            url.rsplit("/", 1)[-1],
            {**_parse_monograph_meta(url), "title": title, "names": [], "states": []},
        )
        meta["states"].append(state)
        meta["names"] += _whole_names(title)
    for meta in items.values():
        states = meta.pop("states")
        meta["state"] = next(
            s
            for s in (_SUPERSEDED, _DISCONTINUED, _CURRENT, _ARCHIVED, _NO_STATE)
            if s in states
        )
        # the name in the file is one more; the page's own spelling is shown
        meta["names"] = list(dict.fromkeys(meta["names"] + _whole_names(meta["drug"])))
        meta["drug"] = meta.pop("title") or meta["drug"]

    # The lists overlap: "current" and "new" may each hold an edition.
    for meta in items.values():
        if meta["state"] == _CURRENT and any(
            other["state"] == _CURRENT
            and _norm(other["drug"]) == _norm(meta["drug"])
            and _edition(other) > _edition(meta)
            for other in items.values()
        ):
            meta["state"] = _SUPERSEDED
    return sorted(items.values(), key=lambda x: (_norm(x["drug"]), x["url"]))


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


def _mark_raised(words: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Joins small raised characters to the word before them with "^":
    10^9/L, 30^+0 weeks, "as follows:^2-5" (references)."""
    out: List[Dict[str, Any]] = []
    for w in words:
        last = out[-1] if out else None
        gap = w["x0"] - last["x1"] if last is not None else 99
        if last is not None and -1.5 < gap < 3:
            up = last["base"] - w["bottom"]
            small = w["size"] < 0.8 * last["size"]
            if small and 0.15 * last["size"] < up < last["size"]:
                last["text"] += "^" + w["text"]
                last["x1"] = w["x1"]
                continue
            # a lowered character, or the word going on after a raised one
            goes_on = small or "^" in last["text"]
            if goes_on and gap < 0.08 * last["size"] and abs(up) < 0.4 * last["size"]:
                last["text"] += w["text"]
                last["x1"] = w["x1"]
                continue
        out.append({**w, "base": w["bottom"]})
    for w in out:
        w["text"] = re.sub(r"\^[0oO°º](?=C\b|[-–]\d+\^?[0oO°º]C\b)", "°", w["text"])
    return out


def _page_layout(words: List[Dict[str, Any]]) -> str:
    """Lines of whole words at their place across the page. (pdfplumber's own
    layout mode tears words: "10 mg/mL" came out as "1 0 mg/mL".)"""
    rows: List[List[Dict[str, Any]]] = []
    for w in sorted(_mark_raised(words), key=lambda w: (w["bottom"], w["x0"])):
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
            elif w["x0"] - end > 1:
                line += " "
            line += w["text"]
            end = w["x1"]
        lines.append(line)
    return "\n".join(lines)


def _extract_pdf_text(pdf_bytes: bytes) -> Tuple[str, int]:
    """Text that keeps the page's columns and marks superscripts."""
    import pdfplumber

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        pages = [
            _page_layout(p.extract_words(use_text_flow=True, extra_attrs=["size"]))
            for p in pdf.pages
        ]
    return "\x0c".join(pages), len(pages)


def _monograph_dates(text: str) -> Dict[str, Optional[str]]:
    """Version, date and next review date from the version table that ends a
    monograph; the date in the file name is often another one. What cannot be
    read there stays None."""
    out: Dict[str, Optional[str]] = {"version": None, "dated": None, "review": None}

    def iso(day: str) -> Optional[str]:
        try:
            d, m, y = (int(x) for x in day.split("/"))
            return date(y, m, d).isoformat()
        except ValueError:
            return None

    day = r"(\d{1,2}/\d{1,2}/20\d\d)"
    review = re.search(rf"^ *REVIEW\b[^\n]*?{day}", text, re.M | re.I)
    if not review:  # the form used until 2018
        old = re.search(
            rf"Current Version number: *(\d+(?:\.\d+)?)\s+Version Date: *{day}", text
        )
        review = re.search(rf"Due for Review: *{day}", text)
        if old and review:
            out["version"], out["dated"] = old.group(1), iso(old.group(2))
            out["review"] = iso(review.group(1))
        return out
    out["review"] = iso(review.group(1))
    # The rows right above it: "Original 1.0   8/08/2015", "Revised 3.0 (minor
    # errata)  14/10/2021". The last one is this edition; a page may end between.
    above = text[: review.start()].splitlines()[-6:]
    last = next((x for x in reversed(above) if re.search(day, x)), "")
    row = re.match(
        rf" *(?:[A-Za-z]+[ :.]+){{0,3}}(?:v?(\d+(?:\.\d+)?)\b)?[^\d/]*{day} *$", last
    )
    if row:
        out["version"], out["dated"] = row.group(1), iso(row.group(2))
    return out


def _fetch_monograph(url: str) -> Dict[str, Any]:
    """{text without the references, pages, version, dated, review} of one PDF."""
    h = hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]
    return _cached(
        os.path.join(_cache_dir(), f"monograph_v5_{h}.json"),
        _PDF_TTL_SECS,
        lambda: _read_monograph(url),
    )


def _read_monograph(url: str) -> Dict[str, Any]:
    resp = _polite_get(url, timeout=30)
    if not resp.content.startswith(b"%PDF"):
        raise ValueError(f"{url} did not return a PDF")
    text, n_pages = _extract_pdf_text(resp.content)
    if len(text.strip()) < 200:
        raise ValueError(f"no text could be read from {url}; open the PDF itself")
    out = {"url": url, "pages": n_pages, **_monograph_dates(text)}
    # The references, versions and authors go; an appendix behind them stays
    ref_m = re.search(r"\n[ ]{0,12}References(?:[ ]{2,}|\s*\n)", text)
    if ref_m and ref_m.start() > 400:
        rest = text[ref_m.start() :]
        text = text[: ref_m.start()].rstrip()
        appendix = re.search(
            r"^ *(?:APPENDIX|Appendix)\b(?= *$|  |[.:]| \d).*?"
            r"(?=^ *(?:VERSION/NUMBER|Authors?\b|Original author)|\Z)",
            rest,
            re.M | re.S,
        )
        if appendix:
            text += _APPENDIX + appendix[0].rstrip()
    out["text"] = text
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

    layout_text, _mark, appendix = layout_text.partition(_APPENDIX)
    lines = _content_lines(layout_text)

    wrapped = False  # the label of the last line goes on in the next one
    for raw_line in lines:
        if wrapped:
            wrapped = False
            raw_line = re.sub(
                r"(?i)^[ ]{0,2}(?:reactions|interactions|comments|dose)(?=[ ]{2}|\s*$)",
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
            canon = _SAME_SECTION.get(canon.lower(), canon)
            cur = _WRAPPED_HEADERS.get(canon.lower(), canon)
            sections.setdefault(cur, [])
            rest = re.sub(r"[ \t]{2,}", " ", (m.group(2) or "").strip())
            if rest:
                sections[cur].append(rest)
        else:
            # Preserve clean table-row readability by collapsing multi-space gaps to " | " when multi-column
            sections.setdefault(cur, []).append(_as_cells(raw_line))

    if appendix:  # its tables have headings of their own ("Dose", "Route")
        sections["Appendix"] = [_as_cells(x) for x in _content_lines(appendix)]
    return {k: "\n".join(v).strip() for k, v in sections.items() if v}


def _content_lines(layout_text: str) -> List[str]:
    """The lines of all pages, from the page's left margin on, without the
    title, year and footer that every page repeats."""
    lines: List[str] = []
    for page in layout_text.split("\x0c"):
        page_lines = [x for x in page.splitlines() if x.strip()]
        margin = min((len(x) - len(x.lstrip()) for x in page_lines), default=0)
        top = [x.strip().lower() for x in page_lines[:3]]
        for i, line in enumerate(page_lines):
            text = line.strip()
            if (
                (i == 0 and re.fullmatch(r"\S.{2,90}?\s+20\d\d", text))
                or "newborn use only" in top
                and (i == 0 or (i < 3 and re.fullmatch(r"20\d\d", text)))
                or re.fullmatch(r"(?i)newborn use only|.*\bPage \d+ of \d+", text)
                or text.startswith("This is a printed copy")
                or (
                    re.match(r"(?i)ANMF consensus group\b", text)
                    and (
                        i >= len(page_lines) - 2 or re.search(r"Page \d+ of \d+", text)
                    )
                )
            ):
                continue
            lines.append(line[margin:])
    return lines


def _as_cells(line: str) -> str:
    """A line with " | " where the page has a wide gap."""
    return re.sub(r"[ \t]{2}", " ", re.sub(r"[ \t]{3,}", " | ", line.strip()))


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
    state: str = _CURRENT,
) -> Tuple[str, List[str]]:
    """Build a compact, tagged neonatal dosing & monitoring excerpt where every chunk
    carries the [ANMF neonatal monograph: ...] provenance tag. Also returns the
    sections shown in full."""
    yr_str = year or "date not stated"
    if state != _CURRENT:
        yr_str += (
            f", {'state not known' if state == _NO_STATE else state.upper()} EDITION"
        )
    tag = f"[ANMF neonatal monograph: {drug}, {yr_str}, AU/NZ newborn/preterm]"

    core_keys = [
        "Alert",
        "Key Points",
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
    never_cut = [
        "Alert",
        "Key Points",
        "Dose",
        "Dose Adjustment",
        "Maximum dose",
        "Maximum daily dose",
        "Total cumulative dose",
    ]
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
            if used + len(blk) + 2 > max_chars and k not in never_cut + named:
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

    # A section the caller names comes right after the dose, whole.
    asked = f" {_norm(query or '')} "
    named = [k for k in sections if f" {_norm(k)} " in asked and k not in never_cut]
    core_keys = [k for k in core_keys if k not in named]
    at = core_keys.index("Total cumulative dose")
    core_keys[at:at] = named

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
    words = _plain_words(_ALIASES_NORM.get(text, text))
    bare = [w for w in words if w not in _SALTS]
    if set(bare) & _MINERALS:  # potassium phosphate is not potassium chloride
        bare = words
    return bare or words


def _find(
    items: List[Dict[str, Any]], query: str
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(editions with exactly this name, editions whose name holds it as a
    part). A name sharing only some words is left out: "potassium phosphate"
    must not bring the potassium chloride dose."""
    words = _query_words(query)
    joined = "".join(words)
    with_salt = _norm(query).replace(" ", "")
    exact, part = [], []
    if not words:
        return exact, part
    also = _SEE_ALSO.get(" ".join(words), ())
    for it in items:
        # some file names run the words together ("Tranexamicacid")
        if any(
            n.replace(" ", "") in (joined, with_salt) or set(n.split()) == set(words)
            for n in it["names"]
        ):
            exact.append(it)
        elif any(
            set(words) <= set(n.split())
            or (len(joined) >= 8 and n.replace(" ", "").startswith(joined))
            or n in also
            for n in it["names"]
        ):
            part.append(it)
    for found in (exact, part):
        found.sort(key=lambda it: it["state"] != _CURRENT)
    return exact, part


def _current(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [it for it in items if it["state"] == _CURRENT]


def _similar(items: List[Dict[str, Any]], query: str) -> List[str]:
    """Names of current monographs with a word or the spelling in common."""
    words = set(_query_words(query)) - {"sodium", "acid", "vitamin", "b", "d", "e"}
    names = {n: it["drug"] for it in _current(items) for n in it["names"]}
    near = [drug for n, drug in names.items() if words & set(n.split())]
    for n, drug in names.items():  # "vancomicin" is near one word of two names
        parts = [w for w in n.split() if len(w) > 5]
        if any(difflib.get_close_matches(w, parts, cutoff=0.8) for w in words):
            near.append(drug)
    near += [
        names[n]
        for n in difflib.get_close_matches(
            " ".join(_query_words(query)), names, n=5, cutoff=0.7
        )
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
                return with_success_status(self._search(arguments))
            if self.operation == "get_monograph":
                return with_success_status(self._get_monograph(arguments))
            return {"status": "error", "error": f"Unknown operation: {self.operation}"}
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"ANMF request failed: {e}"}
        except Exception as e:
            return {"status": "error", "error": f"ANMF tool error: {e}"}

    def _search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query = str(arguments.get("query") or "").strip()
        limit = max(1, min(int(arguments.get("limit") or 10), 400))
        items = _load_index()
        if query:
            exact, part = _find(items, query)
            found = exact + part
            found.sort(key=lambda it: it["state"] != _CURRENT)
        else:
            found = sorted(items, key=lambda it: it["state"] != _CURRENT)
        matches = found[:limit]
        out = {
            **_SOURCE,
            "query": query,
            "total_monographs_indexed": len(_current(items)),
            "total_matches": len(found),
            "matches": [_listing(m) for m in matches],
        }
        notes = []
        if len(found) > len(matches):
            notes.append(
                f"Showing {len(matches)} of {len(found)}; pass a larger limit for all."
            )
        old = len(found) - len(_current(found))
        if old:
            notes.append(
                f"{old} of them are not current editions (see state); current ones come first."
            )
        if query and not found:
            out["similar_names"] = _similar(items, query)
            notes.append(
                "The names in similar_names are other medicines or other spellings."
            )
        if notes:
            out["note"] = " ".join(notes)
        return out

    def _get_monograph(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        drug = str(arguments.get("drug") or "").strip()
        url = str(arguments.get("url") or "").strip()
        query = str(arguments.get("query") or "").strip() or None
        if not drug and not url:
            return {
                "status": "error",
                "error": "Either 'drug' (e.g., 'gentamicin', 'piperacillin-tazobactam', 'caffeine') or 'url' is required.",
            }
        if url and not _PDF_URL.match(url):
            return {
                "status": "error",
                "error": "url must be a monograph PDF on anmfonline.org, as returned by ANMF_search_monographs",
            }

        items = _load_index()
        also: List[Dict[str, Any]] = []
        if url:
            fname = url.rsplit("/", 1)[-1]
            meta = next((it for it in items if it["url"].endswith("/" + fname)), None)
            if meta is None:
                meta = {**_parse_monograph_meta(url), "state": _NO_STATE}
        else:
            exact, part = _find(items, drug)
            found = _current(exact) or _current(part)
            if not found:
                return self._no_current(items, drug, exact + part)
            if len(_current(exact)) != 1:
                named = "are named" if _current(exact) else "match"
                return {
                    "status": "choose_monograph",
                    **_SOURCE,
                    "drug_requested": drug,
                    "monographs": [_listing(r) for r in found[:15]],
                    "note": f"{len(found)} current ANMF monograph(s) {named} '{drug}'. They may be other medicines, forms, routes or regimens, with other doses. Call again with the 'drug' name or 'url' of the one that fits.",
                }
            meta = found[0]
            also = [_listing(r) for r in _current(part)[:8]]

        got = _fetch_monograph(meta["url"])
        sections = _parse_sections(got["text"])
        summary_text, shown = _select_relevant_content(
            meta["drug"],
            (got["dated"] or meta["file_date"] or "")[:4],
            got["text"],
            sections,
            query=query,
            state=meta["state"],
        )
        res: Dict[str, Any] = {
            **_SOURCE,
            "drug": meta["drug"],
            "state": meta["state"],
            "version": got["version"] or "not stated",
            "dated": got["dated"] or "not stated",
            "review_due": got["review"],
            "pages": got["pages"],
            "url": meta["url"],
            "available_sections": list(sections.keys()),
        }
        remarks = []
        if meta["state"] == _NO_STATE:
            remarks.append(
                "NOT KNOWN TO BE CURRENT: this PDF is in none of the lists on the ANMF page."
            )
        elif meta["state"] != _CURRENT:
            newer = [
                it["drug"] + " " + it["url"]
                for it in _current(items)
                if set(it["names"]) & set(meta["names"])
            ]
            remarks.append(
                f"NOT CURRENT: ANMF lists this edition as {meta['state']}. "
                + (
                    "Current: " + "; ".join(newer) + "."
                    if newer
                    else "No current edition has the same name; search for the medicine."
                )
            )
        if not got["version"]:
            remarks.append(
                f"The version could not be read in the document; its file name says {meta['version'] or 'none'}"
                f" ({meta['file_date'] or 'no date'})."
            )
        if "Dose" not in sections:
            remarks.append(
                "No section headed Dose was found; read the PDF itself for doses."
            )
        if re.search("[\U0001d400-\U0001d7ff]", got["text"]):  # a formula's font
            remarks.append(
                "A formula of this monograph is unreadable here; see the PDF."
            )
        remarks.append(
            "Text read from the PDF: ^ marks raised characters (30^+0 weeks; after a "
            "word they are reference numbers), and cells of a table row may be on "
            "neighbouring lines. Check a dose against the PDF at url before use."
        )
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

    @staticmethod
    def _no_current(
        items: List[Dict[str, Any]], drug: str, old: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """The answer when no current monograph has the name: never an old one."""
        out = {
            "status": "not_found",
            **_SOURCE,
            "drug_requested": drug,
            "similar_names": _similar(items, drug),
            "error": f"No current ANMF neonatal monograph is named '{drug}'. The names in similar_names are other medicines or other spellings; check before using one.",
        }
        if old:
            out["archived_monographs"] = [_listing(r) for r in old[:10]]
            out["error"] += (
                " archived_monographs are editions that ANMF no longer lists as "
                "current; pass a url from there only to read an old edition."
            )
        return out


_SOURCE = {
    "source": "Australasian Neonatal Medicines Formulary (ANMF)",
    "jurisdiction": "Australia / New Zealand",
    "population": "Newborns and preterm neonates",
    "attribution": ANMF_ATTRIBUTION,
}


def _listing(meta: Dict[str, Any]) -> Dict[str, Any]:
    return {k: meta[k] for k in ("drug", "state", "version", "year", "url")}
