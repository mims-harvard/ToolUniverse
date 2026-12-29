import re
import threading
import time
import requests
from typing import Any, Dict
from .base_tool import BaseTool
from .http_utils import quote_value
from .species_forms import TAXID_INT, species_params
from .tool_registry import register_tool


# Real ReMap REST API (region-based TR-binding peak retrieval).
REMAP_REST_BASE = "https://remap-rest.univ-amu.fr/api/V1"
# Match "chr1:1000000-1100000" (chrom may be e.g. chrX / chr1 / 1).
_REGION_RE = re.compile(r"^(chr)?(\w+):(\d+)-(\d+)$", re.IGNORECASE)


# ReMap answers HTTP 200 with an empty peak list for a chromosome name it does
# not hold, which is indistinguishable from a region that genuinely has no
# peaks: "chrZZ:1000-2000" reports size 0 exactly as a real empty interval
# would. The primary chromosomes of the assemblies the catalog covers, so a
# name that cannot exist is refused instead of answered with zero peaks.
_PRIMARY_CHROMS = {
    "hg38": {str(i) for i in range(1, 23)} | {"X", "Y", "M"},
    "hg19": {str(i) for i in range(1, 23)} | {"X", "Y", "M"},
    "mm10": {str(i) for i in range(1, 20)} | {"X", "Y", "M"},
    "mm39": {str(i) for i in range(1, 20)} | {"X", "Y", "M"},
}


_ONE_AT_A_TIME = threading.Lock()
_ATTEMPTS = 4


def _lies_in(peak: Any, chrom: str, start: int, end: int) -> bool:
    """Whether a peak overlaps the region; a peak without a position passes."""
    values = peak.get("peakValues", peak) if isinstance(peak, dict) else {}
    if not isinstance(values, dict) or values.get("chrom") is None:
        return True
    try:
        return (
            values["chrom"] == chrom
            and int(values["chromStart"]) <= end
            and int(values["chromEnd"]) >= start
        )
    except (KeyError, TypeError, ValueError):
        return values["chrom"] == chrom


@register_tool("ReMapRESTTool")
class ReMapRESTTool(BaseTool):
    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.session = requests.Session()
        self.session.headers.update({"Accept": "application/json"})
        self.timeout = 30
        fields = tool_config.get("fields", {})
        self.endpoint_template = fields.get(
            "endpoint",
            "https://www.encodeproject.org/search/?type=Experiment&assay_title=TF+ChIP-seq&target.label={gene_name}&biosample_ontology.term_name={cell_type}&format=json&limit={limit}",
        )
        # Optional operation hint from config (defaults to legacy ENCODE search).
        self.operation = fields.get("operation", "")

    @species_params(taxid=TAXID_INT)
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        # Dispatch: the region-peak operation queries the real ReMap catalog;
        # everything else preserves the legacy ENCODE experiment search so the
        # existing ReMap_get_transcription_factor_binding tool is unchanged.
        operation = arguments.get("operation", self.operation)
        if operation == "list_datasets_for_target":
            return self._list_datasets_for_target(arguments)
        if operation == "get_peaks_in_region":
            return self._get_peaks_in_region(arguments)
        return self._encode_tf_binding(arguments)

    def _own_answer(self, url: str, region: str, start: int, end: int):
        """ReMap's answer if it is that of this query alone, else None.

        ReMap mixes the answers of queries that overlap in time: chr1, chrX and
        chrM asked together gave chr1 25,320 peaks of the other two, with HTTP
        200, or HTTP 500 (live 2026-12-28). So one query at a time leaves here,
        and since other people ask too, the answer is checked and asked again.
        """
        chrom = region.split(":")[0]
        for attempt in range(_ATTEMPTS):
            if attempt:
                time.sleep(attempt)
            with _ONE_AT_A_TIME:
                response = self.session.get(url, timeout=self.timeout)
            if response.status_code == 500 and attempt < _ATTEMPTS - 1:
                continue
            response.raise_for_status()
            data = response.json()
            peaks = data.get("peaks") or []
            size = data.get("size")
            if (size is None or size == len(peaks)) and all(
                _lies_in(peak, chrom, start, end) for peak in peaks
            ):
                return data
        return None

    def _get_peaks_in_region(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Retrieve all ReMap TR-binding peaks overlapping a genomic region."""
        try:
            region = str(arguments.get("region", "")).strip().replace(",", "")
            if not region:
                return {
                    "status": "error",
                    "error": "region is required (e.g. chr1:1000000-1100000)",
                }
            region_match = _REGION_RE.match(region)
            if not region_match:
                return {
                    "status": "error",
                    "error": f"Invalid region format: '{region}'. Use chrom:start-end (e.g. chr1:1000000-1100000).",
                }
            if int(region_match.group(3)) >= int(region_match.group(4)):
                return {
                    "status": "error",
                    "error": f"Invalid region '{region}': start must be less than end.",
                }
            # ReMap's catalog is keyed on UCSC-style chromosome names, and it
            # answers HTTP 200 with an empty peak list for a name it does not
            # hold -- so "1:1000000-1002000" came back as a success with zero
            # peaks where "chr1:1000000-1002000" has 5,214. Supply the prefix
            # the catalog uses rather than report an absence that is really a
            # name mismatch.
            # The names are case-sensitive too, and the mitochondrion is chrM.
            requested_region = region
            chrom_name = region_match.group(2)
            if chrom_name.upper() in ("X", "Y", "M", "MT"):
                chrom_name = chrom_name.upper().replace("MT", "M")
            region = f"chr{chrom_name}:{region_match.group(3)}-{region_match.group(4)}"

            version = str(arguments.get("version", "2022"))
            assembly = str(arguments.get("assembly", "hg38"))
            known = _PRIMARY_CHROMS.get(assembly)
            if (
                known is not None
                and "_" not in chrom_name
                and chrom_name.upper() not in known
            ):
                return {
                    "status": "error",
                    "error": (
                        f"Unknown chromosome '{chrom_name}' for assembly "
                        f"'{assembly}'. ReMap answers with an empty peak list "
                        "for a name it does not hold, which would read as "
                        "'nothing binds here'."
                    ),
                }
            datatype = str(arguments.get("datatype", "all"))
            limit = arguments.get("limit")

            url = f"{REMAP_REST_BASE}/get_peaks/{version}/{assembly}/{datatype}/{region}?format=json"
            resp_data = self._own_answer(
                url, region, int(region_match.group(3)), int(region_match.group(4))
            )
            if resp_data is None:
                return {
                    "status": "error",
                    "error": f"ReMap mixed its answer for {region} with that of another "
                    "query that ran at the same time, also when asked again. Nothing "
                    "is returned, because the peaks would be of the wrong region. Try "
                    "again later.",
                }

            raw_peaks = resp_data.get("peaks", []) or []
            peaks = []
            tfs = set()
            for entry in raw_peaks:
                pv = entry.get("peakValues", entry) if isinstance(entry, dict) else {}
                name = pv.get("name", {}) if isinstance(pv, dict) else {}
                if not isinstance(name, dict):
                    name = {}
                treatments = name.get("Treatments", {})
                treat_list = (
                    treatments.get("data", [])
                    if isinstance(treatments, dict)
                    else (treatments if isinstance(treatments, list) else [])
                )
                tf = name.get("TF")
                if tf:
                    tfs.add(tf)
                peaks.append(
                    {
                        "chrom": pv.get("chrom"),
                        "chromStart": pv.get("chromStart"),
                        "chromEnd": pv.get("chromEnd"),
                        "experiment": name.get("Experiment"),
                        "tf": tf,
                        "biotype": name.get("Biotype"),
                        "treatments": treat_list,
                    }
                )

            if limit is not None:
                try:
                    peaks = peaks[: max(1, int(limit))]
                except (TypeError, ValueError):
                    pass

            return {
                "status": "success",
                "data": {
                    "region": resp_data.get("region", region),
                    "requested_region": requested_region,
                    "assembly": resp_data.get("assembly", assembly),
                    "version": resp_data.get("version", version),
                    "datatype": resp_data.get("datatype", datatype),
                    "size": resp_data.get("size"),
                    "peak_count": len(raw_peaks),
                    "returned_count": len(peaks),
                    "unique_tf_count": len(tfs),
                    "unique_tfs": sorted(tfs),
                    "peaks": peaks,
                    "url": url,
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "ReMap REST request timed out (region may be too large). Try a smaller interval.",
            }
        except Exception as e:
            return {"status": "error", "error": f"ReMap REST API error: {str(e)}"}

    def _encode_tf_binding(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        try:
            gene_name = arguments.get("gene_name", "")
            if not gene_name:
                return {"status": "error", "error": "gene_name is required"}
            cell_type = arguments.get("cell_type", "HepG2")
            limit = min(int(arguments.get("limit", 10)), 50)

            url = self.endpoint_template.format(
                gene_name=quote_value(gene_name),
                cell_type=quote_value(cell_type),
                limit=limit,
            )

            response = self.session.get(url, timeout=self.timeout)
            # ENCODE returns HTTP 404 when the search yields zero results;
            # treat that as an empty result set rather than a hard error.
            if response.status_code == 404:
                return {
                    "status": "success",
                    "data": {
                        "experiments": [],
                        "count": 0,
                        "gene_name": gene_name,
                        "cell_type": cell_type,
                        "url": url,
                        "note": "No experiments found for this gene/cell-type combination.",
                    },
                }
            response.raise_for_status()
            resp_data = response.json()

            raw_experiments = resp_data.get("@graph", [])
            experiments = [
                {
                    "accession": e.get("accession"),
                    "assay_title": e.get("assay_title"),
                    "target": e.get("target"),
                    "biosample_ontology": e.get("biosample_ontology"),
                    "description": e.get("description"),
                    "status": e.get("status"),
                }
                for e in raw_experiments
            ]

            return {
                "status": "success",
                "data": {
                    "experiments": experiments,
                    "count": len(experiments),
                    "gene_name": gene_name,
                    "cell_type": cell_type,
                    "url": url,
                },
            }
        except Exception as e:
            return {"status": "error", "error": f"ReMap API error: {str(e)}"}

    def _list_datasets_for_target(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """ReMap datasets for a transcription factor, one row per dataset.

        A GEO series is not one dataset. GSE23852 for FOXA1 is two --
        MCF-7_ETOH and MCF-7_E2 -- with 60,158 and 67,736 peaks. Asking "how
        many peaks in GSE23852" has no single answer, and silently summing to
        127,894 hides that. This returns the datasets separately, with the sum
        alongside, so the split is visible rather than assumed away.
        """
        import gzip
        import io

        target = str(
            arguments.get("target") or arguments.get("gene_name") or ""
        ).strip()
        if not target:
            return {"status": "error", "error": "target is required (e.g. 'FOXA1')"}
        taxid = arguments.get("taxid") or 9606
        experiment = str(arguments.get("experiment") or "").strip()
        count_peaks = bool(arguments.get("count_peaks"))

        url = (
            f"https://remap.univ-amu.fr/api/v1/datasets/findByTarget/"
            f"target={quote_value(target)}&taxid={taxid}"
        )
        try:
            resp = self.session.get(url, timeout=self.timeout)
            resp.raise_for_status()
            payload = resp.json()
        except Exception as e:
            return {"status": "error", "error": f"ReMap API error: {str(e)[:200]}"}

        entry = payload.get(target) or (list(payload.values())[0] if payload else {})
        datasets = entry.get("datasets") or []
        if experiment:
            datasets = [
                d
                for d in datasets
                if str(d.get("dataset_name", "")).upper().startswith(experiment.upper())
            ]
            if not datasets:
                return {
                    "status": "error",
                    "error": (
                        f"No ReMap dataset for target '{target}' under experiment "
                        f"'{experiment}'. Dataset names look like "
                        "'GSE23852.FOXA1.MCF-7_ETOH'."
                    ),
                }

        rows = []
        total = 0
        for d in datasets:
            row = {
                "dataset_name": d.get("dataset_name"),
                "biotype": d.get("biotype_name"),
                "biotype_modification": d.get("biotype_modification"),
                # The target-side counterpart of biotype_modification: the TF's
                # own modified state, e.g. ESR1 'Y537S'/'D538G' (endocrine-
                # resistance mutations) or 'pS118' (phospho-Ser118). It is what
                # makes two ESR1 datasets of one experiment different
                # measurements rather than duplicates, exactly as
                # biotype_modification does on the cell-line side, so dropping
                # it merged mutant and wild-type datasets into rows that looked
                # identical outside dataset_name.
                "target_modification": d.get("target_modification") or None,
                "source": d.get("dataset_source"),
                "bed_url": d.get("bed_url"),
            }
            if count_peaks and d.get("bed_url"):
                try:
                    bed = self.session.get(d["bed_url"], timeout=self.timeout)
                    bed.raise_for_status()
                    n = sum(1 for _ in gzip.open(io.BytesIO(bed.content), "rt"))
                    row["peak_count"] = n
                    total += n
                except Exception as e:
                    row["peak_count"] = None
                    row["peak_count_error"] = str(e)[:120]
            rows.append(row)

        data = {
            "target": target,
            "taxid": taxid,
            "experiment_filter": experiment or None,
            "n_datasets": len(rows),
            "datasets": rows,
        }
        if count_peaks:
            data["total_peaks_across_datasets"] = total
            data["peak_count_note"] = (
                "peak_count is per dataset. One GEO series can hold several "
                "datasets (different treatments or cell lines), so report them "
                "separately unless the question asks for a total."
            )
        return {"status": "success", "data": data}
