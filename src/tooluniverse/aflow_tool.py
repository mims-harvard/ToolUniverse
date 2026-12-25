"""
AFLOW Tool - AFLOW computed inorganic materials database.

Wraps the keyless AFLOW REST APIs for DFT-computed properties of inorganic
crystalline materials (3.5M+ compounds): formation enthalpy, band gap,
space group, relaxed geometry, density and electronic-structure summary.

- Search:  AFLUX summons API    https://aflow.org/API/aflux/
- Detail:  aflowlib entry JSON  https://aflowlib.duke.edu/<aurl-path>/aflowlib.json

No authentication required. AFLOW data is free for scientific, academic and
non-commercial use (Curtarolo et al., Comput. Mater. Sci. 58, 227 (2012)).
"""

import re
from typing import Dict, Any, List
import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

# Element symbol: one uppercase letter optionally followed by one lowercase.
_ELEMENT_RE = re.compile(r"^[A-Z][a-z]?$")
# AFLOW unique id: "aflow:" + 16 hex characters (also accepted bare).
_AUID_RE = re.compile(r"^(?:aflow:)?([0-9a-f]{16})$")

# Curated computed-property field set requested from AFLUX for every search
# row. A requested field that is null for an entry still returns the entry, so
# this never silently drops matches.
_SEARCH_FIELDS: List[str] = [
    "compound",
    "auid",
    "aurl",
    "species",
    "composition",
    "stoichiometry",
    "nspecies",
    "natoms",
    "spacegroup_relax",
    "spacegroup_orig",
    "Pearson_symbol_relax",
    "Bravais_lattice_relax",
    "geometry",
    "volume_cell",
    "volume_atom",
    "density",
    "Egap",
    "Egap_type",
    "enthalpy_formation_atom",
    "enthalpy_formation_cell",
    "energy_atom",
    "energy_cell",
    "valence_cell_std",
    "prototype",
    "dft_type",
]

_CATALOGS = {"icsd", "lib1", "lib2", "lib3"}


def _fmt_number(value: Any) -> str:
    """Format a numeric bound for an AFLUX matchbook (no scientific notation)."""
    if isinstance(value, bool):  # guard: bool is an int subclass
        raise ValueError("numeric bound must not be a boolean")
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        # AFLUX accepts plain decimal notation; trim a trailing ".0".
        text = repr(value)
        return text
    raise ValueError("numeric bound must be a number")


def _range_token(prop: str, low: Any, high: Any) -> str:
    """Build an AFLUX range matcher.

    low-only  -> prop(LOW*)      (>= LOW)
    high-only -> prop(*HIGH)     (<= HIGH)
    both      -> prop(LOW*,*HIGH)
    """
    if low is not None and high is not None:
        return f"{prop}({_fmt_number(low)}*,*{_fmt_number(high)})"
    if low is not None:
        return f"{prop}({_fmt_number(low)}*)"
    return f"{prop}(*{_fmt_number(high)})"


@register_tool("AFLOWTool")
class AFLOWTool(BaseTool):
    """Query AFLOW computed inorganic materials (search + full entry record)."""

    AFLUX_URL = "https://aflow.org/API/aflux/"
    ENTRY_HOST = "aflowlib.duke.edu"
    ENTRY_BASE = "https://aflowlib.duke.edu/"
    # (connect, read): aflow.org refused connections for a whole day in
    # December 2026, at 30 s a call.
    TIMEOUT = (5, 30)

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        name = self.tool_config.get("name", "")
        if name == "AFLOW_search_materials":
            return self._search(dict(arguments or {}))
        if name == "AFLOW_get_material":
            return self._get(dict(arguments or {}))
        return {"status": "error", "error": f"Unknown AFLOW tool: {name}"}

    # ------------------------------------------------------------------ search
    def _search(self, args: Dict[str, Any]) -> Dict[str, Any]:
        elements = args.get("elements")
        if isinstance(elements, str):
            elements = [e.strip() for e in elements.split(",") if e.strip()]
        if not isinstance(elements, list) or not elements:
            return {
                "status": "error",
                "error": "elements is required: a list of chemical symbols, e.g. ['Fe','O']",
            }
        for el in elements:
            if not isinstance(el, str) or not _ELEMENT_RE.match(el):
                return {
                    "status": "error",
                    "error": f"Invalid element symbol: {el!r} (expected e.g. 'Fe', 'O')",
                }

        matchers: List[str] = ["species(" + ",".join(elements) + ")"]

        nspecies = args.get("nspecies")
        if nspecies is not None:
            if (
                isinstance(nspecies, bool)
                or not isinstance(nspecies, int)
                or nspecies < 1
            ):
                return {
                    "status": "error",
                    "error": "nspecies must be a positive integer",
                }
            if nspecies < len(elements):
                return {
                    "status": "error",
                    "error": f"nspecies ({nspecies}) cannot be fewer than the "
                    f"{len(elements)} requested element(s)",
                }
            matchers.append(f"nspecies({nspecies})")

        spacegroup = args.get("spacegroup")
        if spacegroup is not None:
            if (
                isinstance(spacegroup, bool)
                or not isinstance(spacegroup, int)
                or not 1 <= spacegroup <= 230
            ):
                return {
                    "status": "error",
                    "error": "spacegroup must be an integer space-group number from 1 to 230",
                }
            matchers.append(f"spacegroup_relax({spacegroup})")

        bg_min = args.get("band_gap_min")
        bg_max = args.get("band_gap_max")
        if bg_min is not None or bg_max is not None:
            try:
                matchers.append(_range_token("Egap", bg_min, bg_max))
            except ValueError as exc:
                return {"status": "error", "error": f"band_gap bound invalid: {exc}"}

        fe_min = args.get("formation_energy_min")
        fe_max = args.get("formation_energy_max")
        if fe_min is not None or fe_max is not None:
            try:
                matchers.append(_range_token("enthalpy_formation_atom", fe_min, fe_max))
            except ValueError as exc:
                return {
                    "status": "error",
                    "error": f"formation_energy bound invalid: {exc}",
                }

        catalog = args.get("catalog")
        directives: List[str] = []
        if catalog is not None:
            if not isinstance(catalog, str) or catalog.lower() not in _CATALOGS:
                return {
                    "status": "error",
                    "error": "catalog must be one of: icsd, lib1, lib2, lib3",
                }
            directives.append(f"$catalog({catalog.lower()})")

        page = args.get("page", 1)
        page_size = args.get("page_size", 20)
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return {"status": "error", "error": "page must be an integer >= 1"}
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 100
        ):
            return {
                "status": "error",
                "error": "page_size must be an integer from 1 to 100",
            }
        directives.append(f"$paging({page},{page_size})")

        matchbook = ",".join(matchers + _SEARCH_FIELDS + directives)

        try:
            resp = requests.get(self.AFLUX_URL + "?" + matchbook, timeout=self.TIMEOUT)
            resp.raise_for_status()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (
                    "AFLOW AFLUX request timed out "
                    f"(connect {self.TIMEOUT[0]}s, read {self.TIMEOUT[1]}s)"
                ),
            }
        except requests.exceptions.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "?"
            return {"status": "error", "error": f"AFLOW AFLUX HTTP error {code}"}
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"AFLOW AFLUX request failed: {exc}"}

        text = resp.text
        try:
            data = resp.json()
        except ValueError:
            snippet = text.strip()[:200]
            if snippet.lower().startswith("lux fail"):
                return {
                    "status": "error",
                    "error": f"AFLUX rejected the query: {snippet}",
                }
            return {
                "status": "error",
                "error": f"AFLOW AFLUX returned non-JSON response: {snippet}",
            }
        if not isinstance(data, list):
            return {
                "status": "error",
                "error": "AFLOW AFLUX returned an unexpected payload",
            }

        has_more = len(data) == page_size
        return {
            "status": "success",
            "data": data,
            "count": len(data),
            "metadata": {
                "source": "AFLOW (aflowlib.org) AFLUX summons API",
                "query": matchbook,
                "page": page,
                "page_size": page_size,
                "returned": len(data),
                "has_more": has_more,
                "next_page": page + 1 if has_more else None,
                "total_available": None,
                "total_note": (
                    "AFLUX does not report a match total; has_more is true whenever a "
                    "full page was returned, so request next_page until a short page is seen."
                ),
            },
        }

    # ------------------------------------------------------------------ detail
    def _get(self, args: Dict[str, Any]) -> Dict[str, Any]:
        aurl = args.get("aurl")
        auid = args.get("auid")
        if bool(aurl) == bool(auid):
            return {
                "status": "error",
                "error": "Provide exactly one of aurl or auid",
            }

        if auid:
            if not isinstance(auid, str):
                return {"status": "error", "error": "auid must be a string"}
            m = _AUID_RE.match(auid.strip())
            if not m:
                return {
                    "status": "error",
                    "error": "auid must be 'aflow:' followed by 16 hex characters",
                }
            canonical = "aflow:" + m.group(1)
            resolved = self._resolve_auid(canonical)
            if resolved.get("status") == "error":
                return resolved
            aurl = resolved["aurl"]

        if not isinstance(aurl, str):
            return {"status": "error", "error": "aurl must be a string"}
        aurl = aurl.strip()
        # aurl form: aflowlib.duke.edu:AFLOWDATA/<...>
        if ":" not in aurl:
            return {
                "status": "error",
                "error": "aurl must look like 'aflowlib.duke.edu:AFLOWDATA/...'",
            }
        host, path = aurl.split(":", 1)
        if host != self.ENTRY_HOST:
            return {
                "status": "error",
                "error": f"Unsupported aurl host {host!r}; only {self.ENTRY_HOST} is served",
            }
        path = path.strip("/")
        if not path.startswith("AFLOWDATA/"):
            return {
                "status": "error",
                "error": "aurl path must start with 'AFLOWDATA/'",
            }
        url = self.ENTRY_BASE + path + "/aflowlib.json"

        try:
            resp = requests.get(url, timeout=self.TIMEOUT)
            resp.raise_for_status()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (
                    "AFLOW entry request timed out "
                    f"(connect {self.TIMEOUT[0]}s, read {self.TIMEOUT[1]}s)"
                ),
            }
        except requests.exceptions.HTTPError as exc:
            code = exc.response.status_code if exc.response is not None else "?"
            return {"status": "error", "error": f"AFLOW entry HTTP error {code}"}
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"AFLOW entry request failed: {exc}"}

        try:
            record = resp.json()
        except ValueError:
            snippet = resp.text.strip()[:200]
            return {
                "status": "error",
                "error": f"AFLOW entry has no JSON record ({snippet})",
            }
        if not isinstance(record, dict) or not record:
            return {
                "status": "error",
                "error": "AFLOW entry record is empty or malformed",
            }

        return {
            "status": "success",
            "data": record,
            "metadata": {
                "source": "AFLOW (aflowlib.org) entry record",
                "aurl": aurl,
                "entry_url": url,
            },
        }

    def _resolve_auid(self, canonical_auid: str) -> Dict[str, Any]:
        matchbook = f"auid('{canonical_auid}'),aurl,compound"
        try:
            resp = requests.get(self.AFLUX_URL + "?" + matchbook, timeout=self.TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": (
                    "AFLOW AUID lookup timed out "
                    f"(connect {self.TIMEOUT[0]}s, read {self.TIMEOUT[1]}s)"
                ),
            }
        except requests.exceptions.RequestException as exc:
            return {"status": "error", "error": f"AFLOW AUID lookup failed: {exc}"}
        except ValueError:
            return {"status": "error", "error": "AFLOW AUID lookup returned non-JSON"}
        if not isinstance(data, list) or not data:
            return {
                "status": "error",
                "error": f"No AFLOW entry found for {canonical_auid}",
            }
        aurl = data[0].get("aurl")
        if not aurl:
            return {
                "status": "error",
                "error": f"AFLOW entry for {canonical_auid} has no aurl",
            }
        return {"status": "success", "aurl": aurl}
