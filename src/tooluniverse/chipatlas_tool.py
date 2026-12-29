"""
ChIP-Atlas API Tool

This tool provides access to ChIP-Atlas, a data-mining suite for exploring
epigenomic landscapes with 433,000+ ChIP-seq, ATAC-seq, and Bisulfite-seq experiments.
"""

import requests
from typing import Any, Dict, List
from .base_tool import BaseTool
from .response_cache import cached_text
from .tool_registry import register_tool
from .utils import error_payload


CHIPATLAS_BASE_URL = "https://chip-atlas.org"
CHIPATLAS_DATA_URL = "https://chip-atlas.dbcls.jp/data"


def _table(url: str) -> str:
    """A ChIP-Atlas table; the large ones are kept for the next page."""

    def fetch() -> str:
        response = requests.get(url, timeout=30)
        if response.status_code == 404:
            raise requests.exceptions.HTTPError("HTTP 404", response=response)
        response.raise_for_status()
        if response.text.lstrip()[:1] == "<":
            raise ValueError(
                f"ChIP-Atlas sent a web page instead of the table {url}, so this "
                "says nothing about the query. Try again later."
            )
        return response.text

    return cached_text(url, None, fetch)


def _parse_read_info(read_info_raw: str) -> Dict[str, Any]:
    """Parse ChIP-Atlas 'readInfo' processing logs into named QC fields.

    ChIP-Atlas returns the per-experiment processing log as a single
    comma-separated string (the same column as in experimentList.tab):
    number of reads, percentage mapped, percentage duplicates, and number of
    peaks called at the default threshold. Dropping it hid every experiment's
    sequencing depth and peak count from a tool named for experiment metadata.
    """
    parts = [p.strip() for p in read_info_raw.split(",")]

    def _num(idx, cast):
        if idx < len(parts) and parts[idx] != "":
            try:
                return cast(parts[idx])
            except (TypeError, ValueError):
                return None
        return None

    return {
        "number_of_reads": _num(0, int),
        "percent_mapped": _num(1, float),
        "percent_duplicates": _num(2, float),
        "number_of_peaks": _num(3, int),
    }


def _parse_cell_type_info(cell_info_raw: str) -> Dict[str, str]:
    """Parse ChIP-Atlas 'clSubClassInfo' into its pipe-delimited key=value pairs.

    This field carries the cell/tissue provenance ChIP-Atlas curates for an
    experiment (e.g. 'Primary Tissue=Kidney|Tissue Diagnosis=Normal'); the
    detail tool dropped it entirely.
    """
    info: Dict[str, str] = {}
    for field in cell_info_raw.split("|"):
        if "=" in field:
            key, _, val = field.partition("=")
            info[key.strip()] = val.strip()
    return info


@register_tool("ChIPAtlasTool")
class ChIPAtlasTool(BaseTool):
    """
    ChIP-Atlas API tool for accessing chromatin data.
    Provides enrichment analysis, peak browsing, and dataset search.
    """

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the tool with given arguments."""
        try:
            # Get default operation from tool config schema if not provided
            default_op = "enrichment_analysis"
            if hasattr(self, "tool_config") and self.tool_config:
                param_schema = self.tool_config.get("parameter", {})
                default_op = (
                    param_schema.get("properties", {})
                    .get("operation", {})
                    .get("default", "enrichment_analysis")
                )
            operation = arguments.get("operation", default_op)

            if operation == "enrichment_analysis":
                return self._enrichment_analysis(arguments)

            elif operation == "get_experiment_list":
                return self._get_experiment_list(arguments)

            elif operation == "get_peak_data":
                return self._get_peak_data(arguments)

            elif operation == "search_datasets":
                return self._search_datasets(arguments)

            elif operation == "get_colocalization":
                return self._get_colocalization(arguments)

            elif operation == "get_target_genes":
                return self._get_target_genes(arguments)

            elif operation == "get_experiment_metadata":
                return self._get_experiment_metadata(arguments)

            else:
                return error_payload(f"Unknown operation: {operation}")

        except Exception as e:
            return error_payload(str(e))

    def _enrichment_analysis(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Perform enrichment analysis on genomic regions, motifs, or gene lists.
        Identifies proteins bound to input regions more often than expected.
        """
        try:
            # Prepare enrichment analysis parameters
            bed_data = arguments.get("bed_data")
            motif = arguments.get("motif")
            gene_list = arguments.get("gene_list")
            genome = arguments.get("genome", "hg38")
            antigen_class = arguments.get("antigen_class", "")
            cell_type_class = arguments.get("cell_type_class", "")
            threshold = arguments.get("threshold", "05")
            distance = arguments.get("distance", "5000")

            # Build API request
            # Note: The actual API endpoint needs to be discovered from ChIP-Atlas documentation
            # For now, we provide information about how to use it

            result_data = {}

            if bed_data:
                result_data = {
                    "message": "ChIP-Atlas Enrichment Analysis requires web form submission",
                    "instruction": f"Submit BED data to: {CHIPATLAS_BASE_URL}/enrichment_analysis",
                    "parameters": {
                        "genome": genome,
                        "antigen_class": antigen_class,
                        "cell_type_class": cell_type_class,
                        "threshold": threshold,
                    },
                    "note": "ChIP-Atlas enrichment API requires form-based submission. Use Python 'requests' library for programmatic access.",
                }
                return {"status": "success", "data": result_data}
            elif motif:
                result_data = {
                    "message": "Submit motif for enrichment analysis",
                    "motif": motif,
                    "url": f"{CHIPATLAS_BASE_URL}/enrichment_analysis",
                    "note": "Motif should be in IUPAC nucleic acid notation (ATGCWSMKRYBDHVN)",
                }
                return {"status": "success", "data": result_data}
            elif gene_list:
                result_data = {
                    "message": "Submit gene list for enrichment analysis",
                    "genes": gene_list if isinstance(gene_list, list) else [gene_list],
                    "distance_from_tss": distance,
                    "url": f"{CHIPATLAS_BASE_URL}/enrichment_analysis",
                    "note": "Use official gene symbols (HGNC, MGI, RGD, FlyBase, WormBase, SGD)",
                }
                return {"status": "success", "data": result_data}
            else:
                return error_payload(
                    "One of bed_data, motif, or gene_list must be provided"
                )

        except Exception as e:
            return error_payload(str(e))

    def _get_experiment_list(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """The experiment IDs ChIP-Atlas holds for an antigen or a cell type.

        This returned a fixed instructional message and ``status: success``
        with no experiment in it, while its own description promised
        "experiment details with SRX/ERX/DRX IDs" and ``limit`` was read into a
        discarded expression. ``_get_colocalization`` even told callers to
        "Query ChIPAtlas_get_experiments first to find tissue classes for an
        antigen", which that answer could not do.

        experimentList.tab really is 344 MB, but it is not the only index:
        antigenList.tab and celltypeList.tab are ~10 MB each and carry the
        experiment IDs of every antigen / cell type per genome. Those are read
        here (the same tables ChIPAtlas_search_datasets reads) and flattened
        into one experiment per row.
        """
        try:
            genome = arguments.get("genome") or "hg38"
            antigen = arguments.get("antigen")
            cell_type = arguments.get("cell_type")

            limit = arguments.get("limit", 100)
            offset = arguments.get("offset", 0)
            if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
                return error_payload("limit must be an integer of at least 1")
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return error_payload("offset must be a non-negative integer")

            if not antigen and not cell_type:
                return error_payload(
                    "Give an antigen (e.g. 'CTCF') or a cell_type (e.g. 'K-562') "
                    "to list experiments for. ChIP-Atlas has no index of all "
                    f"{genome} experiments smaller than experimentList.tab "
                    f"({CHIPATLAS_DATA_URL}/metadata/experimentList.tab, 344 MB, "
                    "433,000+ rows), which this tool will not download."
                )
            if antigen and cell_type:
                return error_payload(
                    "Provide exactly one of antigen or cell_type; ChIP-Atlas "
                    "indexes the two separately and they cannot be intersected "
                    "here. List by antigen, then read each experiment's cell "
                    "type with ChIPAtlas_get_experiment_metadata."
                )

            found = self._search_datasets(
                {
                    "genome": genome,
                    "antigen": antigen,
                    "cell_type": cell_type,
                    # Every index row that matches, with all of its ids; the
                    # page is cut from the flattened sequence below.
                    "limit": 1000,
                    "offset": 0,
                    "experiment_id_limit": 10_000_000,
                    "experiment_id_offset": 0,
                }
            )
            if found.get("status") != "success":
                return found

            data = found.get("data") or {}
            experiments: List[Dict[str, Any]] = []
            for row in data.get("results") or []:
                for experiment_id in row.get("experiment_ids") or []:
                    experiments.append(
                        {
                            "experiment_id": experiment_id,
                            "genome": row.get("genome"),
                            "antigen": row.get("name") if antigen else None,
                            "antigen_class": row.get("class") if antigen else None,
                            "cell_type": row.get("cell_type") if cell_type else None,
                            "cell_type_class": (
                                row.get("cell_type_class") if cell_type else None
                            ),
                        }
                    )

            total = len(experiments)
            page = experiments[offset : offset + limit]
            next_offset = offset + len(page)
            has_more = next_offset < total

            result_data = {
                "genome": genome,
                "filter": {"antigen": antigen} if antigen else {"cell_type": cell_type},
                "index_entries_matched": [
                    row.get("name") if antigen else row.get("cell_type")
                    for row in (data.get("results") or [])
                ],
                "total_experiments": total,
                "returned": len(page),
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": next_offset if has_more else None,
                "experiments": page,
                "note": (
                    "The index matches an antigen or cell-type name as a "
                    "substring, so 'CTCF' also lists CTCFL; each record names "
                    "the entry it came from. Per-experiment processing "
                    "statistics (reads, % mapped, % duplicates, peak count), "
                    "the cell type of an experiment found by antigen and its "
                    "title come from ChIPAtlas_get_experiment_metadata."
                ),
            }
            return {"status": "success", "data": result_data}

        except Exception as e:
            return error_payload(str(e))

    def _get_peak_data(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get URL for peak-call data (BigWig or BED format)."""
        try:
            experiment_id = arguments.get("experiment_id")
            genome = arguments.get("genome", "hg38")
            threshold = arguments.get("threshold", "05")
            format_type = arguments.get("format", "bigwig")

            if not experiment_id:
                return error_payload("experiment_id is required")

            if format_type.lower() == "bigwig":
                url = f"{CHIPATLAS_DATA_URL}/{genome}/eachData/bw/{experiment_id}.bw"
            elif format_type.lower() == "bed":
                url = f"{CHIPATLAS_DATA_URL}/{genome}/eachData/bed{threshold}/{experiment_id}.{threshold}.bed"
            elif format_type.lower() == "bigbed":
                url = f"{CHIPATLAS_DATA_URL}/{genome}/eachData/bb{threshold}/{experiment_id}.{threshold}.bb"
            else:
                return error_payload(
                    f"Invalid format: {format_type}. Use 'bigwig', 'bed', or 'bigbed'"
                )

            # The URL was built from the arguments and returned as a success
            # without ever being checked, so an experiment ChIP-Atlas does not
            # hold in that genome, or a threshold or format it never processed,
            # came back as a working download link. One HEAD request tells the
            # two apart (measured 2026-12-29: SRX097088.bw answers 200 for
            # hg19 and hg38, SRX999999999.bw answers 404) and also reports the
            # file's size, which a caller about to download it wants.
            try:
                head = requests.head(url, timeout=30, allow_redirects=True)
            except requests.exceptions.Timeout:
                return error_payload(
                    f"ChIP-Atlas did not answer within 30s for {url}, so whether "
                    "this file exists is unknown.",
                    url=url,
                )
            except requests.exceptions.RequestException as exc:
                return error_payload(
                    f"Could not reach ChIP-Atlas to check {url}: {exc}",
                    url=url,
                )

            if head.status_code == 404:
                return error_payload(
                    f"ChIP-Atlas has no {format_type} peak file for experiment "
                    f"'{experiment_id}' in {genome}"
                    + (
                        f" at threshold {threshold}"
                        if format_type.lower() != "bigwig"
                        else ""
                    )
                    + ". Check the experiment ID with "
                    "ChIPAtlas_get_experiment_metadata, which also reports the "
                    "genome(s) the experiment was processed against.",
                    url=url,
                )
            if head.status_code != 200:
                return error_payload(
                    f"ChIP-Atlas returned HTTP {head.status_code} for {url}; "
                    "whether this file exists is unknown.",
                    url=url,
                )

            result_data = {
                "experiment_id": experiment_id,
                "genome": genome,
                "format": format_type,
                "url": url,
                "file_exists": True,
                "message": "Use this URL to download peak data",
            }
            size = head.headers.get("Content-Length") if head.headers else None
            if size and str(size).isdigit():
                result_data["file_size_bytes"] = int(size)

            return {"status": "success", "data": result_data}

        except Exception as e:
            return error_payload(str(e))

    def _search_datasets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for datasets by antigen or cell type."""
        try:
            antigen = arguments.get("antigen")
            cell_type = arguments.get("cell_type")
            genome = arguments.get("genome", "hg38")

            def page_parameter(name: str, default: int, minimum: int = 0) -> int:
                value = arguments.get(name, default)
                if (
                    isinstance(value, bool)
                    or not isinstance(value, int)
                    or value < minimum
                ):
                    comparator = "at least 1" if minimum == 1 else "non-negative"
                    raise ValueError(f"{name} must be a {comparator} integer")
                return value

            limit = page_parameter("limit", 20, 1)
            offset = page_parameter("offset", 0)
            experiment_id_limit = page_parameter("experiment_id_limit", 100, 1)
            experiment_id_offset = page_parameter("experiment_id_offset", 0)

            if not antigen and not cell_type:
                return error_payload("Either antigen or cell_type must be provided")
            if antigen and cell_type:
                return error_payload(
                    "Provide exactly one of antigen or cell_type; the two metadata indexes cannot be intersected by this tool"
                )

            # Download antigenList.tab or celltypeList.tab
            # These files are ~10MB each - reasonable to download fully
            if antigen:
                url = f"{CHIPATLAS_DATA_URL}/metadata/antigenList.tab"
                search_key = "antigen"
                search_value = antigen
            else:
                url = f"{CHIPATLAS_DATA_URL}/metadata/celltypeList.tab"
                search_key = "cell_type"
                search_value = cell_type

            # Download file (10MB, should complete in seconds)
            # Parse TSV
            lines = _table(url).strip().split("\n")
            matches = []

            for line in lines:
                fields = line.split("\t")
                if len(fields) >= 5:
                    if antigen:
                        # Check genome match and search value
                        # Format: Genome | Antigen_class | Antigen | Num_data | ID
                        if (
                            fields[0] == genome
                            and search_value.lower() in fields[2].lower()
                        ):
                            matches.append(
                                {
                                    "genome": fields[0],
                                    "class": fields[1],
                                    "name": fields[2],
                                    "declared_num_experiments": int(fields[3]),
                                    "all_experiment_ids": [
                                        value for value in fields[4].split(",") if value
                                    ],
                                }
                            )
                    else:
                        # Check genome match and search value for cell type
                        # Format: Genome | Cell_type_class | Cell_type | Num_data | ID
                        if (
                            fields[0] == genome
                            and search_value.lower() in fields[2].lower()
                        ):
                            matches.append(
                                {
                                    "genome": fields[0],
                                    "cell_type_class": fields[1],
                                    "cell_type": fields[2],
                                    "declared_num_experiments": int(fields[3]),
                                    "all_experiment_ids": [
                                        value for value in fields[4].split(",") if value
                                    ],
                                }
                            )

            results = []
            for match in matches[offset : offset + limit]:
                all_ids = match.pop("all_experiment_ids")
                id_page = all_ids[
                    experiment_id_offset : experiment_id_offset + experiment_id_limit
                ]
                next_id_offset = experiment_id_offset + len(id_page)
                ids_have_more = next_id_offset < len(all_ids)
                results.append(
                    {
                        **match,
                        "num_experiments": len(all_ids),
                        "experiment_ids": id_page,
                        "experiment_ids_returned": len(id_page),
                        "experiment_ids_offset": experiment_id_offset,
                        "experiment_ids_have_more": ids_have_more,
                        "next_experiment_id_offset": (
                            next_id_offset if ids_have_more else None
                        ),
                    }
                )

            next_offset = offset + len(results)
            has_more = next_offset < len(matches)

            result_data = {
                "search_key": search_key,
                "search_value": search_value,
                "genome": genome,
                "num_results": len(matches),
                "returned": len(results),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "results": results,
            }

            return {"status": "success", "data": result_data}

        except requests.exceptions.Timeout:
            return error_payload(
                "Request timeout - ChIP-Atlas server may be slow. Try again later."
            )
        except Exception as e:
            return error_payload(str(e))

    def _get_colocalization(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Colocalization: proteins whose ChIP-seq peaks co-occur with an antigen.

        Reads the per-antigen/tissue co-binding matrix (one row per
        co-occurring experiment, scored in the '<antigen>|Average' column) and
        returns the partner proteins ranked by their best overlap score.
        """
        try:
            antigen = arguments.get("antigen") or arguments.get("protein")
            cell_type_class = arguments.get("cell_type_class") or arguments.get(
                "tissue"
            )
            genome = arguments.get("genome", "hg38")
            limit = int(arguments.get("limit", 50))
            offset = max(0, int(arguments.get("offset", 0)))

            if not antigen:
                return error_payload("antigen (e.g. 'CTCF') is required")
            if not cell_type_class:
                return error_payload(
                    "cell_type_class is required (e.g. 'Blood'). "
                    "Query ChIPAtlas_get_experiments first to find tissue classes for an antigen."
                )

            # Tissue class uses spaces in the index but underscores in the path.
            tissue_path = str(cell_type_class).replace(" ", "_")
            url = f"{CHIPATLAS_DATA_URL}/{genome}/colo/{antigen}.{tissue_path}.tsv"
            try:
                table = _table(url)
            except requests.exceptions.HTTPError as e:
                if e.response is None or e.response.status_code != 404:
                    raise
                return error_payload(
                    f"No colocalization data for antigen='{antigen}', "
                    f"cell_type_class='{cell_type_class}', genome='{genome}'. "
                    "Check available tissue classes via colo_analysis.json.",
                    url=url,
                )

            lines = table.split("\n")
            if not lines or not lines[0].strip():
                return {
                    "status": "success",
                    "data": {
                        "antigen": antigen,
                        "cell_type_class": cell_type_class,
                        "genome": genome,
                        "partner_count": 0,
                        "partners": [],
                        "url": url,
                        "note": "Colocalization matrix was empty.",
                    },
                }

            # header: Experiment | Cell_subclass | Protein | <antigen>|Average | ...
            best: Dict[str, Dict[str, Any]] = {}
            for line in lines[1:]:
                if not line.strip():
                    continue
                cols = line.split("\t")
                if len(cols) < 4:
                    continue
                protein = cols[2]
                try:
                    score = float(cols[3])
                except (ValueError, IndexError):
                    continue
                prev = best.get(protein)
                if prev is None or score > prev["best_overlap_score"]:
                    best[protein] = {
                        "protein": protein,
                        "best_overlap_score": score,
                        "best_experiment": cols[0],
                        "best_cell_subclass": cols[1],
                    }

            partners = sorted(
                best.values(), key=lambda d: d["best_overlap_score"], reverse=True
            )
            page = partners[offset : offset + limit]
            next_offset = offset + len(page)
            has_more = next_offset < len(partners)

            return {
                "status": "success",
                "data": {
                    "antigen": antigen,
                    "cell_type_class": cell_type_class,
                    "genome": genome,
                    "partner_count": len(partners),
                    "partners": page,
                    "returned": len(page),
                    "offset": offset,
                    "has_more": has_more,
                    "next_offset": next_offset if has_more else None,
                    "url": url,
                },
            }

        except requests.exceptions.Timeout:
            return error_payload("Request timeout - ChIP-Atlas server may be slow.")
        except Exception as e:
            return error_payload(str(e))

    def _get_target_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Target genes: genes bound by a TF near their TSS, ranked by score.

        Reads the per-TF target-gene matrix (rows = target genes, col2 =
        '<TF>|Average' binding score) at a chosen TSS distance (1/5/10 kb).
        """
        try:
            antigen = arguments.get("antigen") or arguments.get("tf")
            genome = arguments.get("genome", "hg38")
            distance = str(arguments.get("distance", "5"))
            limit = int(arguments.get("limit", 100))
            offset = max(0, int(arguments.get("offset", 0)))

            if not antigen:
                return error_payload("antigen / tf (e.g. 'GATA1') is required")
            if distance not in ("1", "5", "10"):
                return error_payload(
                    f"distance must be '1', '5', or '10' (kb), got '{distance}'"
                )

            url = f"{CHIPATLAS_DATA_URL}/{genome}/target/{antigen}.{distance}.tsv"
            try:
                table = _table(url)
            except requests.exceptions.HTTPError as e:
                if e.response is None or e.response.status_code != 404:
                    raise
                return error_payload(
                    f"No target-gene data for antigen='{antigen}', "
                    f"distance='{distance}', genome='{genome}'. "
                    "Check availability via target_genes_analysis.json.",
                    url=url,
                )

            lines = table.split("\n")
            if not lines or not lines[0].strip():
                return error_payload("Empty target-gene file.", url=url)

            # header: Target_genes | <antigen>|Average | <SRX>|<cell> ...
            genes = []
            for line in lines[1:]:
                if not line.strip():
                    continue
                cols = line.split("\t")
                if len(cols) < 2:
                    continue
                try:
                    avg = float(cols[1])
                except (ValueError, IndexError):
                    continue
                genes.append({"gene": cols[0], "average_binding_score": avg})

            genes.sort(key=lambda d: d["average_binding_score"], reverse=True)
            page = genes[offset : offset + limit]
            next_offset = offset + len(page)
            has_more = next_offset < len(genes)

            note = None
            if not genes:
                note = (
                    "The target-gene matrix for this antigen currently contains only "
                    "a header (no scored rows on the server). Try another antigen or distance."
                )

            return {
                "status": "success",
                "data": {
                    "antigen": antigen,
                    "genome": genome,
                    "distance_kb": distance,
                    "gene_count": len(genes),
                    "target_genes": page,
                    "returned": len(page),
                    "offset": offset,
                    "has_more": has_more,
                    "next_offset": next_offset if has_more else None,
                    "url": url,
                    **({"note": note} if note else {}),
                },
            }

        except requests.exceptions.Timeout:
            return error_payload("Request timeout - ChIP-Atlas server may be slow.")
        except Exception as e:
            return error_payload(str(e))

    def _get_experiment_metadata(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Structured metadata for a single ChIP-Atlas experiment (SRX/DRX/ERX)."""
        try:
            experiment_id = arguments.get("experiment_id") or arguments.get("expid")
            if not experiment_id:
                return error_payload("experiment_id is required (e.g. 'SRX080331')")

            url = f"{CHIPATLAS_BASE_URL}/data/exp_metadata.json"
            response = requests.get(url, params={"expid": experiment_id}, timeout=30)
            response.raise_for_status()
            records = response.json()

            if not isinstance(records, list) or len(records) == 0:
                return error_payload(
                    f"No metadata found for experiment '{experiment_id}'.",
                    url=response.url,
                )

            genome_filter = arguments.get("genome")
            experiments = []
            for rec in records:
                if genome_filter and rec.get("genome") != genome_filter:
                    continue
                # attributes is a tab-delimited "key=value" string; parse to dict.
                attr_raw = rec.get("attributes", "") or ""
                attributes = {}
                for field in attr_raw.split("\t"):
                    if "=" in field:
                        key, _, val = field.partition("=")
                        attributes[key.strip()] = val.strip()
                # Cell/tissue provenance ChIP-Atlas curates for the experiment.
                cell_info_raw = rec.get("clSubClassInfo") or ""
                # Processing logs: reads, % mapped, % duplicates, peak count.
                read_info_raw = rec.get("readInfo") or ""
                experiments.append(
                    {
                        "expid": rec.get("expid"),
                        "genome": rec.get("genome"),
                        "antigen_class": rec.get("agClass"),
                        "antigen": rec.get("agSubClass"),
                        "cell_type_class": rec.get("clClass"),
                        "cell_type": rec.get("clSubClass"),
                        "cell_type_info": _parse_cell_type_info(cell_info_raw),
                        "cell_type_info_raw": cell_info_raw or None,
                        "title": rec.get("title"),
                        "attributes": attributes,
                        "read_info": _parse_read_info(read_info_raw),
                        "read_info_raw": read_info_raw or None,
                    }
                )

            if not experiments:
                return error_payload(
                    f"No metadata for experiment '{experiment_id}' "
                    f"with genome='{genome_filter}'.",
                    url=response.url,
                )

            return {
                "status": "success",
                "data": {
                    "experiment_id": experiment_id,
                    "count": len(experiments),
                    "experiments": experiments,
                    "url": response.url,
                },
            }

        except requests.exceptions.Timeout:
            return error_payload("Request timeout - ChIP-Atlas server may be slow.")
        except Exception as e:
            return error_payload(str(e))
