# epigenomics_tool.py
"""
Epigenomics and methylation analysis tools for ToolUniverse.

Integrates data from:
- ENCODE Project (histone ChIP-seq, WGBS methylation, ATAC-seq, DNase-seq, annotations)
- UCSC Genome Browser (CpG islands, ENCODE4 cCREs, TF binding clusters)
- NCBI GEO (methylation array datasets, ChIP-seq datasets)
- Ensembl Regulatory Build (regulatory features, enhancers, promoters)

Optional auth: set ``NCBI_API_KEY`` to lift the NCBI E-utilities rate limit
from 3 req/sec to 10 req/sec (free, register at
https://www.ncbi.nlm.nih.gov/account/settings/). The tool works without it
but the GEO_* endpoints will burst-throttle (HTTP 429) under load.
"""

import json
import random
import re
import time
import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .credentials import get_credential
from .http_utils import upstream_reason
from .ncbi_eutils_tool import esearch_query_disclosure, wait_for_ncbi
from .tool_registry import register_tool

ENCODE_BASE_URL = "https://www.encodeproject.org"
UCSC_API_URL = "https://api.genome.ucsc.edu"
NCBI_EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
ENSEMBL_REST_URL = "https://rest.ensembl.org"

# Retry on transient upstream issues. NCBI E-utils 429s on burst; ENCODE/UCSC
# occasionally 503. Exponential backoff with jitter.
_RETRY_STATUS_CODES = {408, 429, 500, 502, 503, 504}
_MAX_RETRIES = 3
_GEO_SEARCH_ENDPOINTS = {
    "geo_methylation_search",
    "geo_chipseq_search",
    "geo_rnaseq_search",
    "geo_atacseq_search",
}


def _ucsc_csv(value):
    """UCSC packs repeated bigBed columns as one comma-joined string."""
    if value is None or value == "":
        return []
    if isinstance(value, list):
        return [str(part) for part in value]
    return [part for part in str(value).split(",") if part]


BIOSAMPLE_FIELD = "biosample_ontology.term_name"
ORGAN_FIELD = "biosample_ontology.organ_slims"

# A search listing leaves out most properties unless they are asked for by name
# (date_released, annotation_type and assembly among them), and sends about
# 40 kB an experiment when nothing is asked for.
_EXPERIMENT_FIELDS = [
    "accession",
    "assay_title",
    "assembly",
    "biosample_summary",
    BIOSAMPLE_FIELD,
    "date_released",
    "description",
    "lab.title",
    "status",
    "target.label",
]
_ANNOTATION_FIELDS = [
    "accession",
    "annotation_type",
    "assembly",
    BIOSAMPLE_FIELD,
    "date_released",
    "description",
    "status",
    "software_used.software.name",
]

_UCSC_ASSEMBLIES = {
    "grch38": "hg38",
    "grch37": "hg19",
    "grcm38": "mm10",
    "grcm39": "mm39",
}

_UCSC_TRACK_GENOMES = {
    "cpgIslandExt": "most assemblies",
    "cCREregistry": "hg38 and mm10",
    "encRegTfbsClustered": "hg38 and hg19",
}

# GEO's UID is the accession number plus an offset per record type.
_GEO_UID_OFFSETS = {"GSE": 200000000, "GPL": 100000000, "GSM": 300000000, "GDS": 0}


def _ucsc_assembly(genome: Any) -> str:
    text = str(genome or "hg38").strip()
    return _UCSC_ASSEMBLIES.get(text.lower(), text)


def _geo_uid(geo_id: Any) -> str:
    """Turn a GEO accession (GSE291249) into the UID esummary takes (200291249)."""
    text = str(geo_id).strip().upper()
    match = re.fullmatch(r"(GSE|GPL|GSM|GDS)(\d+)", text)
    if match:
        return str(_GEO_UID_OFFSETS[match.group(1)] + int(match.group(2)))
    return text


def _lab_title(exp: Dict[str, Any]) -> str:
    lab = exp.get("lab", {})
    return lab.get("title", "") if isinstance(lab, dict) else str(lab)


def _biosample_term(item: Dict[str, Any]) -> Optional[str]:
    ontology = item.get("biosample_ontology")
    return ontology.get("term_name") if isinstance(ontology, dict) else None


def _experiment_row(
    exp: Dict[str, Any], target_key: Optional[str] = None
) -> Dict[str, Any]:
    row = {
        "accession": exp.get("accession", ""),
        "assay_title": exp.get("assay_title", ""),
        "biosample_term_name": _biosample_term(exp),
        "biosample_summary": exp.get("biosample_summary", ""),
        "assembly": exp.get("assembly") or [],
        "description": exp.get("description", ""),
        "status": exp.get("status", ""),
        "lab": _lab_title(exp),
        "date_released": exp.get("date_released"),
    }
    if target_key:
        target = exp.get("target", {})
        row[target_key] = (
            target.get("label", "") if isinstance(target, dict) else str(target)
        )
    return row


def _annotation_row(ann: Dict[str, Any]) -> Dict[str, Any]:
    term = _biosample_term(ann)
    software = {
        (used.get("software") or {}).get("name")
        for used in ann.get("software_used") or []
        if isinstance(used, dict)
    }
    return {
        "accession": ann.get("accession", ""),
        "annotation_type": ann.get("annotation_type"),
        "description": ann.get("description", ""),
        "biosample_term_name": term,
        "biosample_summary": ann.get("biosample_summary") or term,
        "assembly": ann.get("assembly") or [],
        "software": sorted(name for name in software if name),
        "status": ann.get("status", ""),
        "date_released": ann.get("date_released"),
    }


def _encode_empty_result_note(biosample: Any = None, extra: Any = None) -> str:
    """Explain a genuinely empty ENCODE result, hinting at ontology spelling."""
    extra = extra or {}
    note = "No matching ENCODE experiments; this is a real zero-result answer. "
    if extra.get("corrected_filters"):
        note += (
            "Only the spelling in corrected_filters was changed; no filter was dropped."
        )
    else:
        note += "The filters are applied as given; none was dropped."
    if biosample:
        note += (
            f" ENCODE requires exact biosample names, so check '{biosample}' "
            "(e.g. 'K562', 'HepG2', 'liver', 'breast epithelium', 'MCF-7'). A whole "
            "organ such as 'brain' or 'breast' goes in the organ parameter. "
            "Use GEO_search_chipseq_datasets for disease-based searches."
        )
    return note


def _inject_ncbi_api_key(params: Dict[str, Any]) -> Dict[str, Any]:
    """If NCBI_API_KEY is set, append it to the params dict. 3→10 req/sec.

    Returns the same params dict (mutated) for chaining.
    """
    key = get_credential("NCBI_API_KEY")
    if key:
        params["api_key"] = key
    return params


def _request_with_backoff(url: str, *, timeout: int, **kwargs) -> requests.Response:
    """GET ``url`` with exponential-backoff retry on 429/5xx.

    Re-raises the final response's HTTPError after exhausting retries.
    Sleeps respect a ``Retry-After`` header when the server provides one.
    """
    last_resp = None
    for attempt in range(_MAX_RETRIES + 1):
        if url.startswith(NCBI_EUTILS_URL):
            wait_for_ncbi((kwargs.get("params") or {}).get("api_key"))
        last_resp = requests.get(url, timeout=timeout, **kwargs)
        if last_resp.status_code not in _RETRY_STATUS_CODES:
            return last_resp
        if attempt == _MAX_RETRIES:
            break
        # Honour Retry-After when present, otherwise exp-backoff + jitter
        retry_after = last_resp.headers.get("Retry-After")
        if retry_after and retry_after.isdigit():
            delay = min(float(retry_after), 30.0)
        else:
            delay = min(0.5 * (2**attempt) + random.uniform(0, 0.25), 8.0)
        time.sleep(delay)
    last_resp.raise_for_status()
    return last_resp


# How many GSM rows a search result carries per series. A ChIP-seq search
# returns 20 series and GEO's esummary answers every sample of each -- 82 for
# GSE313540 alone -- so the whole list would be the bulk of the response for a
# tool whose job is to find series. Capped and disclosed, per the row-axis
# convention: `n_samples` is the true count, `samples_truncated` says the list
# is a prefix, and GEO_get_dataset_info returns the rest.
SAMPLES_PER_DATASET = 20


def _geo_sample_rows(uid_data, cap):
    """The series' GSM accessions and titles, capped when `cap` is set.

    GEO's esummary answers `samples: [{accession, title}]` per series and the
    search tools returned only `n_samples`, the count. The accession is what
    identifies a run to download, so a ChIP-seq search that reports "82
    samples" and no accessions ends at a number. The tools' own description
    said GSM records were "excluded upstream", which is true of the esearch
    entry-type filter (`gse[ETYP]`) and not of this list.
    """
    samples = uid_data.get("samples")
    if not isinstance(samples, list):
        return {"samples": [], "samples_returned": 0, "samples_truncated": False}
    rows = [
        {"accession": s.get("accession"), "title": s.get("title")}
        for s in samples
        if isinstance(s, dict)
    ]
    page = rows if cap is None else rows[:cap]
    return {
        "samples": page,
        "samples_returned": len(page),
        "samples_truncated": len(page) < len(rows),
    }


def _geo_search_metadata(query, term, organism, esearch):
    """Response metadata for a GEO dataset search, including GEO's own report
    that it did not run the query as asked.

    Fix-54A-1: ``search_term`` reported the term as SUBMITTED, but GEO's
    esearch drops phrases it cannot match and answers the remainder, so the
    field naming the executed query was the one field stating it wrongly.
    Measured: query "breast cancer zzzqqqxyz nonexistentterm12345" returned
    total 205972 -- identical to "breast cancer" alone -- with both nonsense
    phrases in errorlist.phrasesnotfound and nothing said to the caller.

    Shared by the four ``_geo_*_search`` methods, which differ only in the
    ``term`` they build; stated once so the disclosure cannot be added to three
    of them and forgotten in the fourth.
    """
    metadata = {
        "source": "NCBI GEO (ncbi.nlm.nih.gov/geo)",
        "query": query,
        "search_term": term,
        "organism": organism,
    }
    disclosure = esearch_query_disclosure(esearch, source="GEO")
    if disclosure:
        metadata["query_disclosure"] = disclosure
    return metadata


@register_tool("EpigenomicsTool")
class EpigenomicsTool(BaseTool):
    """
    Tool for epigenomics and methylation analysis across multiple databases.

    Supports:
    - ENCODE histone ChIP-seq, methylation (WGBS/RRBS), chromatin accessibility
    - ENCODE annotations (cCREs, chromatin states)
    - GEO methylation and ChIP-seq dataset search
    - Ensembl regulatory features

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "histone_chipseq")

    _ORGANISM_ALIASES = {
        "human": "Homo sapiens",
        "homo sapiens": "Homo sapiens",
        "mouse": "Mus musculus",
        "mus musculus": "Mus musculus",
        "rat": "Rattus norvegicus",
        "zebrafish": "Danio rerio",
        "fly": "Drosophila melanogaster",
        "worm": "Caenorhabditis elegans",
    }

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the epigenomics API call."""
        # Normalize organism aliases to scientific names required by ENCODE API
        if "organism" in arguments:
            org = arguments["organism"].lower()
            if org in self._ORGANISM_ALIASES:
                arguments = dict(arguments, organism=self._ORGANISM_ALIASES[org])
        if self.endpoint in _GEO_SEARCH_ENDPOINTS:
            limit = arguments.get("limit")
            if limit is None:
                limit = arguments.get("max_results", 20)
            offset = arguments.get("offset", 0)
            if (
                isinstance(limit, bool)
                or not isinstance(limit, int)
                or not 1 <= limit <= 100
            ):
                return {
                    "status": "error",
                    "error": "limit must be an integer between 1 and 100",
                    "parameter": "limit",
                }
            if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
                return {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                    "parameter": "offset",
                }
        try:
            result = self._dispatch(arguments)
            if isinstance(result, dict) and "status" not in result:
                if "error" in result:
                    return {"status": "error", **result}
                return {"status": "success", **result}
            return result
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"API HTTP error: {status}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _dispatch(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint based on config."""
        if self.endpoint == "histone_chipseq":
            return self._encode_histone_search(arguments)
        elif self.endpoint == "methylation":
            return self._encode_methylation_search(arguments)
        elif self.endpoint == "chromatin_accessibility":
            return self._encode_chromatin_accessibility_search(arguments)
        elif self.endpoint == "annotations":
            return self._encode_annotations_search(arguments)
        elif self.endpoint == "chromatin_state":
            return self._encode_chromatin_state_search(arguments)
        elif self.endpoint == "geo_methylation_search":
            return self._geo_methylation_search(arguments)
        elif self.endpoint == "geo_chipseq_search":
            return self._geo_chipseq_search(arguments)
        elif self.endpoint == "geo_dataset_details":
            return self._geo_dataset_details(arguments)
        elif self.endpoint == "ensembl_regulatory":
            return self._ensembl_regulatory_features(arguments)
        elif self.endpoint == "geo_rnaseq_search":
            return self._geo_rnaseq_search(arguments)
        elif self.endpoint == "geo_atacseq_search":
            return self._geo_atacseq_search(arguments)
        elif self.endpoint == "encode_rnaseq":
            return self._encode_rnaseq_search(arguments)
        elif self.endpoint == "encode_hic":
            return self._encode_hic_search(arguments)
        elif self.endpoint == "encode_microrna":
            return self._encode_microrna_search(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    # =========================================================================
    # ENCODE Search Tools
    # =========================================================================

    def _encode_search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Generic ENCODE search helper.

        ENCODE answers a facet combination that matches nothing with HTTP 404
        carrying a perfectly valid body ({"total": 0, "@graph": [],
        "notification": "No results found"}). Treating that as a transport
        error made callers either retry with a filter removed -- returning
        another species' experiments under the requested organism -- or report
        a genuine zero-result query as "API HTTP error: 404". Parse the body,
        as encode_tool.py::_http_get already does.
        """
        url = f"{ENCODE_BASE_URL}/search/"
        params = {**params, "format": "json"}
        params["field"] = (
            _ANNOTATION_FIELDS
            if params.get("type") == "Annotation"
            else _EXPERIMENT_FIELDS
        )
        response = _request_with_backoff(
            url,
            params=params,
            headers={"Accept": "application/json"},
            timeout=self.timeout,
        )
        if response.status_code == 404:
            try:
                body = response.json()
            except ValueError:
                response.raise_for_status()
            else:
                if isinstance(body, dict) and "@graph" in body:
                    return body
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _add_biosample(params: Dict[str, Any], arguments: Dict[str, Any]):
        """Put the biosample and organ filters into params; return the biosample."""
        biosample = next(
            (
                arguments[name]
                for name in (
                    "biosample_term_name",
                    "biosample",
                    "biosample_term",
                    "cell_type",
                    "tissue",
                )
                if arguments.get(name)
            ),
            None,
        )
        if biosample:
            params[BIOSAMPLE_FIELD] = biosample
        if arguments.get("organ"):
            params[ORGAN_FIELD] = arguments["organ"]
        return biosample

    # Filters whose values ENCODE lists as facets of a search.
    _NAMED_FILTERS = (
        BIOSAMPLE_FIELD,
        ORGAN_FIELD,
        "target.label",
        "assay_title",
        "annotation_type",
        "assembly",
    )

    def _encode_find(self, params: Dict[str, Any]):
        """Search; when nothing matches, find out whether a filter was misspelt.

        ENCODE matches names exactly, so 'k562' finds nothing. A value that
        differs from ENCODE's only in case is corrected and searched again.
        If there is still nothing, asking without one filter gives the values
        of that filter that do have results. No filter is ever dropped from
        the answer. Returns (raw answer, extra metadata).
        """
        raw = self._encode_search(params)
        named = [f for f in self._NAMED_FILTERS if params.get(f)]
        if raw.get("total") or raw.get("@graph") or not named:
            return raw, {}
        extra: Dict[str, Any] = {}

        known = self._encode_terms({k: v for k, v in params.items() if k not in named})
        corrected = {}
        for field in named:
            asked = str(params[field])
            terms = known.get(field, [])
            same = [t for t in terms if t.casefold() == asked.casefold()]
            if same and asked not in same:
                corrected[field] = same[0]
        if corrected:
            extra["corrected_filters"] = {
                str(params[f]): value for f, value in corrected.items()
            }
            params = {**params, **corrected}
            raw = self._encode_search(params)
            if raw.get("total"):
                return raw, extra

        for field in named:
            asked = str(params[field]).casefold()
            without = {k: v for k, v in params.items() if k != field}
            terms = self._encode_terms(without).get(field, [])
            if field == BIOSAMPLE_FIELD and asked in known.get(ORGAN_FIELD, []):
                # 'brain' is an organ in ENCODE, not one of its biosamples.
                in_organ = self._encode_terms({**without, ORGAN_FIELD: asked})
                if in_organ.get(field):
                    terms = in_organ[field]
                    extra["organ_hint"] = (
                        f"'{asked}' is an organ in ENCODE: search again with "
                        f"organ='{asked}' instead of the biosample."
                    )
            words = [w for w in re.split(r"[\W_]+", asked) if len(w) > 2] + [asked]
            close = [t for t in terms if any(w in t.casefold() for w in words)]
            if terms:
                values = close or terms
                extra.setdefault("values_with_results", {})[field] = values[:25]
                if len(values) > 25:
                    extra.setdefault("values_with_results_total", {})[field] = len(
                        values
                    )
        return raw, extra

    def _encode_terms(self, params: Dict[str, Any]) -> Dict[str, list]:
        """The values each field takes over the results of a search."""
        try:
            raw = self._encode_search({**params, "limit": 0})
        except (requests.RequestException, ValueError):
            return {}
        return {
            facet.get("field"): [
                str(term["key"])
                for term in facet.get("terms") or []
                if term.get("doc_count")
            ]
            for facet in raw.get("facets") or []
        }

    @staticmethod
    def _is_histone_mark(target: str) -> bool:
        """Return True if target looks like a histone modification (e.g. H3K27ac, H3K4me3)."""
        return bool(re.match(r"^H[1-4][A-Z0-9]", target, re.IGNORECASE))

    def _encode_histone_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search ENCODE histone or TF ChIP-seq experiments."""
        histone_mark = arguments.get("histone_mark") or arguments.get("target")

        # Auto-detect TF targets and route to the correct ENCODE assay type
        if histone_mark and not self._is_histone_mark(histone_mark):
            assay_title = "TF ChIP-seq"
        else:
            assay_title = "Histone ChIP-seq"

        params = {
            "type": "Experiment",
            "assay_title": assay_title,
            "status": "released",
        }

        if histone_mark:
            params["target.label"] = histone_mark

        biosample = self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["replicates.library.biosample.organism.scientific_name"] = organism

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        # A zero-result combination now comes back as total 0 rather than an
        # exception. Retrying without the organism filter used to answer
        # "human midbrain H3K4me3" with four Mus musculus embryo experiments
        # while still reporting organism="Homo sapiens", so no filter is
        # dropped here -- an empty answer is reported as empty.
        raw, extra = self._encode_find(params)
        if not raw.get("@graph"):
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "ENCODE",
                    "total": 0,
                    "organism": organism,
                    "note": _encode_empty_result_note(biosample, extra),
                    **extra,
                },
            }

        experiments = [
            _experiment_row(exp, target_key="histone_mark")
            for exp in raw.get("@graph", [])
        ]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "experiments": experiments,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "assay": assay_title,
                "histone_mark_filter": histone_mark,
                "organism": organism,
            },
        }

    def _encode_methylation_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search ENCODE methylation experiments (WGBS/RRBS)."""
        assay_type = arguments.get("assay_type", "WGBS")
        params = {
            "type": "Experiment",
            "assay_title": assay_type,
            "status": "released",
        }

        self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["replicates.library.biosample.organism.scientific_name"] = organism

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        raw, extra = self._encode_find(params)

        experiments = [_experiment_row(exp) for exp in raw.get("@graph", [])]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "experiments": experiments,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "assay": assay_type,
                "organism": organism,
            },
        }

    def _encode_chromatin_accessibility_search(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Search ENCODE chromatin accessibility experiments (ATAC-seq / DNase-seq)."""
        assay_type = arguments.get("assay_type", "ATAC-seq")
        params = {
            "type": "Experiment",
            "assay_title": assay_type,
            "status": "released",
        }

        biosample = self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["replicates.library.biosample.organism.scientific_name"] = organism

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        # No filter is dropped on an empty result -- see _encode_search.
        raw, extra = self._encode_find(params)
        if not raw.get("@graph"):
            return {
                "status": "success",
                "data": [],
                "metadata": {
                    "source": "ENCODE",
                    "total": 0,
                    "organism": organism,
                    "note": _encode_empty_result_note(biosample, extra),
                    **extra,
                },
            }

        experiments = [_experiment_row(exp) for exp in raw.get("@graph", [])]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "experiments": experiments,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "assay": assay_type,
                "organism": organism,
            },
        }

    def _encode_annotations_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search ENCODE annotations (cCREs, chromatin states)."""
        annotation_type = arguments.get(
            "annotation_type", "candidate Cis-Regulatory Elements"
        )
        params = {
            "type": "Annotation",
            "annotation_type": annotation_type,
            "status": "released",
        }

        self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["organism.scientific_name"] = organism

        assembly = arguments.get("assembly")
        if assembly is None:
            # Human annotations exist on two builds, mouse ones on one: asking
            # for GRCh38 whatever the organism found nothing for mouse.
            assembly = {"Homo sapiens": "GRCh38", "Mus musculus": "mm10"}.get(organism)
        assembly = {"hg38": "GRCh38", "grcm38": "mm10", "grcm39": "mm39"}.get(
            str(assembly).lower(), assembly
        )
        if assembly:
            params["assembly"] = assembly

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        raw, extra = self._encode_find(params)

        annotations = [_annotation_row(ann) for ann in raw.get("@graph", [])]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "annotations": annotations,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "annotation_type": annotation_type,
                "organism": organism,
                "assembly": assembly,
            },
        }

    def _encode_chromatin_state_search(
        self, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Search ENCODE chromatin state annotations (ChromHMM)."""
        params = {
            "type": "Annotation",
            "annotation_type": "chromatin state",
            "status": "released",
        }

        self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["organism.scientific_name"] = organism

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        raw, extra = self._encode_find(params)

        annotations = [_annotation_row(ann) for ann in raw.get("@graph", [])]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "annotations": annotations,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "annotation_type": "chromatin state",
                "organism": organism,
            },
        }

    # =========================================================================
    # GEO Search Tools
    # =========================================================================

    def _geo_esearch(
        self, term: str, limit: int = 20, offset: int = 0
    ) -> Dict[str, Any]:
        """Search GEO datasets via NCBI E-utilities.

        Uses NCBI_API_KEY from env when set (lifts the rate cap from 3 to
        10 req/sec) and retries on 429/5xx with exponential backoff.
        """
        url = f"{NCBI_EUTILS_URL}/esearch.fcgi"
        params = _inject_ncbi_api_key(
            {
                "db": "gds",
                "term": term,
                "retmax": limit,
                "retstart": offset,
                "retmode": "json",
            }
        )
        response = _request_with_backoff(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _geo_page_fields(
        total: int, ids: list, datasets: list, limit: int, offset: int
    ) -> Dict[str, Any]:
        """Describe the exact GSE candidate page and ESummary parse completeness."""
        candidate_returned = len(ids)
        returned = len(datasets)
        has_more = offset + candidate_returned < total
        return {
            "returned": returned,
            "candidate_returned": candidate_returned,
            "omitted_records": candidate_returned - returned,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": (
                offset + candidate_returned if candidate_returned and has_more else None
            ),
            "truncated": has_more,
        }

    def _geo_esummary(self, ids: list) -> Dict[str, Any]:
        """Get summary for GEO dataset IDs via NCBI E-utilities.

        Uses NCBI_API_KEY when set + retries on 429/5xx.
        """
        if not ids:
            return {"result": {}}
        url = f"{NCBI_EUTILS_URL}/esummary.fcgi"
        params = _inject_ncbi_api_key(
            {
                "db": "gds",
                "id": ",".join(str(i) for i in ids),
                "retmode": "json",
            }
        )
        response = _request_with_backoff(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    def _geo_methylation_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search GEO for methylation array datasets."""
        query = arguments.get("query", "")
        organism = arguments.get("organism", "Homo sapiens")
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)

        # Feature-70A-008: avoid double-adding "methylation" if query already contains it
        term_parts = [query]
        if "methylation" not in query.lower():
            term_parts.append("methylation")
        if organism:
            term_parts.append(f"{organism}[Organism]")
        term_parts.append("gse[ETYP]")
        term = " AND ".join(term_parts)

        search_result = self._geo_esearch(term, limit, offset)
        esearch = search_result.get("esearchresult", {})
        total = int(esearch.get("count", 0))
        ids = esearch.get("idlist", [])

        metadata = _geo_search_metadata(query, term, organism, esearch)

        datasets = []
        if ids:
            summary_result = self._geo_esummary(ids)
            result = summary_result.get("result", {})
            for uid in ids:
                uid_data = result.get(str(uid), {})
                if not isinstance(uid_data, dict) or "accession" not in uid_data:
                    continue
                # Defensive check: the ESearch term already restricts to GSE,
                # but never relabel any unexpected GSM/GPL record as a dataset.
                acc = uid_data.get("accession", "")
                if not acc.startswith("GSE"):
                    continue
                datasets.append(
                    {
                        "accession": acc,
                        "title": uid_data.get("title", ""),
                        "summary": uid_data.get("summary", "")[:500],
                        "platform": uid_data.get("gpl"),
                        "organism": uid_data.get("taxon", ""),
                        "n_samples": uid_data.get("n_samples") or 0,
                        "date_published": uid_data.get("pdat"),
                        "pubmed_ids": uid_data.get("pubmedids") or [],
                        **_geo_sample_rows(uid_data, SAMPLES_PER_DATASET),
                    }
                )

        return {
            "status": "success",
            "data": {
                "total": total,
                "datasets": datasets,
                **self._geo_page_fields(total, ids, datasets, limit, offset),
            },
            "metadata": metadata,
        }

    def _geo_chipseq_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search GEO for ChIP-seq datasets."""
        query = arguments.get("query", "")
        organism = arguments.get("organism", "Homo sapiens")
        limit = arguments.get("limit", 20)
        offset = arguments.get("offset", 0)

        # Build search term with ChIP-seq context
        term_parts = [query, "ChIP-seq"]
        if organism:
            term_parts.append(f"{organism}[Organism]")
        term_parts.append("gse[ETYP]")
        term = " AND ".join(term_parts)

        search_result = self._geo_esearch(term, limit, offset)
        esearch = search_result.get("esearchresult", {})
        total = int(esearch.get("count", 0))
        ids = esearch.get("idlist", [])

        metadata = _geo_search_metadata(query, term, organism, esearch)

        datasets = []
        if ids:
            summary_result = self._geo_esummary(ids)
            result = summary_result.get("result", {})
            for uid in ids:
                uid_data = result.get(str(uid), {})
                if not isinstance(uid_data, dict) or "accession" not in uid_data:
                    continue
                # Defensive check against an upstream type-filter regression.
                acc = uid_data.get("accession", "")
                if not acc.startswith("GSE"):
                    continue
                datasets.append(
                    {
                        "accession": acc,
                        "title": uid_data.get("title", ""),
                        "summary": uid_data.get("summary", "")[:500],
                        "organism": uid_data.get("taxon", ""),
                        "n_samples": uid_data.get("n_samples") or 0,
                        "date_published": uid_data.get("pdat"),
                        "pubmed_ids": uid_data.get("pubmedids") or [],
                        **_geo_sample_rows(uid_data, SAMPLES_PER_DATASET),
                    }
                )

        return {
            "status": "success",
            "data": {
                "total": total,
                "datasets": datasets,
                **self._geo_page_fields(total, ids, datasets, limit, offset),
            },
            "metadata": metadata,
        }

    def _geo_dataset_details(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed metadata for a GEO dataset."""
        geo_id = arguments.get("geo_id", "")
        if not geo_id:
            return {
                "status": "error",
                "error": "geo_id parameter is required (e.g., 'GSE291249')",
            }

        uid = _geo_uid(geo_id)
        summary_result = self._geo_esummary([uid])
        result = summary_result.get("result", {})
        uid_data = result.get(uid, {})

        if not isinstance(uid_data, dict) or "accession" not in uid_data:
            return {
                "status": "error",
                "error": f"Dataset with ID '{geo_id}' not found in GEO. Expected a "
                "GEO accession such as 'GSE291249'.",
            }

        ftplink = uid_data.get("ftplink", "")
        suppfile = uid_data.get("suppfile", "")
        supp_data = []
        if ftplink:
            supp_data.append(ftplink)
        if suppfile:
            supp_data.append(suppfile)

        return {
            "status": "success",
            "data": {
                "accession": uid_data.get("accession", ""),
                "title": uid_data.get("title", ""),
                "summary": uid_data.get("summary", ""),
                "experiment_type": uid_data.get("gdstype"),
                "platform": uid_data.get("gpl"),
                "organism": uid_data.get("taxon", ""),
                "n_samples": uid_data.get("n_samples") or 0,
                "date_published": uid_data.get("pdat"),
                "pubmed_ids": uid_data.get("pubmedids") or [],
                # The NCBI BioProject accession (e.g. PRJNA1373229). GEO's
                # esummary answers it on every sequencing series and it is the
                # cross-reference into SRA, where the raw reads behind a
                # methylation/ChIP dataset actually live. Dropping it left the
                # "details" with no route to the underlying data.
                "bioproject": uid_data.get("bioproject") or None,
                # No cap here: this call names one series, so the whole sample
                # list is what was asked for.
                **_geo_sample_rows(uid_data, None),
                "supplementary_data": supp_data if supp_data else None,
            },
            "metadata": {
                "source": "NCBI GEO (ncbi.nlm.nih.gov/geo)",
                "geo_id": geo_id,
            },
        }

    def _geo_rnaseq_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search GEO for RNA-seq datasets."""
        query = arguments.get("query", "")
        organism = arguments.get("organism", "Homo sapiens")
        limit = arguments.get("limit") or arguments.get("max_results") or 20
        offset = arguments.get("offset", 0)

        term_parts = [query, "RNA-seq"]
        if organism:
            term_parts.append(f"{organism}[Organism]")
        term_parts.append("gse[ETYP]")
        term = " AND ".join(t for t in term_parts if t)

        search_result = self._geo_esearch(term, limit, offset)
        esearch = search_result.get("esearchresult", {})
        total = int(esearch.get("count", 0))
        ids = esearch.get("idlist", [])

        metadata = _geo_search_metadata(query, term, organism, esearch)

        datasets = []
        if ids:
            summary_result = self._geo_esummary(ids)
            result = summary_result.get("result", {})
            for uid in ids:
                uid_data = result.get(str(uid), {})
                if not isinstance(uid_data, dict) or "accession" not in uid_data:
                    continue
                acc = uid_data.get("accession", "")
                if not acc.startswith("GSE"):
                    continue
                datasets.append(
                    {
                        "accession": acc,
                        "title": uid_data.get("title", ""),
                        "summary": uid_data.get("summary", "")[:500],
                        "organism": uid_data.get("taxon", ""),
                        "n_samples": uid_data.get("n_samples") or 0,
                        "date_published": uid_data.get("pdat"),
                        "pubmed_ids": uid_data.get("pubmedids") or [],
                        **_geo_sample_rows(uid_data, SAMPLES_PER_DATASET),
                    }
                )

        return {
            "status": "success",
            "data": {
                "total": total,
                "datasets": datasets,
                **self._geo_page_fields(total, ids, datasets, limit, offset),
            },
            "metadata": metadata,
        }

    def _geo_atacseq_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search GEO for ATAC-seq datasets (chromatin accessibility)."""
        query = arguments.get("query", "")
        organism = arguments.get("organism", "Homo sapiens")
        limit = arguments.get("limit") or arguments.get("max_results") or 20
        offset = arguments.get("offset", 0)

        term_parts = [query, "ATAC-seq"]
        if organism:
            term_parts.append(f"{organism}[Organism]")
        term_parts.append("gse[ETYP]")
        term = " AND ".join(t for t in term_parts if t)

        search_result = self._geo_esearch(term, limit, offset)
        esearch = search_result.get("esearchresult", {})
        total = int(esearch.get("count", 0))
        ids = esearch.get("idlist", [])

        metadata = _geo_search_metadata(query, term, organism, esearch)

        datasets = []
        if ids:
            summary_result = self._geo_esummary(ids)
            result = summary_result.get("result", {})
            for uid in ids:
                uid_data = result.get(str(uid), {})
                if not isinstance(uid_data, dict) or "accession" not in uid_data:
                    continue
                acc = uid_data.get("accession", "")
                if not acc.startswith("GSE"):
                    continue
                datasets.append(
                    {
                        "accession": acc,
                        "title": uid_data.get("title", ""),
                        "summary": uid_data.get("summary", "")[:500],
                        "organism": uid_data.get("taxon", ""),
                        "n_samples": uid_data.get("n_samples") or 0,
                        "date_published": uid_data.get("pdat"),
                        "pubmed_ids": uid_data.get("pubmedids") or [],
                        **_geo_sample_rows(uid_data, SAMPLES_PER_DATASET),
                    }
                )

        return {
            "status": "success",
            "data": {
                "total": total,
                "datasets": datasets,
                **self._geo_page_fields(total, ids, datasets, limit, offset),
            },
            "metadata": metadata,
        }

    def _encode_rnaseq_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search ENCODE RNA-seq experiments by biosample, organism, or assay type."""
        organism = arguments.get("organism", "Homo sapiens")
        assay_type = arguments.get("assay_type", "total RNA-seq")
        limit = arguments.get("limit", 25)

        # Normalize common aliases for ENCODE RNA-seq assay titles
        _assay_map = {
            "total": "total RNA-seq",
            "polya": "polyA plus RNA-seq",
            "poly-a": "polyA plus RNA-seq",
            "polyA": "polyA plus RNA-seq",
            "mirna": "microRNA-seq",
            "microrna": "microRNA-seq",
            "small": "small RNA-seq",
        }
        assay_type = _assay_map.get(assay_type.lower(), assay_type)

        params = {
            "type": "Experiment",
            "assay_title": assay_type,
            "status": "released",
        }
        biosample = self._add_biosample(params, arguments)
        if organism:
            params["replicates.library.biosample.organism.scientific_name"] = organism
        params["limit"] = min(int(limit), 100)

        # No filter is dropped on an empty result -- see _encode_search.
        raw, extra = self._encode_find(params)

        # Some cell lines (e.g. HeLa-S3) have no total RNA-seq but do have
        # polyA plus RNA-seq.
        if raw.get("total", 0) == 0 and biosample and assay_type == "total RNA-seq":
            polya_raw, polya_extra = self._encode_find(
                {**params, "assay_title": "polyA plus RNA-seq"}
            )
            if polya_raw.get("total", 0) > 0:
                raw, assay_type = polya_raw, "polyA plus RNA-seq"
                extra = {
                    **polya_extra,
                    "assay_substituted": "No total RNA-seq for this biosample; "
                    "these are its polyA plus RNA-seq experiments.",
                }

        experiments = [_experiment_row(exp) for exp in raw.get("@graph", [])]

        metadata: Dict[str, Any] = {
            "source": "ENCODE Project (encodeproject.org)",
            **extra,
            "assay_type": assay_type,
            "organism": organism,
            "note": "Available assay types: 'total RNA-seq', 'polyA plus RNA-seq', 'small RNA-seq', 'microRNA-seq'.",
        }
        if raw.get("total", 0) == 0 and biosample:
            metadata["note"] = (
                f"No results for biosample='{biosample}' with assay_type='{assay_type}'. "
                "Try a different assay_type: 'polyA plus RNA-seq', 'small RNA-seq', 'microRNA-seq'. "
                "ENCODE requires exact ontology names (e.g., 'K562', 'HepG2', 'liver')."
            )
        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "experiments": experiments,
            },
            "metadata": metadata,
        }

    # =========================================================================
    # Ensembl Regulatory Features
    # =========================================================================

    def _ensembl_regulatory_features(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get Ensembl regulatory features for a genomic region."""
        species = arguments.get("species", "homo_sapiens")
        chrom = arguments.get("chrom", "")
        start = arguments.get("start")
        end = arguments.get("end")

        if not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "chrom, start, and end parameters are required",
            }

        # Ensure region is not too large (max 5Mb)
        if end - start > 5000000:
            return {
                "status": "error",
                "error": "Region too large. Maximum region size is 5 Mb.",
            }

        url = (
            f"{ENSEMBL_REST_URL}/overlap/region/{species}/{chrom}:{start}-{end}"
            f"?feature=regulatory;content-type=application/json"
        )
        # Ensembl REST API can be slow - use 90s timeout
        response = requests.get(url, timeout=max(self.timeout, 90))
        response.raise_for_status()
        raw = response.json()

        features = []
        for feat in raw:
            features.append(
                {
                    "id": feat.get("id", ""),
                    "description": feat.get("description", ""),
                    "feature_type": feat.get("feature_type", ""),
                    "start": feat.get("start"),
                    "end": feat.get("end"),
                    "strand": feat.get("strand", 0),
                    "seq_region_name": feat.get("seq_region_name", ""),
                    # Which build asserted the element, and its flanking
                    # bounds. The Regulatory Build gives a core start/end and
                    # an extended pair; an overlap test against the core
                    # alone is a different question from one against the
                    # extended region.
                    "source": feat.get("source", ""),
                    "extended_start": feat.get("extended_start"),
                    "extended_end": feat.get("extended_end"),
                }
            )

        return {
            "status": "success",
            "data": {
                "species": species,
                "region": f"{chrom}:{start}-{end}",
                "feature_count": len(features),
                "regulatory_features": features,
            },
            "metadata": {
                "source": "Ensembl Regulatory Build (rest.ensembl.org)",
                "species": species,
                "region": f"{chrom}:{start}-{end}",
            },
        }

    # =========================================================================
    # ENCODE Hi-C / 3D Genome Tools
    # =========================================================================

    def _encode_hic_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search ENCODE Hi-C and intact Hi-C experiments for 3D genome data."""
        assay_type = arguments.get("assay_type", "intact Hi-C")
        params = {
            "type": "Experiment",
            "assay_title": assay_type,
            "status": "released",
        }

        self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["replicates.library.biosample.organism.scientific_name"] = organism

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        raw, extra = self._encode_find(params)

        experiments = [_experiment_row(exp) for exp in raw.get("@graph", [])]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "experiments": experiments,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "assay": assay_type,
                "organism": organism,
            },
        }

    # =========================================================================
    # ENCODE microRNA-seq Tools
    # =========================================================================

    def _encode_microrna_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search ENCODE microRNA-seq experiments."""
        params = {
            "type": "Experiment",
            "assay_title": "microRNA-seq",
            "status": "released",
        }

        self._add_biosample(params, arguments)

        organism = arguments.get("organism", "Homo sapiens")
        if organism:
            params["replicates.library.biosample.organism.scientific_name"] = organism

        limit = arguments.get("limit", 25)
        params["limit"] = min(int(limit), 100)

        raw, extra = self._encode_find(params)

        experiments = [_experiment_row(exp) for exp in raw.get("@graph", [])]

        return {
            "status": "success",
            "data": {
                "total": raw.get("total", 0),
                "experiments": experiments,
            },
            "metadata": {
                "source": "ENCODE Project (encodeproject.org)",
                **extra,
                "assay": "microRNA-seq",
                "organism": organism,
            },
        }


@register_tool("UCSCEpigenomicsTool")
class UCSCEpigenomicsTool(BaseTool):
    """
    UCSC Genome Browser epigenomics-specific tools.

    Provides access to:
    - CpG island annotations
    - ENCODE4 candidate cis-Regulatory Elements (cCREs)
    - Transcription Factor binding site clusters

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "cpg_islands")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the UCSC epigenomics API call."""
        try:
            return self._dispatch(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"UCSC API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to UCSC API."}
        except requests.exceptions.HTTPError as e:
            status = e.response.status_code if e.response is not None else "unknown"
            return {"status": "error", "error": f"UCSC API HTTP error: {status}"}
        except ValueError as e:
            return {"status": "error", "error": str(e)}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _dispatch(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        if self.endpoint == "cpg_islands":
            return self._get_cpg_islands(arguments)
        elif self.endpoint == "encode_ccres":
            return self._get_encode_ccres(arguments)
        elif self.endpoint == "tf_binding":
            return self._get_tf_binding_clusters(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    def _ucsc_get_track(
        self, genome: str, track: str, chrom: str, start: int, end: int
    ) -> Dict[str, Any]:
        """Helper to fetch UCSC track data."""
        response = requests.get(
            f"{UCSC_API_URL}/getData/track",
            params={
                "genome": genome,
                "track": track,
                "chrom": chrom,
                "start": start,
                "end": end,
            },
            timeout=self.timeout,
        )
        if response.status_code == 400:
            reason = upstream_reason(response)
            if "can not find track" in reason:
                reason = (
                    f"UCSC has no {track} track for genome {genome}; "
                    f"it exists for {_UCSC_TRACK_GENOMES[track]}"
                )
            raise ValueError(reason or "UCSC refused the request (HTTP 400)")
        response.raise_for_status()
        return response.json()

    def _get_cpg_islands(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get CpG island annotations for a genomic region."""
        genome = _ucsc_assembly(arguments.get("genome"))
        chrom = arguments.get("chrom", "")
        start = arguments.get("start")
        end = arguments.get("end")

        if not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "chrom, start, and end parameters are required",
            }

        raw = self._ucsc_get_track(genome, "cpgIslandExt", chrom, start, end)
        items = raw.get("cpgIslandExt", [])
        if not isinstance(items, list):
            items = []

        cpg_islands = []
        for item in items:
            cpg_islands.append(
                {
                    "chrom": item.get("chrom", ""),
                    "chromStart": item.get("chromStart"),
                    "chromEnd": item.get("chromEnd"),
                    "name": item.get("name", ""),
                    "length": item.get("length", 0),
                    "cpgNum": item.get("cpgNum", 0),
                    "gcNum": item.get("gcNum", 0),
                    "perCpg": item.get("perCpg", 0),
                    "perGc": item.get("perGc", 0),
                    "obsExp": item.get("obsExp", 0),
                }
            )

        return {
            "status": "success",
            "data": {
                "genome": genome,
                "region": f"{chrom}:{start}-{end}",
                "cpg_island_count": len(cpg_islands),
                "cpg_islands": cpg_islands,
            },
            "metadata": {
                "source": "UCSC Genome Browser (api.genome.ucsc.edu)",
                "track": "cpgIslandExt",
                "genome": genome,
            },
        }

    def _get_encode_ccres(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get ENCODE4 candidate cis-Regulatory Elements for a genomic region."""
        genome = _ucsc_assembly(arguments.get("genome"))
        chrom = arguments.get("chrom", "")
        start = arguments.get("start")
        end = arguments.get("end")

        if not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "chrom, start, and end parameters are required",
            }

        raw = self._ucsc_get_track(genome, "cCREregistry", chrom, start, end)
        items = raw.get("cCREregistry", [])
        if not isinstance(items, list):
            items = []

        ccres = []
        for item in items:
            ccres.append(
                {
                    "name": item.get("name", ""),
                    "chrom": item.get("chrom", ""),
                    "chromStart": item.get("chromStart"),
                    "chromEnd": item.get("chromEnd"),
                    "cCRE_class": item.get("cCRE_class", ""),
                    "DNase_maxZ": item.get("DNase_maxZ", 0),
                    "H3K4me3_maxZ": item.get("H3K4me3_maxZ", 0),
                    "H3K27ac_maxZ": item.get("H3K27ac_maxZ", 0),
                    "CTCF_maxZ": item.get("CTCF_maxZ", 0),
                }
            )

        return {
            "status": "success",
            "data": {
                "genome": genome,
                "region": f"{chrom}:{start}-{end}",
                "ccre_count": len(ccres),
                "ccres": ccres,
            },
            "metadata": {
                "source": "UCSC Genome Browser / ENCODE4 (api.genome.ucsc.edu)",
                "track": "cCREregistry",
                "genome": genome,
            },
        }

    def _get_tf_binding_clusters(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get TF binding site clusters from ENCODE3."""
        genome = _ucsc_assembly(arguments.get("genome"))
        chrom = arguments.get("chrom", "")
        start = arguments.get("start")
        end = arguments.get("end")

        if not chrom or start is None or end is None:
            return {
                "status": "error",
                "error": "chrom, start, and end parameters are required",
            }

        raw = self._ucsc_get_track(genome, "encRegTfbsClustered", chrom, start, end)
        items = raw.get("encRegTfbsClustered", [])
        if not isinstance(items, list):
            items = []

        tf_clusters = []
        for item in items:
            tf_clusters.append(
                {
                    "name": item.get("name", ""),
                    "chrom": item.get("chrom", ""),
                    "chromStart": item.get("chromStart"),
                    "chromEnd": item.get("chromEnd"),
                    "score": item.get("score", 0),
                    "sourceCount": item.get("sourceCount", 0),
                    # `sourceCount: 1` said how many ENCODE experiments support
                    # the cluster and not which, nor how strongly each one
                    # scored it. UCSC answers both as comma-joined strings on
                    # the same row; a count with no sources behind it cannot be
                    # traced to a cell type or an assay.
                    "sourceIds": _ucsc_csv(item.get("sourceIds")),
                    "sourceScores": _ucsc_csv(item.get("sourceScores")),
                }
            )

        return {
            "status": "success",
            "data": {
                "genome": genome,
                "region": f"{chrom}:{start}-{end}",
                "tf_cluster_count": len(tf_clusters),
                "tf_clusters": tf_clusters,
            },
            "metadata": {
                "source": "UCSC Genome Browser / ENCODE3 (api.genome.ucsc.edu)",
                "track": "encRegTfbsClustered",
                "genome": genome,
                "description": "340 TFs across 129 cell types",
            },
        }
