"""
IAEA Nuclear Data Services tools for ToolUniverse.

Wraps the IAEA Nuclear Data Services "Live Chart of Nuclides" REST API
(https://nds.iaea.org/relnsd/v1/data), which serves evaluated nuclear
structure and decay data (ENSDF/NuDat-derived) as CSV. Covers:

- ground-state properties of a nuclide (half-life, spin/parity, natural
  abundance, decay modes and branching ratios, Q-values, atomic mass,
  mass excess, binding energy);
- discrete decay radiation emitted by a nuclide (gamma, beta-minus,
  beta-plus/EC, alpha, conversion/Auger electron, X-ray) with energies
  and intensities;
- excited nuclear energy levels (energy, spin/parity, level half-life,
  decay modes);
- neutron-induced fission product yields (cumulative or independent;
  thermal, fast and 14 MeV spectra).

Keyless public API. All classes return the documented failure shape
``{"status": "error", "error": ...}`` and never raise out of ``run()``.
"""

import csv
import io
import re
from typing import Any, Dict, List, Optional, Tuple

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool
from .utils import error_payload

_IAEA_BASE_URL = "https://nds.iaea.org/relnsd/v1/data"
_HTTP_TIMEOUT = 30
_HEADERS = {"User-Agent": "ToolUniverse/IAEA-NDS (scientific research client)"}


def _normalize_nuclide(raw: str) -> Optional[str]:
    """Normalize a nuclide label to the API form ``<mass><symbol>`` lowercase.

    Accepts common spellings such as ``60co``, ``Co-60``, ``Co60``, ``U-235``,
    ``235U`` and metastable forms such as ``Tc-99m`` / ``99mTc``. Returns the
    canonical string (e.g. ``60co``, ``235u``, ``99mtc``) or ``None`` when the
    input cannot be parsed.
    """
    if not isinstance(raw, str):
        return None
    s = raw.strip().replace(" ", "").replace("-", "").replace("_", "")
    if not s:
        return None
    # digits-first, e.g. "60co", "235u", "99mtc" (already API order)
    m = re.fullmatch(r"(\d+)([A-Za-z]{1,2})(\d*[mn]?\d*)", s)
    if m and m.group(2):
        mass, sym, meta = m.group(1), m.group(2), m.group(3)
        return f"{mass}{meta}{sym}".lower()
    # symbol-first, e.g. "Co60", "U235", "Tc99m"
    m = re.fullmatch(r"([A-Za-z]{1,2})(\d+)([mn]?\d*)", s)
    if m:
        sym, mass, meta = m.group(1), m.group(2), m.group(3)
        return f"{mass}{meta}{sym}".lower()
    return None


def _coerce(value: str) -> Any:
    """Convert a CSV cell to int/float where it clearly is one; else keep text.

    Empty cells become ``None`` so that missing measurements are explicit
    rather than empty strings.
    """
    v = value.strip()
    if v == "":
        return None
    if re.fullmatch(r"[+-]?\d+", v):
        try:
            return int(v)
        except ValueError:
            pass
    try:
        return float(v)
    except ValueError:
        return v


def _fetch(
    params: Dict[str, str],
) -> Tuple[Optional[List[Dict[str, Any]]], Optional[str], str]:
    """Fetch and parse the IAEA CSV response.

    Returns ``(records, error_message, query_url)``. ``records`` is ``None``
    only when ``error_message`` is set. An empty-but-valid response (the API
    returns a bare ``0`` or empty body) yields ``([], None, url)``.
    """
    try:
        resp = requests.get(
            _IAEA_BASE_URL, params=params, headers=_HEADERS, timeout=_HTTP_TIMEOUT
        )
    except requests.exceptions.Timeout:
        return (
            None,
            "IAEA Nuclear Data Services request timed out after 30s.",
            _IAEA_BASE_URL,
        )
    except requests.exceptions.RequestException as exc:
        return None, f"IAEA Nuclear Data Services request failed: {exc}", _IAEA_BASE_URL

    query_url = resp.url
    if resp.status_code != 200:
        return (
            None,
            f"IAEA Nuclear Data Services returned HTTP {resp.status_code}.",
            query_url,
        )

    text = resp.text.strip()
    # The API signals "no data / invalid query" with a bare "0" or empty body.
    if text == "" or text == "0":
        return [], None, query_url

    reader = csv.reader(io.StringIO(text))
    rows = [r for r in reader if r]
    if len(rows) < 2:
        return [], None, query_url

    header = [h.strip() for h in rows[0]]
    records: List[Dict[str, Any]] = []
    for row in rows[1:]:
        if len(row) < len(header):
            row = row + [""] * (len(header) - len(row))
        records.append({header[i]: _coerce(row[i]) for i in range(len(header))})
    return records, None, query_url


@register_tool("IAEANuclideGroundState")
class IAEANuclideGroundState(BaseTool):
    """Ground-state properties of a nuclide from the IAEA Live Chart of Nuclides."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        nuclide = _normalize_nuclide(arguments.get("nuclide", ""))
        if nuclide is None:
            return error_payload(
                "Invalid or missing 'nuclide'. Use a mass+symbol label such as "
                "'60Co', 'Co-60', '235U' or '99mTc'."
            )
        records, err, url = _fetch({"fields": "ground_states", "nuclides": nuclide})
        if err is not None:
            return error_payload(err, nuclide=nuclide, query_url=url)
        if not records:
            return error_payload(
                f"No ground-state data found for nuclide '{nuclide}'. "
                "Check that the mass number and element symbol are valid.",
                nuclide=nuclide,
                query_url=url,
            )
        return {
            "status": "success",
            "nuclide": nuclide,
            "count": len(records),
            "records": records,
            "source": "IAEA Nuclear Data Services (Live Chart of Nuclides), ENSDF/AME evaluation",
            "query_url": url,
        }


@register_tool("IAEADecayRadiation")
class IAEADecayRadiation(BaseTool):
    """Discrete decay radiation emitted by a radionuclide (IAEA Live Chart)."""

    _RAD_ALIASES = {
        "gamma": "g",
        "g": "g",
        "beta-": "bm",
        "beta_minus": "bm",
        "bm": "bm",
        "beta+": "bp",
        "beta_plus": "bp",
        "ec": "bp",
        "bp": "bp",
        "alpha": "a",
        "a": "a",
        "electron": "e",
        "e": "e",
        "xray": "x",
        "x-ray": "x",
        "x": "x",
    }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        nuclide = _normalize_nuclide(arguments.get("nuclide", ""))
        if nuclide is None:
            return error_payload(
                "Invalid or missing 'nuclide'. Use a label such as '137Cs', "
                "'Co-60' or '241Am'."
            )
        rad_raw = str(arguments.get("rad_type", "g")).strip().lower()
        rad_type = self._RAD_ALIASES.get(rad_raw)
        if rad_type is None:
            return error_payload(
                f"Invalid 'rad_type' '{rad_raw}'. Allowed: g/gamma, bm/beta-, "
                "bp/beta+ (EC), a/alpha, e/electron, x/xray."
            )
        max_records = arguments.get("max_records", 100)
        try:
            max_records = int(max_records)
        except (TypeError, ValueError):
            max_records = 100
        if max_records < 1:
            max_records = 1

        records, err, url = _fetch(
            {"fields": "decay_rads", "nuclides": nuclide, "rad_types": rad_type}
        )
        if err is not None:
            return error_payload(err, nuclide=nuclide, query_url=url)
        if not records:
            return error_payload(
                f"No '{rad_type}' decay radiation found for '{nuclide}'. The "
                "nuclide may be stable or may not emit this radiation type.",
                nuclide=nuclide,
                rad_type=rad_type,
                query_url=url,
            )
        total = len(records)
        truncated = total > max_records
        return {
            "status": "success",
            "nuclide": nuclide,
            "rad_type": rad_type,
            "count": min(total, max_records),
            "total_available": total,
            "truncated": truncated,
            "records": records[:max_records],
            "source": "IAEA Nuclear Data Services (Live Chart of Nuclides), ENSDF evaluation",
            "query_url": url,
        }


@register_tool("IAEANuclearLevels")
class IAEANuclearLevels(BaseTool):
    """Excited nuclear energy levels of a nuclide (IAEA Live Chart)."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        nuclide = _normalize_nuclide(arguments.get("nuclide", ""))
        if nuclide is None:
            return error_payload(
                "Invalid or missing 'nuclide'. Use a label such as '12C', "
                "'Co-60' or '56Fe'."
            )
        max_records = arguments.get("max_records", 100)
        try:
            max_records = int(max_records)
        except (TypeError, ValueError):
            max_records = 100
        if max_records < 1:
            max_records = 1

        records, err, url = _fetch({"fields": "levels", "nuclides": nuclide})
        if err is not None:
            return error_payload(err, nuclide=nuclide, query_url=url)
        if not records:
            return error_payload(
                f"No nuclear level data found for '{nuclide}'. Check the mass "
                "number and element symbol.",
                nuclide=nuclide,
                query_url=url,
            )
        total = len(records)
        truncated = total > max_records
        return {
            "status": "success",
            "nuclide": nuclide,
            "count": min(total, max_records),
            "total_available": total,
            "truncated": truncated,
            "records": records[:max_records],
            "source": "IAEA Nuclear Data Services (Live Chart of Nuclides), ENSDF evaluation",
            "query_url": url,
        }


@register_tool("IAEAFissionYields")
class IAEAFissionYields(BaseTool):
    """Neutron-induced fission product yields for a fissioning nuclide (IAEA)."""

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        parent = _normalize_nuclide(arguments.get("parent", ""))
        if parent is None:
            return error_payload(
                "Invalid or missing 'parent'. Use a fissile/fissionable nuclide "
                "label such as '235U', 'U-238' or '239Pu'."
            )
        yield_raw = str(arguments.get("yield_type", "cumulative")).strip().lower()
        if yield_raw in ("cumulative", "cumulative_fy", "c"):
            field = "cumulative_fy"
        elif yield_raw in ("independent", "independent_fy", "i"):
            field = "independent_fy"
        else:
            return error_payload(
                f"Invalid 'yield_type' '{yield_raw}'. Allowed: 'cumulative' or "
                "'independent'."
            )
        max_records = arguments.get("max_records", 100)
        try:
            max_records = int(max_records)
        except (TypeError, ValueError):
            max_records = 100
        if max_records < 1:
            max_records = 1

        records, err, url = _fetch({"fields": field, "parents": parent})
        if err is not None:
            return error_payload(err, parent=parent, query_url=url)
        if not records:
            return error_payload(
                f"No {yield_raw} fission-yield data found for parent '{parent}'. "
                "Fission yields are tabulated only for fissionable nuclides.",
                parent=parent,
                query_url=url,
            )
        total = len(records)
        truncated = total > max_records
        return {
            "status": "success",
            "parent": parent,
            "yield_type": field,
            "count": min(total, max_records),
            "total_available": total,
            "truncated": truncated,
            "records": records[:max_records],
            "source": "IAEA Nuclear Data Services (Live Chart of Nuclides), evaluated fission yields",
            "query_url": url,
        }
