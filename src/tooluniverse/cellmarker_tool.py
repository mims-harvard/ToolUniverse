"""
CellMarker Tool

Provides access to the CellMarker database for querying curated cell type
marker genes from single-cell RNA-seq and experimental studies.

CellMarker is a comprehensive database of cell type markers curated from tens
of thousands of publications, covering hundreds of cell types across hundreds
of tissue types for human and mouse.

The CellMarker web site is a JavaScript single-page app with no public search
API; the only machine-readable interface is the bulk marker download. This tool
therefore downloads the full marker set once (CellMarker 3.0's
`all_cell_marker.zip`, a zipped tab-separated table), caches it on disk, and
answers all queries locally from the cached table.

Website: http://bio-bigdata.hrbmu.edu.cn/CellMarker/
No authentication required.

Reference: Hu et al., Nucleic Acids Research, 2023 (PMID: 36300619)
"""

import os
import re
import tempfile
import threading
import zipfile
from typing import Dict, Any, List, Optional

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from .base_tool import BaseTool
from .tool_registry import register_tool


# CellMarker 3.0 publishes the full marker set as a zipped tab-separated table
# (all_cell_marker.zip -> all_cell_marker.txt). The 2.0 xlsx download path this
# tool used was retired when the site moved to 3.0 and now 404s.
_DOWNLOAD_URLS = [
    "http://bio-bigdata.hrbmu.edu.cn/CellMarker/file/all_cell_marker.zip",
]
_ZIP_MEMBER = "all_cell_marker.txt"
_CACHE_PATH = os.path.join(tempfile.gettempdir(), "tooluniverse_cellmarker_all.zip")
_BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)

_DF = None  # cached pandas DataFrame (loaded once per process)
_LOAD_LOCK = threading.Lock()


def _session() -> requests.Session:
    """A session that retries the transient failures a large download hits."""
    session = requests.Session()
    retry = Retry(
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


def _download_marker_table(timeout: int) -> None:
    """Download the bulk marker zip to the on-disk cache."""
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
            # A challenge or error body would not be a valid zip; fail here
            # rather than later at parse time, and drop the bad cache so the
            # next call retries instead of reading a corrupt file.
            if not zipfile.is_zipfile(_CACHE_PATH):
                os.remove(_CACHE_PATH)
                raise RuntimeError("downloaded file is not a valid zip archive")
            return
        except (requests.RequestException, OSError, RuntimeError) as err:
            last_err = err
    raise RuntimeError(f"Could not download the CellMarker marker table: {last_err}")


def _load_dataframe(timeout: int = 180):
    """Load (and cache) the CellMarker marker table as a normalized DataFrame."""
    global _DF
    if _DF is not None:
        return _DF
    with _LOAD_LOCK:
        if _DF is not None:
            return _DF
        import pandas as pd

        if not os.path.exists(_CACHE_PATH) or os.path.getsize(_CACHE_PATH) == 0:
            _download_marker_table(timeout)

        # CellMarker 3.0 renamed/added columns vs the 2.0 xlsx this tool first
        # read. Map the 3.0 names onto the internal names the handlers use so
        # behaviour is unchanged: the gene symbol column was lowercased
        # (symbol -> Symbol), and the specific disease moves into cancer_type.
        rename = {
            "species": "species",
            "tissue_class": "tissue_class",
            "tissue_type": "tissue_type",
            "cell_name": "cell_name",
            "marker": "marker",
            "symbol": "Symbol",
            "marker_source": "marker_source",
            "disease": "cancer_type",
        }
        # Provenance, ontology cross-references and marker-gene identifiers that
        # CellMarker 3.0 curates per record. The 2.0-era handler loaded none of
        # them, so a caller could not cite the publication behind a marker-cell
        # assignment (pmid/title/journal/year), cross-reference the cell type or
        # tissue to an ontology (cellontology_id/uberon_id), or resolve the
        # marker gene to NCBI/UniProt (gene_id/uniprot_id/gene_name/gene_type),
        # nor tell which assay reported it (technology_seq). Read them through.
        passthrough = [
            "cellontology_id",
            "uberon_id",
            "gene_id",
            "gene_type",
            "gene_name",
            "uniprot_id",
            "technology_seq",
            "pmid",
            "title",
            "journal",
            "year",
        ]
        usecols = list(rename) + ["disease_category"] + passthrough
        with zipfile.ZipFile(_CACHE_PATH) as zf:
            with zf.open(_ZIP_MEMBER) as member:
                df = pd.read_csv(
                    member,
                    sep="\t",
                    usecols=usecols,
                    dtype=str,
                    low_memory=False,
                )
        df = df.rename(columns=rename)

        # 2.0's cell_type was "Normal cell" / "Cancer cell"; 3.0 splits this out
        # into disease_category (Normal / Cancer / Disease). Rebuild the 2.0
        # values so the cancer filters keep working, giving non-cancer disease
        # its own label rather than mislabelling it normal.
        status_label = {
            "Normal": "Normal cell",
            "Cancer": "Cancer cell",
            "Disease": "Disease cell",
        }
        df["cell_type"] = df["disease_category"].map(status_label).fillna("")
        df = df.drop(columns=["disease_category"])

        # Marker gene symbol: prefer the curated Symbol, fall back to marker.
        df["cell_marker"] = (
            df["Symbol"].fillna(df["marker"]).fillna("").astype(str).str.strip()
        )
        df["source"] = df["marker_source"].fillna("").astype(str).str.strip()
        for col in (
            "species",
            "tissue_class",
            "tissue_type",
            "cell_type",
            "cell_name",
            "cancer_type",
        ):
            df[col] = df[col].fillna("").astype(str).str.strip()
        # Normalize the passthrough columns to clean strings. gene_id/pmid/year
        # are integer-valued but the source stores them float-formatted
        # ("353156.0", "40670619.0", "2025.0"), so drop the spurious ".0".
        for col in ("gene_id", "pmid", "year"):
            df[col] = (
                df[col]
                .fillna("")
                .astype(str)
                .str.strip()
                .str.replace(r"\.0$", "", regex=True)
            )
        for col in (
            "cellontology_id",
            "uberon_id",
            "gene_type",
            "gene_name",
            "uniprot_id",
            "technology_seq",
            "title",
            "journal",
        ):
            df[col] = df[col].fillna("").astype(str).str.strip()
        # "supports" = number of curated records for the same marker/cell/tissue,
        # i.e. how many studies back the marker–cell assignment.
        df["supports"] = df.groupby(
            ["species", "tissue_type", "cell_name", "cell_marker"]
        )["cell_marker"].transform("size")
        # The 3.0 marker set is ~2.5M rows; categorising the low-cardinality
        # columns holds the cached frame near 0.5 GB instead of ~1.4 GB.
        for col in (
            "species",
            "tissue_class",
            "tissue_type",
            "cell_type",
            "cancer_type",
            "source",
            "gene_type",
            "technology_seq",
            "year",
            "journal",
            "cellontology_id",
            "uberon_id",
        ):
            df[col] = df[col].astype("category")
        _DF = df
        return _DF


DEFAULT_RECORD_LIMIT = 200


def _page(arguments):
    """Resolve limit/offset, defaulting to the long-standing 200-row cap.

    A non-positive limit would return nothing next to a non-zero
    total_records, so it falls back to the default; the schema refuses those
    values before they reach here.
    """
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


def _records(
    df, limit: int = DEFAULT_RECORD_LIMIT, offset: int = 0
) -> List[Dict[str, Any]]:
    """Convert a filtered DataFrame to the tool's record dict list."""
    out = []
    for _, row in df.iloc[offset : offset + limit].iterrows():
        out.append(
            {
                "species": row["species"],
                "tissue_class": row["tissue_class"],
                "tissue_type": row["tissue_type"],
                "cell_type": row["cell_type"],
                "cell_name": row["cell_name"],
                "cell_marker": row["cell_marker"],
                "source": row["source"],
                "supports": int(row["supports"]),
                # Ontology cross-references, marker-gene identifiers, assay and
                # the literature provenance CellMarker curates per record.
                "cell_ontology_id": row["cellontology_id"],
                "uberon_id": row["uberon_id"],
                "gene_id": row["gene_id"],
                "gene_name": row["gene_name"],
                "gene_type": row["gene_type"],
                "uniprot_id": row["uniprot_id"],
                "technology": row["technology_seq"],
                "pmid": row["pmid"],
                "title": row["title"],
                "journal": row["journal"],
                "year": row["year"],
            }
        )
    return out


def _contains_phrase(series, query: str):
    """Match a cell-type phrase without matching inside another word.

    Plain substring matching made ``T cell`` match ``Fat cell`` and
    ``Mast cell``.  Alphanumeric boundaries preserve intended qualified cell
    names such as ``CD8+ T cell`` while excluding those false positives.
    """
    phrase = query.strip()
    pattern = rf"(?<![A-Za-z0-9]){re.escape(phrase)}(?![A-Za-z0-9])"
    return series.str.contains(pattern, case=False, regex=True)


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


def _apply_species(df, species: Optional[str]):
    if species:
        return df[df["species"].str.lower() == species.strip().lower()]
    return df


def _apply_tissue(df, tissue_type: Optional[str]):
    if tissue_type:
        t = tissue_type.strip().lower()
        return df[
            df["tissue_type"].str.lower().str.contains(t, regex=False)
            | df["tissue_class"].str.lower().str.contains(t, regex=False)
        ]
    return df


@register_tool("CellMarkerTool")
class CellMarkerTool(BaseTool):
    """
    Tool for querying the CellMarker 2.0 cell type marker database.

    Supported operations:
    - search_by_gene: Find cell types that express a given marker gene
    - search_by_cell_type: Find marker genes for a specific cell type
    - list_cell_types: List available cell types in a tissue
    - search_cancer_markers: Search cancer-specific cell markers
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.timeout = 180
        # Each config pins one operation, so the tool knows its own without the
        # caller restating it through a single-value enum.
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
            "search_by_gene": self._search_by_gene,
            "search_by_cell_type": self._search_by_cell_type,
            "list_cell_types": self._list_cell_types,
            "search_cancer_markers": self._search_cancer_markers,
        }
        handler = handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}".format(operation),
                "available_operations": list(handlers.keys()),
            }

        if operation == "search_by_gene":
            gene_symbol = arguments.get("gene_symbol")
            if isinstance(gene_symbol, str):
                gene_symbol = gene_symbol.strip()
            if not gene_symbol:
                return {
                    "status": "error",
                    # "Missing" invites an agent to resend the same blank value;
                    # the parameter was present, it was empty.
                    "error": (
                        "gene_symbol is required and cannot be blank "
                        "(e.g., 'CD19', 'PTPRC')."
                    ),
                }
            arguments = {**arguments, "gene_symbol": gene_symbol}

        try:
            df = _load_dataframe(self.timeout)
            return handler(arguments, df)
        except Exception as e:  # noqa: BLE001 - report any failure via the envelope
            return {"status": "error", "error": "CellMarker error: {}".format(str(e))}

    def _search_by_gene(self, arguments, df) -> Dict[str, Any]:
        gene_symbol = arguments.get("gene_symbol")
        if isinstance(gene_symbol, str):
            gene_symbol = gene_symbol.strip()
        if not gene_symbol:
            return {
                "status": "error",
                "error": (
                    "gene_symbol is required and cannot be blank "
                    "(e.g., 'CD19', 'PTPRC')."
                ),
            }
        species = arguments.get("species")
        tissue_type = arguments.get("tissue_type")
        limit, offset = _page(arguments)

        sub = df[df["cell_marker"].str.lower() == gene_symbol.lower()]
        sub = _apply_species(sub, species)
        sub = _apply_tissue(sub, tissue_type)
        records = _records(sub, limit, offset)

        return {
            "status": "success",
            "data": {
                "gene_symbol": gene_symbol,
                "species": species if species else "all",
                # Echo every filter, so a caller can tell a filter was applied
                # rather than silently dropped.
                "tissue_type": tissue_type if tissue_type else "all",
                "total_records": int(len(sub)),
                "returned_records": len(records),
                "records": records,
                **_paging(len(sub), len(records), limit, offset),
            },
        }

    def _search_by_cell_type(self, arguments, df) -> Dict[str, Any]:
        cell_name = arguments.get("cell_name")
        if not cell_name:
            return {"status": "error", "error": "Missing required parameter: cell_name"}
        species = arguments.get("species")
        tissue_type = arguments.get("tissue_type")

        sub = df[_contains_phrase(df["cell_name"], cell_name)]
        sub = _apply_species(sub, species)
        sub = _apply_tissue(sub, tissue_type)

        # Curated, HGNC-style gene symbols only. `cell_marker` (Symbol, falling
        # back to the raw literature-curated `marker` text) is used for exact
        # record-level provenance in `records`, but the deduped summary list
        # returned here must not mix in non-symbol fallback text -- CellMarker's
        # raw `marker` field frequently contains GenBank accessions (e.g.
        # 'AK057596'), antibody clone/CD-panel names (e.g. '33D1', 'HLA-DR'),
        # and case-variant duplicates for records where a curated `Symbol`
        # wasn't assigned.
        marker_genes = sorted(
            s for s in sub["Symbol"].dropna().astype(str).str.strip().unique() if s
        )
        limit, offset = _page(arguments)
        marker_page = marker_genes[offset : offset + limit]
        records = _records(sub, limit, offset)
        records_more = offset + len(records) < len(sub)
        markers_more = offset + len(marker_page) < len(marker_genes)
        has_more = records_more or markers_more
        next_offset = offset + max(len(records), len(marker_page))
        data = {
            "cell_name": cell_name,
            "species": species if species else "all",
            "tissue_type": tissue_type if tissue_type else "all",
            "total_records": int(len(sub)),
            "unique_markers": len(marker_genes),
            "marker_genes": marker_page,
            "records": records,
            "returned_records": len(records),
            "returned_markers": len(marker_page),
            "limit": limit,
            "offset": offset,
            "records_has_more": records_more,
            "markers_has_more": markers_more,
            "has_more": has_more,
            "truncated": has_more,
            "next_offset": next_offset if has_more else None,
        }
        if len(sub) == 0:
            # Distinguish "no data for this cell type" from "likely a typo":
            # suggest close matches from the full cell-name vocabulary so a
            # misspelled query doesn't silently look identical to a cell type
            # that genuinely has zero curated markers.
            import difflib

            all_names = sorted(set(df["cell_name"]) - {""})
            data["suggested_cell_names"] = difflib.get_close_matches(
                cell_name.strip(), all_names, n=5, cutoff=0.6
            )
        return {"status": "success", "data": data}

    def _list_cell_types(self, arguments, df) -> Dict[str, Any]:
        tissue_type = arguments.get("tissue_type")
        species = arguments.get("species", "Human")
        cell_class = arguments.get("cell_class")

        sub = _apply_species(df, species)
        sub = _apply_tissue(sub, tissue_type)
        if cell_class and cell_class.strip().lower() == "cancer":
            sub = sub[sub["cell_type"] == "Cancer cell"]

        seen = {}
        for _, row in sub.iterrows():
            name = row["cell_name"]
            if name and name not in seen:
                seen[name] = {"cell_name": name, "tissue_class": row["tissue_class"]}
        cell_types = list(seen.values())

        return {
            "status": "success",
            "data": {
                "species": species if species else "all",
                "tissue_type": tissue_type if tissue_type else "all",
                "total_cell_types": len(cell_types),
                "cell_types": cell_types,
            },
        }

    def _search_cancer_markers(self, arguments, df) -> Dict[str, Any]:
        cancer_type = arguments.get("cancer_type")
        gene_symbol = arguments.get("gene_symbol")
        cell_type = arguments.get("cell_type")

        if not any([cancer_type, gene_symbol, cell_type]):
            return {
                "status": "error",
                "error": "At least one parameter required: cancer_type, gene_symbol, or cell_type",
            }

        sub = df[df["cell_type"] == "Cancer cell"]
        if gene_symbol:
            sub = sub[sub["cell_marker"].str.lower() == gene_symbol.strip().lower()]
        if cancer_type:
            # Match the specific cancer against the curated disease name
            # (e.g. "Colorectal" -> "Colorectal cancer"), falling back to the
            # tissue so a tissue-style term (e.g. "Lung") still narrows.
            ct = cancer_type.strip().lower()
            sub = sub[
                sub["cancer_type"].str.lower().str.contains(ct, regex=False)
                | sub["tissue_type"].str.lower().str.contains(ct, regex=False)
                | sub["tissue_class"].str.lower().str.contains(ct, regex=False)
            ]
        if cell_type:
            sub = sub[_contains_phrase(sub["cell_name"], cell_type)]

        query = {}
        if cancer_type:
            query["cancer_type"] = cancer_type
        if gene_symbol:
            query["gene_symbol"] = gene_symbol
        if cell_type:
            query["cell_type"] = cell_type

        limit, offset = _page(arguments)
        records = _records(sub, limit, offset)
        return {
            "status": "success",
            "data": {
                "query": query,
                "total_records": int(len(sub)),
                "returned_records": len(records),
                "records": records,
                **_paging(len(sub), len(records), limit, offset),
            },
        }
