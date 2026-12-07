# mona_tool.py
"""
MoNA (MassBank of North America) REST API tool for ToolUniverse.

MoNA (https://mona.fiehnlab.ucdavis.edu) is a metabolomics mass spectral
repository hosting ~3.6 million MS and MS/MS spectra aggregated from many
source libraries (MassBank, GNPS, ReSpect, Fiehn HILIC, and others). Each
record carries a peak list, a SPLASH hash, computed spectral entropy, rich
instrument/chromatography metadata, and the resolved compound (names, InChI,
InChIKey, formula, adduct m/z table).

MoNA's search REST API uses spring-filter query syntax (the older RSQL
``=q=`` / ``==`` form is no longer accepted).

API: https://mona.fiehnlab.ucdavis.edu/rest
No authentication required. Free for academic use.
"""

import requests
from typing import Dict, Any, List
from .base_tool import BaseTool
from .tool_registry import register_tool

MONA_BASE_URL = "https://mona.fiehnlab.ucdavis.edu/rest"

# Peak lists can contain thousands of fragments; cap what we return and
# disclose the full count so the caller knows the response is truncated.
MAX_PEAKS = 150
MAX_PAGE_SIZE = 50

_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("MoNATool")
class MoNATool(BaseTool):
    """
    Tool for querying the MoNA (MassBank of North America) spectral repository.

    Supports full-text/structured spectral search (spring-filter syntax),
    retrieval of a single spectrum record by MoNA accession, and counting the
    spectra that match a query. No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "search_spectra"
        )

    # ------------------------------------------------------------------ #
    # dispatch                                                           #
    # ------------------------------------------------------------------ #
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the MoNA API call."""
        try:
            op = self.operation
            if op == "search_spectra":
                return self._search_spectra(arguments)
            if op == "get_spectrum":
                return self._get_spectrum(arguments)
            if op == "count_spectra":
                return self._count_spectra(arguments)
            return {"status": "error", "error": f"Unknown operation: {op}"}
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"MoNA API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to MoNA API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"MoNA API HTTP error: {e.response.status_code}",
            }
        except ValueError as e:
            return {
                "status": "error",
                "error": f"Failed to parse MoNA API response: {str(e)}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying MoNA: {str(e)}",
            }

    # ------------------------------------------------------------------ #
    # query building                                                     #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _sanitize(value: str) -> str:
        """Strip single quotes so a value cannot break the spring-filter string."""
        return str(value).replace("'", " ").strip()

    def _build_query(self, arguments: Dict[str, Any]):
        """
        Build a spring-filter query from convenience arguments, or pass the
        caller's raw query through unchanged.

        Returns (query_string, error_dict_or_None).
        """
        raw = arguments.get("query")
        if raw:
            return str(raw), None

        clauses: List[str] = []
        name = arguments.get("compound_name")
        if name:
            clauses.append(f"compound.names.name:'{self._sanitize(name)}'")
        inchikey = arguments.get("inchikey")
        if inchikey:
            # The direct compound.inchiKey field is unindexed and times out;
            # query it through the compound metaData instead.
            clauses.append(
                "compound.metaData.name:'InChIKey' and "
                f"compound.metaData.value:'{self._sanitize(inchikey)}'"
            )
        formula = arguments.get("molecular_formula")
        if formula:
            clauses.append(
                "compound.metaData.name:'molecular formula' and "
                f"compound.metaData.value:'{self._sanitize(formula)}'"
            )

        if not clauses:
            return None, {
                "status": "error",
                "error": (
                    "Provide at least one of: query (raw spring-filter string), "
                    "compound_name, inchikey, or molecular_formula."
                ),
            }
        return " and ".join(clauses), None

    # ------------------------------------------------------------------ #
    # helpers                                                            #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _metadata_dict(entries) -> Dict[str, Any]:
        """Flatten a MoNA metaData list of {name, value, category} into name->value."""
        out: Dict[str, Any] = {}
        for m in entries or []:
            if isinstance(m, dict) and m.get("name") is not None:
                out[m["name"]] = m.get("value")
        return out

    @classmethod
    def _summarize_compound(cls, spec: Dict[str, Any]) -> Dict[str, Any]:
        compounds = spec.get("compound") or []
        comp = compounds[0] if compounds else {}
        cmeta = cls._metadata_dict(comp.get("metaData"))
        names = [n.get("name") for n in comp.get("names", []) if n.get("name")]
        return {
            "names": names,
            "inchikey": comp.get("inchiKey") or cmeta.get("InChIKey"),
            "molecular_formula": cmeta.get("molecular formula"),
            "smiles": cmeta.get("SMILES"),
            "total_exact_mass": cmeta.get("total exact mass")
            or cmeta.get("exact mass"),
            "cas": cmeta.get("cas"),
        }

    @staticmethod
    def _peak_count(spectrum: str) -> int:
        if not spectrum:
            return 0
        return len([p for p in spectrum.split() if ":" in p])

    def _summarize_spectrum(self, spec: Dict[str, Any]) -> Dict[str, Any]:
        """Lightweight record for list results (peak list intentionally omitted)."""
        meta = self._metadata_dict(spec.get("metaData"))
        library = spec.get("library") or {}
        splash = spec.get("splash") or {}
        return {
            "id": spec.get("id"),
            "accession": meta.get("accession"),
            "compound": self._summarize_compound(spec),
            "precursor_mz": meta.get("precursor m/z"),
            "precursor_type": meta.get("precursor type"),
            "ionization_mode": meta.get("ionization mode"),
            "ms_level": meta.get("ms level"),
            "instrument_type": meta.get("instrument type"),
            "collision_energy": meta.get("collision energy"),
            "spectral_entropy": meta.get("spectral entropy"),
            "library": library.get("library"),
            "splash": splash.get("splash"),
            "n_peaks": self._peak_count(spec.get("spectrum", "")),
        }

    @classmethod
    def _parse_peaks(cls, spectrum: str):
        """Parse the 'mz:intensity mz:intensity ...' string into sorted peaks."""
        peaks = []
        for token in (spectrum or "").split():
            if ":" not in token:
                continue
            mz_s, _, inten_s = token.partition(":")
            try:
                peaks.append({"mz": float(mz_s), "intensity": float(inten_s)})
            except ValueError:
                continue
        return peaks

    # ------------------------------------------------------------------ #
    # operations                                                         #
    # ------------------------------------------------------------------ #
    def _search_spectra(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query, err = self._build_query(arguments)
        if err:
            return err

        size = arguments.get("size")
        size = 10 if size is None else max(1, min(int(size), MAX_PAGE_SIZE))
        page = arguments.get("page")
        page = 0 if page is None else max(0, int(page))

        response = requests.get(
            f"{MONA_BASE_URL}/spectra/search",
            params={"query": query, "size": size, "page": page},
            headers={"User-Agent": _UA},
            timeout=self.timeout,
        )
        if response.status_code == 400:
            return {
                "status": "error",
                "error": (
                    "MoNA rejected the query (spring-filter syntax). "
                    f"Server message: {response.text[:300]}"
                ),
            }
        response.raise_for_status()
        raw = response.json()
        if not isinstance(raw, list):
            return {
                "status": "error",
                "error": "Unexpected MoNA response (expected a list of spectra).",
            }

        results = [self._summarize_spectrum(s) for s in raw]

        # Total matches for the query (independent of the returned page).
        total = None
        try:
            cresp = requests.get(
                f"{MONA_BASE_URL}/spectra/search/count",
                params={"query": query},
                headers={"User-Agent": _UA},
                timeout=self.timeout,
            )
            if cresp.status_code == 200:
                total = int(cresp.text)
        except (requests.exceptions.RequestException, ValueError):
            total = None

        return {
            "status": "success",
            "data": {
                "query": query,
                "total_matches": total,
                "returned": len(results),
                "page": page,
                "spectra": results,
            },
            "metadata": {
                "source": "MoNA (MassBank of North America)",
                "endpoint": "search_spectra",
                "note": "Peak lists omitted from search results; call get_spectrum by id for peaks.",
            },
        }

    def _get_spectrum(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        spectrum_id = (
            arguments.get("spectrum_id")
            or arguments.get("id")
            or arguments.get("accession")
            or ""
        )
        if not spectrum_id:
            return {
                "status": "error",
                "error": "spectrum_id parameter is required (e.g., 'WA000952').",
            }

        response = requests.get(
            f"{MONA_BASE_URL}/spectra/{spectrum_id}",
            headers={"User-Agent": _UA},
            timeout=self.timeout,
        )
        if response.status_code == 404:
            return {
                "status": "error",
                "error": f"No MoNA spectrum found for id '{spectrum_id}'.",
            }
        response.raise_for_status()
        raw = response.json()
        if not isinstance(raw, dict) or not raw.get("id"):
            return {
                "status": "error",
                "error": f"No MoNA spectrum found for id '{spectrum_id}'.",
            }

        meta = self._metadata_dict(raw.get("metaData"))
        all_peaks = self._parse_peaks(raw.get("spectrum", ""))
        n_peaks = len(all_peaks)
        top_peaks = sorted(all_peaks, key=lambda p: p["intensity"], reverse=True)[
            :MAX_PEAKS
        ]
        library = raw.get("library") or {}
        submitter = raw.get("submitter") or {}
        splash = raw.get("splash") or {}

        record = {
            "id": raw.get("id"),
            "compound": self._summarize_compound(raw),
            "inchi": (raw.get("compound") or [{}])[0].get("inchi"),
            "metadata": meta,
            "n_peaks": n_peaks,
            "peaks_returned": len(top_peaks),
            "peaks_truncated": n_peaks > len(top_peaks),
            "peaks": top_peaks,
            "splash": splash.get("splash"),
            "library": library.get("library"),
            "library_link": library.get("link"),
            "submitter_institution": submitter.get("institution"),
            "tags": [t.get("text") for t in raw.get("tags", []) if t.get("text")],
            "score": raw.get("score"),
        }

        return {
            "status": "success",
            "data": record,
            "metadata": {
                "source": "MoNA (MassBank of North America)",
                "endpoint": "get_spectrum",
                "query": spectrum_id,
                "note": (
                    f"Peaks capped at top {MAX_PEAKS} by intensity; "
                    "n_peaks is the full count."
                    if record["peaks_truncated"]
                    else "Full peak list returned."
                ),
            },
        }

    def _count_spectra(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        query, err = self._build_query(arguments)
        if err:
            return err

        response = requests.get(
            f"{MONA_BASE_URL}/spectra/search/count",
            params={"query": query},
            headers={"User-Agent": _UA},
            timeout=self.timeout,
        )
        if response.status_code == 400:
            return {
                "status": "error",
                "error": (
                    "MoNA rejected the query (spring-filter syntax). "
                    f"Server message: {response.text[:300]}"
                ),
            }
        response.raise_for_status()
        try:
            count = int(response.text)
        except ValueError:
            return {
                "status": "error",
                "error": f"MoNA returned a non-numeric count: {response.text[:100]}",
            }

        return {
            "status": "success",
            "data": {"query": query, "count": count},
            "metadata": {
                "source": "MoNA (MassBank of North America)",
                "endpoint": "count_spectra",
            },
        }
