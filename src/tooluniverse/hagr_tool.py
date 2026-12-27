"""HAGR (Human Ageing Genomic Resources) tools for ToolUniverse.

HAGR (https://genomics.senescence.info) publishes several manually-curated
ageing/longevity databases as downloadable, publicly-licensed data files over
HTTPS. There is no query API, so these tools fetch the relevant dataset zip
once, cache the parsed records in-process for the life of the Python process,
and answer each call by filtering the cached table client-side.

Datasets wrapped here (the net-new ones, i.e. those not already covered by the
OpenGenes aging-gene tools):

* AnAge   -- animal ageing & longevity: maximum lifespan, taxonomy, and
             life-history traits (metabolic rate, body mass, maturity, etc.).
             https://genomics.senescence.info/species/dataset.zip
* CellAge -- genes experimentally shown to drive or inhibit cellular
             senescence.  https://genomics.senescence.info/cells/cellAge.zip
* DrugAge -- compounds/drugs reported to extend lifespan in model organisms.
             https://genomics.senescence.info/drugs/dataset.zip

Human ageing-associated *genes* are intentionally NOT wrapped here: the
OpenGenes_get_gene / OpenGenes_search_genes tools already provide that lookup.
"""

from __future__ import annotations

import csv
import io
import re
import threading
import zipfile
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .species_forms import COMMON_OR_SCIENTIFIC, find_species, species_params
from .tool_registry import register_tool

_BASE = "https://genomics.senescence.info"
_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)

# dataset-name -> (zip url, member filename inside the zip, delimiter)
_DATASETS = {
    "anage": (f"{_BASE}/species/dataset.zip", "anage_data.txt", "\t"),
    "cellage": (f"{_BASE}/cells/cellAge.zip", "cellage3.tsv", "\t"),
    "drugage": (f"{_BASE}/drugs/dataset.zip", "drugage.csv", ","),
}

# in-process cache: dataset-name -> list[dict] (one dict per data row, all
# columns preserved). Downloaded at most once per process.
_CACHE: Dict[str, List[Dict[str, Any]]] = {}
_LOCK = threading.Lock()

# default cap on how many matching rows a search returns (disclosed in schema).
_DEFAULT_LIMIT = 200
_MAX_LIMIT = 1000


class _LoadError(Exception):
    """Internal: dataset could not be downloaded/parsed."""


def _load_dataset(name: str) -> List[Dict[str, Any]]:
    """Download (once) and parse a HAGR dataset into a list of row dicts.

    Every column is preserved; empty strings become None. Raises _LoadError on
    any network/parse failure so callers can convert it to an error dict.
    """
    cached = _CACHE.get(name)
    if cached is not None:
        return cached
    with _LOCK:
        cached = _CACHE.get(name)
        if cached is not None:
            return cached
        url, member, delim = _DATASETS[name]
        try:
            resp = requests.get(url, headers={"User-Agent": _UA}, timeout=30)
            resp.raise_for_status()
        except requests.exceptions.Timeout as exc:  # pragma: no cover
            raise _LoadError(f"Timeout downloading {name} dataset") from exc
        except requests.exceptions.RequestException as exc:
            raise _LoadError(f"Download failed for {name}: {exc}") from exc
        try:
            zf = zipfile.ZipFile(io.BytesIO(resp.content))
            text = zf.read(member).decode("utf-8-sig", errors="replace")
        except Exception as exc:
            raise _LoadError(f"Could not parse {name} archive: {exc}") from exc
        rows: List[Dict[str, Any]] = []
        reader = csv.reader(io.StringIO(text), delimiter=delim)
        header: Optional[List[str]] = None
        for fields in reader:
            if header is None:
                header = [h.strip() for h in fields]
                continue
            if not any(f.strip() for f in fields):
                continue
            row = {
                header[i]: (fields[i].strip() or None)
                for i in range(min(len(header), len(fields)))
            }
            rows.append(row)
        _CACHE[name] = rows
        return rows


def _pubchem_synonyms(name: str) -> Optional[set]:
    """Lower-case names PubChem lists for a compound; None if it did not answer."""
    try:
        resp = requests.post(
            "https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/synonyms/JSON",
            data={"name": name},
            timeout=20,
        )
        if resp.status_code == 404:
            return set()
        resp.raise_for_status()
        entries = resp.json()["InformationList"]["Information"]
    except (requests.exceptions.RequestException, ValueError, KeyError, TypeError):
        return None
    return {s.strip().lower() for e in entries for s in e.get("Synonym") or []}


@register_tool("HAGRTool")
class HAGRTool(BaseTool):
    """Multi-operation wrapper over the downloadable HAGR ageing datasets."""

    def __init__(self, tool_config):
        super().__init__(tool_config)
        self.fields = tool_config.get("fields") or {}

    @species_params(species=COMMON_OR_SCIENTIFIC(dog="Canis familiaris"))
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.fields.get("operation")
        try:
            if operation == "anage_species":
                return self._anage_species(arguments)
            if operation == "cellage_gene":
                return self._cellage_gene(arguments)
            if operation == "drugage_compound":
                return self._drugage_compound(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {operation}",
            }
        except _LoadError as exc:
            return {"status": "error", "error": str(exc)}
        except Exception as exc:  # defensive: never raise out of run()
            return {"status": "error", "error": f"Unexpected error: {exc}"}

    # -- AnAge: animal ageing & longevity -------------------------------- #
    def _anage_species(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        species = (arguments.get("species") or "").strip()
        if not species:
            return {
                "status": "error",
                "error": "Missing required parameter: species",
            }
        rows = _load_dataset("anage")
        target = " ".join(species.lower().split())
        # 'mouse' names 104 animals here and usually means one of them.
        usual = find_species(species)
        usual_name = (usual.scientific if usual else "").lower()
        usual_name = usual_name.replace("canis lupus familiaris", "canis familiaris")
        meant = []
        exact = []
        common = []
        for r in rows:
            genus = (r.get("Genus") or "").lower()
            sp = (r.get("Species") or "").lower()
            binomial = f"{genus} {sp}".strip()
            if binomial == target:
                exact.append(r)
            elif binomial == usual_name:
                meant.append(r)
            elif target in (r.get("Common name") or "").lower():
                common.append(r)
        # "mouse" is inside "Mousebird": put the names that contain the word
        # itself first, the shortest (least specific) name leading.
        word = re.compile(rf"\b{re.escape(target)}\b")
        common.sort(
            key=lambda r: (
                (r.get("Common name") or "").lower() != target,
                not word.search((r.get("Common name") or "").lower()),
                len(r.get("Common name") or ""),
            )
        )
        matches = exact or meant + common
        if not matches:
            return {
                "status": "error",
                "error": (
                    f"No AnAge record for '{species}'. Provide a binomial name "
                    "(e.g. 'Homo sapiens') or a common name substring."
                ),
            }
        return {
            "status": "success",
            "matched_by": "binomial" if exact else "common_name",
            **(
                {
                    "note": (
                        f"'{species}' usually means {usual.scientific}, listed "
                        f"first; the common names of the other {len(common)} "
                        "records contain the word. Give a binomial name for one "
                        "species."
                    )
                }
                if common and meant and not exact
                else {}
            ),
            "match_count": len(matches),
            "records": matches,
        }

    # -- CellAge: cellular-senescence genes ------------------------------ #
    def _cellage_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        symbol = (arguments.get("symbol") or "").strip()
        if not symbol:
            return {
                "status": "error",
                "error": "Missing required parameter: symbol",
            }
        rows = _load_dataset("cellage")
        sym = symbol.lower()
        matches = [r for r in rows if (r.get("Gene symbol") or "").lower() == sym]
        if not matches:
            return {
                "status": "error",
                "error": f"No CellAge senescence record for gene '{symbol}'.",
            }
        return {
            "status": "success",
            "symbol": matches[0].get("Gene symbol"),
            "match_count": len(matches),
            "records": matches,
        }

    # -- DrugAge: longevity-promoting compounds -------------------------- #
    def _drugage_compound(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        compound = (arguments.get("compound") or "").strip()
        if not compound:
            return {
                "status": "error",
                "error": "Missing required parameter: compound",
            }
        limit = arguments.get("limit")
        if limit is None:
            limit = _DEFAULT_LIMIT
        try:
            limit = int(limit)
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit must be an integer"}
        limit = max(1, min(limit, _MAX_LIMIT))

        rows = _load_dataset("drugage")
        needle = compound.lower()
        matches = [r for r in rows if needle in (r.get("compound_name") or "").lower()]
        matched_name = None
        synonyms_checked = True
        if not matches:
            # DrugAge files a compound under one name: rapamycin, not sirolimus.
            synonyms = _pubchem_synonyms(compound)
            synonyms_checked = synonyms is not None
            matches = [
                r
                for r in rows
                if (r.get("compound_name") or "").strip().lower() in (synonyms or ())
            ]
            if matches:
                matched_name = matches[0].get("compound_name")
        total = len(matches)
        if total == 0:
            return {
                "status": "error",
                "error": f"No DrugAge entries matching compound '{compound}'"
                + (
                    " or its PubChem synonyms."
                    if synonyms_checked
                    else ". Its synonyms could not be looked up; try another name."
                ),
            }
        return {
            "status": "success",
            **({"matched_synonym": matched_name} if matched_name else {}),
            "total_matches": total,
            "returned": min(total, limit),
            "truncated": total > limit,
            "records": matches[:limit],
        }
