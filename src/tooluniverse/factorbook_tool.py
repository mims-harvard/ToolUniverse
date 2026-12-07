"""FactorBook tools.

FactorBook (https://factorbook.org) serves uniformly re-processed transcription
factor (TF) ChIP-seq from ENCODE together with the sequence motifs discovered de
novo from each peak file. This wrapper exposes three capabilities over its public
GraphQL endpoint:

* TF ChIP-seq binding peaks overlapping a genomic interval.
* The ENCODE TF ChIP-seq experiments (peak datasets) available for a factor.
* The MEME motifs discovered from a single ChIP-seq peak file.

Unlike JASPAR/HOCOMOCO (curated motif libraries), FactorBook motifs are measured
per ENCODE experiment, so they carry the originating peak file, cell type and
enrichment statistics.
"""

from typing import Any, Dict, List

import requests

from .base_tool import BaseTool
from .tool_registry import register_tool

FACTORBOOK_GRAPHQL = "https://factorbook.org/api/graphql"
_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"
)


@register_tool("FactorBookTool")
class FactorBookTool(BaseTool):
    """Multi-operation wrapper over the FactorBook GraphQL API."""

    def __init__(self, tool_config: Dict):
        super().__init__(tool_config)
        self.timeout = 30
        self.session = requests.Session()
        self.session.headers.update(
            {"User-Agent": _UA, "Content-Type": "application/json"}
        )
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "")

    # ------------------------------------------------------------------ utils
    def _post(self, query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        """Run a GraphQL query; return ``{"data": ...}`` or ``{"error": ...}``."""
        try:
            resp = self.session.post(
                FACTORBOOK_GRAPHQL,
                json={"query": query, "variables": variables},
                timeout=self.timeout,
            )
        except requests.exceptions.Timeout:
            return {"error": f"Timeout after {self.timeout}s contacting FactorBook"}
        except requests.exceptions.RequestException as exc:
            return {"error": f"Request failed: {exc}"}
        if resp.status_code != 200:
            return {"error": f"HTTP {resp.status_code} from FactorBook"}
        try:
            payload = resp.json()
        except ValueError:
            return {"error": "FactorBook returned a non-JSON response"}
        if payload.get("errors"):
            msg = payload["errors"][0].get("message", "GraphQL error")
            return {"error": f"GraphQL error: {msg}"}
        return {"data": payload.get("data", {})}

    # -------------------------------------------------------------- dispatch
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        operation = arguments.get("operation", self.operation)
        if operation == "get_tf_peaks_in_region":
            return self._get_tf_peaks_in_region(arguments)
        if operation == "list_tf_datasets":
            return self._list_tf_datasets(arguments)
        if operation == "get_peak_motifs":
            return self._get_peak_motifs(arguments)
        return {
            "status": "error",
            "error": (
                "Unknown or missing operation. Use one of: "
                "get_tf_peaks_in_region, list_tf_datasets, get_peak_motifs."
            ),
        }

    # ------------------------------------------------------ peaks in region
    def _get_tf_peaks_in_region(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        chrom = arguments.get("chrom")
        start = arguments.get("start")
        end = arguments.get("end")
        if not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "chrom, start and end are required (e.g. chr1, 1000000, 1300000).",
            }
        try:
            start = int(start)
            end = int(end)
        except (TypeError, ValueError):
            return {"status": "error", "error": "start and end must be integers."}
        if start >= end:
            return {"status": "error", "error": "start must be less than end."}

        assembly = arguments.get("assembly") or "GRCh38"
        limit = self._clamp(arguments.get("limit"), default=100, lo=1, hi=1000)
        variables: Dict[str, Any] = {
            "assembly": assembly,
            "range": [{"chrom": str(chrom), "chrom_start": start, "chrom_end": end}],
            "limit": limit,
        }
        target = arguments.get("target")
        if target:
            variables["target"] = target
        biosample = arguments.get("biosample")
        if biosample:
            variables["biosample"] = biosample

        query = (
            "query($assembly:String,$target:String,$biosample:String,"
            "$range:[ChromosomeRangeInput!]!,$limit:Int){"
            " peaksrange(assembly:$assembly,target:$target,biosample:$biosample,"
            "range:$range,limit:$limit){ error{message} data } }"
        )
        res = self._post(query, variables)
        if "error" in res:
            return {"status": "error", "error": res["error"]}
        block = (res["data"] or {}).get("peaksrange") or {}
        if block.get("error"):
            return {"status": "error", "error": str(block["error"].get("message"))}
        peaks = block.get("data") or []
        return {
            "status": "success",
            "assembly": assembly,
            "region": f"{chrom}:{start}-{end}",
            "count": len(peaks),
            "peaks": peaks,
        }

    # ---------------------------------------------------------- tf datasets
    def _list_tf_datasets(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        target = arguments.get("target")
        if not target:
            return {
                "status": "error",
                "error": "target is required (a TF/factor name, e.g. CTCF).",
            }
        assembly = arguments.get("assembly") or "GRCh38"
        limit = self._clamp(arguments.get("limit"), default=25, lo=1, hi=200)
        variables: Dict[str, Any] = {"target": target, "assembly": assembly}
        biosample = arguments.get("biosample")
        if biosample:
            variables["biosample"] = biosample

        query = (
            "query($target:String,$assembly:String,$biosample:String){"
            " peakDataset(target:$target,processed_assembly:$assembly,"
            "biosample:$biosample){"
            " counts{ total biosamples targets }"
            " datasets{ accession target released biosample species project source"
            " lab{ friendly_name } } } }"
        )
        res = self._post(query, variables)
        if "error" in res:
            return {"status": "error", "error": res["error"]}
        block = (res["data"] or {}).get("peakDataset") or {}
        counts = block.get("counts") or {}
        datasets: List[Dict[str, Any]] = block.get("datasets") or []
        return {
            "status": "success",
            "target": target,
            "assembly": assembly,
            "total_datasets": counts.get("total", len(datasets)),
            "biosample_count": counts.get("biosamples"),
            "returned": min(len(datasets), limit),
            "datasets": datasets[:limit],
        }

    # ----------------------------------------------------------- peak motifs
    def _get_peak_motifs(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        peaks_accession = arguments.get("peaks_accession")
        factor = arguments.get("factor")
        if not peaks_accession and not factor:
            return {
                "status": "error",
                "error": "Provide peaks_accession (an ENCODE peak file, e.g. ENCFF660GHM) or factor.",
            }
        limit = self._clamp(arguments.get("limit"), default=10, lo=1, hi=100)
        # FactorBook types peaks_accession/factor/cell_type as GraphQL lists.
        variables: Dict[str, Any] = {"limit": limit}
        if peaks_accession:
            variables["peaks_accession"] = [peaks_accession]
        if factor:
            variables["factor"] = [factor]
        cell_type = arguments.get("cell_type")
        if cell_type:
            variables["cell_type"] = [cell_type]

        query = (
            "query($peaks_accession:[String],$factor:[String!],$cell_type:[String!],$limit:Int){"
            " meme_motifs(peaks_accession:$peaks_accession,factor:$factor,"
            "cell_type:$cell_type,limit:$limit){"
            " name factor cell_type peaks_accession consensus_regex e_value sites"
            " original_peaks flank_z_score flank_p_value shuffled_z_score"
            " shuffled_p_value } }"
        )
        res = self._post(query, variables)
        if "error" in res:
            return {"status": "error", "error": res["error"]}
        motifs = (res["data"] or {}).get("meme_motifs") or []
        return {
            "status": "success",
            "query": {k: v for k, v in variables.items() if k != "limit"},
            "count": len(motifs),
            "motifs": motifs,
        }

    # ----------------------------------------------------------------- helper
    @staticmethod
    def _clamp(value: Any, default: int, lo: int, hi: int) -> int:
        try:
            value = int(value)
        except (TypeError, ValueError):
            return default
        return max(lo, min(hi, value))
