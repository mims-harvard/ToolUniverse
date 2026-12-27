"""
PHI-base Tool

Provides access to PHI-base (the Pathogen-Host Interactions database), a
manually curated catalogue of genes experimentally shown to affect the outcome
of pathogen-host interactions. Each record ties a pathogen gene to the mutant
phenotype observed when it is disrupted (for example ``loss of pathogenicity``
or ``reduced virulence``), the host and disease studied, and the supporting
publication. The dataset spans bacterial, fungal, protist, and other pathogens;
the bacterial subset (e.g. Salmonella enterica, Pseudomonas aeruginosa, Vibrio
cholerae) makes PHI-base a primary source of experimentally validated bacterial
virulence / pathogenicity determinants. Filter by pathogen species to scope to
bacteria.

PHI-base publishes its curated release as a single structured CSV in the
``PHI-base/data`` GitHub repository; the live website is a JavaScript app with
no public query API. This tool therefore downloads the current release CSV once
(``phi-base_current.csv``, ~17 MB, ~24k curated records), caches it on disk, and
answers all queries locally from the cached table.

Website: http://www.phi-base.org/
Data: https://github.com/PHI-base/data  (CC BY 4.0)
No authentication required.

Reference: Urban et al., Nucleic Acids Research, 2022 (PMID: 34788826)
"""

import csv
import os
import tempfile
import threading
from typing import Dict, Any, List, Optional

import requests
from requests.adapters import HTTPAdapter

from .base_tool import BaseTool
from .bounded_retry import BoundedRetry
from .tool_registry import register_tool


# The current curated release is served from the PHI-base/data repo. The raw
# GitHub host is stable and avoids the website's JS-only interface.
_DOWNLOAD_URLS = [
    "https://raw.githubusercontent.com/PHI-base/data/master/releases/phi-base_current.csv",
]
_CACHE_PATH = os.path.join(tempfile.gettempdir(), "tooluniverse_phibase_current.csv")
_BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux aarch64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

# Source CSV column name -> record field returned to the caller. This is the
# curated, scientifically meaningful subset of PHI-base's ~80 columns. The
# columns left out are genuine curation bookkeeping (entered_by, batch number,
# curation date, PDF filenames, free-text comments, curator organisation),
# the fungal-specific phenotype breakdown (penetration / spore columns) and the
# anti-infective chemistry block; everything a reader needs to interpret a
# pathogen-host interaction record is carried here. The selection is documented
# in each tool description so callers know what is returned.
#
# The pathogen is given at BOTH the species level (pathogen_species /
# pathogen_taxid) and the experimental strain level (pathogen_strain /
# pathogen_strain_taxid). A PHI-base virulence record is strain-specific -- the
# same gene can behave differently in Salmonella Typhimurium SL1344 vs LT2 --
# so the strain is kept beside the species rather than collapsed into it. The
# interaction outcome is carried on both sides: mutant_phenotype is the
# pathogen's phenotype when the gene is disrupted, while interaction_phenotype
# and host_response are the host-side outcome of that interaction.
_FIELD_MAP = [
    ("PHI_MolConn_ID", "phi_base_id"),
    ("Record ID", "record_id"),
    ("Gene_name", "gene_name"),
    ("ProteinID", "protein_id"),
    ("GeneLocusID", "gene_locus_id"),
    ("Pathogen_species", "pathogen_species"),
    ("Pathogen_NCBI_species_Taxonomy ID", "pathogen_taxid"),
    ("Experimental_strain", "pathogen_strain"),
    ("Pathogen_NCBI_strain_Taxonomy_ID", "pathogen_strain_taxid"),
    ("Experimental_host_species", "host_species"),
    ("Host_NCBI_Taxonomy_ID", "host_taxid"),
    ("Disease_name", "disease"),
    ("Function", "function"),
    ("GO_annotation", "go_annotation"),
    ("Pathway_secretion_systems", "secretion_system"),
    ("Phenotype_of_mutant", "mutant_phenotype"),
    ("Interaction phenotype", "interaction_phenotype"),
    ("Host_response", "host_response"),
    ("Experimental_evidence", "experimental_evidence"),
    ("Multiple_mutation", "multiple_mutation"),
    ("Literature_ID", "pubmed_id"),
    ("DOI", "doi"),
]

_ROWS: Optional[List[Dict[str, str]]] = None  # cached records (loaded once/process)
_LOAD_LOCK = threading.Lock()

DEFAULT_RECORD_LIMIT = 200


def _session() -> requests.Session:
    """A session that retries the transient failures a large download hits."""
    session = requests.Session()
    retry = BoundedRetry(
        total=3,
        status_forcelist=[429, 500, 502, 503, 504],
        backoff_factor=0.5,
        allowed_methods=frozenset(["GET"]),
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


def _download_csv(timeout: int) -> None:
    """Download the PHI-base release CSV to the on-disk cache."""
    last_err: Optional[Exception] = None
    session = _session()
    for url in _DOWNLOAD_URLS:
        try:
            resp = session.get(
                url,
                headers={"User-Agent": _BROWSER_UA},
                timeout=timeout,
                stream=True,
            )
            resp.raise_for_status()
            with open(_CACHE_PATH, "wb") as fh:
                for chunk in resp.iter_content(chunk_size=1 << 20):
                    if chunk:
                        fh.write(chunk)
            # A challenge page or error body would lack the PHI-base header;
            # validate here and drop the bad cache so the next call retries
            # instead of reading a corrupt file.
            with open(_CACHE_PATH, encoding="utf-8-sig", newline="") as fh:
                header = fh.readline()
            if "PHI_MolConn_ID" not in header:
                os.remove(_CACHE_PATH)
                raise RuntimeError("downloaded file is not the PHI-base CSV")
            return
        except (requests.RequestException, OSError, RuntimeError) as err:
            last_err = err
    raise RuntimeError(f"Could not download the PHI-base dataset: {last_err}")


def _load_rows(timeout: int = 180) -> List[Dict[str, str]]:
    """Load (and cache) the PHI-base release CSV as a list of record dicts."""
    global _ROWS
    if _ROWS is not None:
        return _ROWS
    with _LOAD_LOCK:
        if _ROWS is not None:
            return _ROWS
        if not os.path.exists(_CACHE_PATH) or os.path.getsize(_CACHE_PATH) == 0:
            _download_csv(timeout)
        with open(_CACHE_PATH, encoding="utf-8-sig", newline="") as fh:
            reader = csv.DictReader(fh)
            rows = []
            for raw in reader:
                record = {}
                for src, dst in _FIELD_MAP:
                    val = raw.get(src)
                    record[dst] = val.strip() if isinstance(val, str) else ""
                rows.append(record)
        _ROWS = rows
        return _ROWS


def _page(arguments: Dict[str, Any]):
    """Resolve limit/offset, defaulting to a 200-row cap."""
    try:
        limit = int(arguments.get("limit"))
    except (TypeError, ValueError):
        limit = DEFAULT_RECORD_LIMIT
    if limit <= 0:
        limit = DEFAULT_RECORD_LIMIT
    try:
        offset = int(arguments.get("offset"))
    except (TypeError, ValueError):
        offset = 0
    return limit, max(offset, 0)


def _paging(total: int, returned: int, limit: int, offset: int) -> Dict[str, Any]:
    next_offset = offset + returned
    has_more = next_offset < total
    return {
        "returned": returned,
        "limit": limit,
        "offset": offset,
        "has_more": has_more,
        "truncated": has_more,
        "next_offset": next_offset if has_more else None,
    }


@register_tool("PHIbaseTool")
class PHIbaseTool(BaseTool):
    """
    Tool for querying the PHI-base pathogen-host interaction dataset.

    Supported operations:
    - search_by_pathogen: records for a pathogen species (optional phenotype filter)
    - search_by_gene: records for a gene name (optional pathogen filter)
    - get_entry: all records for a PHI-base accession (e.g. 'PHI:553')
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.timeout = 180
        # Each config pins one operation via "fields", so the caller does not
        # restate it; fall back to a single-value enum if present.
        fields = tool_config.get("fields", {}) or {}
        operation_schema = (self.parameter.get("properties", {}) or {}).get(
            "operation", {}
        )
        choices = operation_schema.get("enum") or []
        self.default_operation = (
            fields.get("operation")
            or operation_schema.get("default")
            or (choices[0] if len(choices) == 1 else None)
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation") or self.default_operation
        if not operation:
            return {"status": "error", "error": "Missing required parameter: operation"}

        handlers = {
            "search_by_pathogen": self._search_by_pathogen,
            "search_by_gene": self._search_by_gene,
            "get_entry": self._get_entry,
        }
        handler = handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}".format(operation),
                "available_operations": list(handlers.keys()),
            }

        try:
            rows = _load_rows(self.timeout)
            return handler(arguments, rows)
        except Exception as e:  # noqa: BLE001 - report any failure via the envelope
            return {"status": "error", "error": "PHI-base error: {}".format(str(e))}

    def _search_by_pathogen(self, arguments, rows) -> Dict[str, Any]:
        pathogen = arguments.get("pathogen_species")
        if isinstance(pathogen, str):
            pathogen = pathogen.strip()
        if not pathogen:
            return {
                "status": "error",
                "error": (
                    "pathogen_species is required and cannot be blank "
                    "(e.g., 'Salmonella enterica', 'Pseudomonas aeruginosa')."
                ),
            }
        phenotype = arguments.get("mutant_phenotype")
        if isinstance(phenotype, str):
            phenotype = phenotype.strip()

        needle = pathogen.lower()
        sub = [r for r in rows if needle in r["pathogen_species"].lower()]
        if phenotype:
            ph = phenotype.lower()
            sub = [r for r in sub if ph in r["mutant_phenotype"].lower()]

        limit, offset = _page(arguments)
        records = sub[offset : offset + limit]
        return {
            "status": "success",
            "data": {
                "pathogen_species": pathogen,
                "mutant_phenotype": phenotype if phenotype else "all",
                "total_records": len(sub),
                "returned_records": len(records),
                "records": records,
                **_paging(len(sub), len(records), limit, offset),
            },
        }

    def _search_by_gene(self, arguments, rows) -> Dict[str, Any]:
        gene = arguments.get("gene_name")
        if isinstance(gene, str):
            gene = gene.strip()
        if not gene:
            return {
                "status": "error",
                "error": (
                    "gene_name is required and cannot be blank "
                    "(e.g., 'ssrB', 'toxA', 'hilA')."
                ),
            }
        pathogen = arguments.get("pathogen_species")
        if isinstance(pathogen, str):
            pathogen = pathogen.strip()

        gl = gene.lower()
        sub = [r for r in rows if r["gene_name"].lower() == gl]
        if pathogen:
            pl = pathogen.lower()
            sub = [r for r in sub if pl in r["pathogen_species"].lower()]

        limit, offset = _page(arguments)
        records = sub[offset : offset + limit]
        return {
            "status": "success",
            "data": {
                "gene_name": gene,
                "pathogen_species": pathogen if pathogen else "all",
                "total_records": len(sub),
                "returned_records": len(records),
                "records": records,
                **_paging(len(sub), len(records), limit, offset),
            },
        }

    def _get_entry(self, arguments, rows) -> Dict[str, Any]:
        phi_base_id = arguments.get("phi_base_id")
        if isinstance(phi_base_id, str):
            phi_base_id = phi_base_id.strip()
        if not phi_base_id:
            return {
                "status": "error",
                "error": (
                    "phi_base_id is required and cannot be blank (e.g., 'PHI:553')."
                ),
            }
        # Accept 'PHI:553', 'phi:553', or a bare '553'.
        key = phi_base_id.lower()
        if not key.startswith("phi:"):
            key = "phi:" + key
        records = [r for r in rows if r["phi_base_id"].lower() == key]
        return {
            "status": "success",
            "data": {
                "phi_base_id": phi_base_id,
                "total_records": len(records),
                "records": records,
            },
        }
