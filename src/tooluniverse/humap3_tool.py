"""
hu.MAP 3.0 Tool

Access to hu.MAP 3.0, a proteome-wide map of human protein complexes inferred
by machine learning from large-scale mass-spectrometry protein-protein
interaction data (over 25,000 experiments). hu.MAP 3.0 reports 15,326 predicted
complexes, each with a confidence score (1 = highest confidence) and its member
proteins as UniProt accessions and gene names.

hu.MAP is complementary to curated/experimental resources: whereas CORUM and
the EBI Complex Portal record individually curated complexes, hu.MAP is a
data-driven prediction across the whole proteome, so it covers many complexes
that have no manual annotation. Confidence reflects the strength of the
supporting interaction evidence, not manual curation.

The hu.MAP 3.0 site is a static download page with no query API, so this tool
downloads the complete complex-membership table once
(hu.MAP3.0_complexes_wConfidenceScores..._wGenenames CSV, ~1.3 MB), caches it on
disk, and answers all queries locally from the cached table.

Website / download: https://humap3.proteincomplexes.org/
Reference: Drew, Wallingford & Marcotte, hu.MAP 3.0 (bioRxiv 2024).
"""

import csv
import os
import tempfile
import threading
from typing import Any, Dict, List, Optional

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

_DOWNLOAD_URL = (
    "https://humap3.proteincomplexes.org/static/downloads/humap3/"
    "hu.MAP3.0_complexes_wConfidenceScores_total15326_wGenenames_20240922.csv"
)
_CACHE_PATH = os.path.join(tempfile.gettempdir(), "tooluniverse_humap3_complexes.csv")
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Module-level caches, built once per process under a lock.
_COMPLEXES: Optional[Dict[str, Dict[str, Any]]] = None
_GENE_INDEX: Optional[Dict[str, List[str]]] = None
_UNIPROT_INDEX: Optional[Dict[str, List[str]]] = None
_LOAD_LOCK = threading.Lock()


def _download(timeout: int) -> None:
    resp = requests.get(
        _DOWNLOAD_URL,
        headers={"User-Agent": _BROWSER_UA},
        timeout=timeout,
        stream=True,
    )
    resp.raise_for_status()
    tmp = _CACHE_PATH + ".part"
    with open(tmp, "wb") as fh:
        for chunk in resp.iter_content(chunk_size=1 << 16):
            if chunk:
                fh.write(chunk)
    # A challenge/error page would not start with the expected CSV header; drop
    # it rather than cache a bad file for every later call to read.
    with open(tmp, "r", encoding="utf-8", errors="replace") as fh:
        header = fh.readline().strip()
    if not header.lower().startswith("humap3_id"):
        os.remove(tmp)
        raise RuntimeError("downloaded file is not the expected hu.MAP 3.0 CSV")
    os.replace(tmp, _CACHE_PATH)


def _load(timeout: int) -> None:
    """Load and index the hu.MAP 3.0 complex table (once per process)."""
    global _COMPLEXES, _GENE_INDEX, _UNIPROT_INDEX
    if _COMPLEXES is not None:
        return
    with _LOAD_LOCK:
        if _COMPLEXES is not None:
            return
        if not os.path.exists(_CACHE_PATH) or os.path.getsize(_CACHE_PATH) == 0:
            _download(timeout)

        complexes: Dict[str, Dict[str, Any]] = {}
        gene_index: Dict[str, List[str]] = {}
        uniprot_index: Dict[str, List[str]] = {}
        with open(_CACHE_PATH, "r", encoding="utf-8", errors="replace") as fh:
            reader = csv.DictReader(fh)
            for row in reader:
                cid = (row.get("HuMAP3_ID") or "").strip()
                if not cid:
                    continue
                uniprots = [u for u in (row.get("Uniprot_ACCs") or "").split() if u]
                genes = [g for g in (row.get("genenames") or "").split() if g]
                conf_raw = (row.get("ComplexConfidence") or "").strip()
                try:
                    confidence: Any = int(conf_raw)
                except ValueError:
                    try:
                        confidence = float(conf_raw)
                    except ValueError:
                        confidence = conf_raw
                complexes[cid] = {
                    "complex_id": cid,
                    "confidence": confidence,
                    "uniprot_accessions": uniprots,
                    "genes": genes,
                    "n_subunits": len(uniprots),
                }
                for g in genes:
                    gene_index.setdefault(g.upper(), []).append(cid)
                for u in uniprots:
                    uniprot_index.setdefault(u.upper(), []).append(cid)

        _COMPLEXES = complexes
        _GENE_INDEX = gene_index
        _UNIPROT_INDEX = uniprot_index


@register_tool("HuMAP3Tool")
class HuMAP3Tool(BaseTool):
    """Query hu.MAP 3.0 predicted human protein complexes from the cached table.

    One class serves three operations, selected through ``fields.operation``:
      - ``get_complexes_by_gene``    : complexes containing a gene symbol
      - ``get_complexes_by_protein`` : complexes containing a UniProt accession
      - ``get_complex``              : members of one complex by its hu.MAP id
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_complexes_by_gene"
        )

    def _ensure_loaded(self) -> Optional[Dict[str, Any]]:
        try:
            _load(self.timeout)
            return None
        except requests.exceptions.Timeout:
            return {"status": "error", "error": f"Timeout after {self.timeout}s"}
        except requests.exceptions.RequestException as err:
            return {"status": "error", "error": f"Download failed: {err}"}
        except (OSError, RuntimeError) as err:
            return {
                "status": "error",
                "error": f"Could not load hu.MAP 3.0 data: {err}",
            }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = self.operation
        if operation == "get_complexes_by_gene":
            return self._by_gene(arguments)
        if operation == "get_complexes_by_protein":
            return self._by_protein(arguments)
        if operation == "get_complex":
            return self._get_complex(arguments)
        return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _by_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene = arguments.get("gene")
        if not gene or not str(gene).strip():
            return {"status": "error", "error": "Missing required parameter: gene"}
        err = self._ensure_loaded()
        if err:
            return err
        ids = _GENE_INDEX.get(str(gene).strip().upper(), [])
        data = [_COMPLEXES[i] for i in ids]
        return {
            "status": "success",
            "gene": str(gene).strip(),
            "count": len(data),
            "data": data,
        }

    def _by_protein(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        accession = arguments.get("uniprot_accession")
        if not accession or not str(accession).strip():
            return {
                "status": "error",
                "error": "Missing required parameter: uniprot_accession",
            }
        err = self._ensure_loaded()
        if err:
            return err
        ids = _UNIPROT_INDEX.get(str(accession).strip().upper(), [])
        data = [_COMPLEXES[i] for i in ids]
        return {
            "status": "success",
            "uniprot_accession": str(accession).strip(),
            "count": len(data),
            "data": data,
        }

    def _get_complex(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        complex_id = arguments.get("complex_id")
        if not complex_id or not str(complex_id).strip():
            return {
                "status": "error",
                "error": "Missing required parameter: complex_id",
            }
        err = self._ensure_loaded()
        if err:
            return err
        row = _COMPLEXES.get(str(complex_id).strip())
        if row is None:
            return {
                "status": "error",
                "error": f"No hu.MAP 3.0 complex found for id '{complex_id}'",
            }
        return {"status": "success", "data": row}
