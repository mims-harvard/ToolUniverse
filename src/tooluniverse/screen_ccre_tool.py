"""
ENCODE SCREEN cCRE Tool - Registry of candidate cis-Regulatory Elements

Queries the ENCODE SCREEN (Search Candidate cis-Regulatory Elements by ENCODE)
registry, which annotates the human/mouse genome with candidate regulatory
elements (cCREs) and their epigenomic signal strengths. Each cCRE carries
DNase, H3K4me3 (promoter), H3K27ac (enhancer), and CTCF z-scores plus an
element classification (PLS = promoter-like, pELS/dELS = proximal/distal
enhancer-like, CTCF-only, DNase-H3K4me3).

This is a regulatory-genomics annotation service: given a genomic region you
get the regulatory elements overlapping it, and given a cCRE accession you get
its classification and coordinates. It is the curated, experimentally grounded
counterpart to sequence-to-track deep-learning predictors (Enformer/Borzoi),
which are not available as public REST endpoints.

Region searches read the ENCODE Registry of cCREs V4 (2024, ENCODE file
record ENCSR800VNX) through the UCSC Genome Browser API, which serves it for
hg38 and mm10 without a key:
https://api.genome.ucsc.edu/getData/track?track=cCREregistry
Accession lookups still use the SCREEN GraphQL service, the only keyless way
to resolve a cCRE accession; it serves the earlier registry, which is stated
in the answer.
Reference: ENCODE Project Consortium / Weng Lab, SCREEN. Moore et al.,
Nature 2020 (the Registry of cCREs). https://screen.wenglab.org
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool


# SCREEN's own GraphQL service now needs an API key (screen.api.wenglab.org
# answers {"error": "request not allowed"} without one). This host answers
# without a key but serves the earlier registry; it is used only for accession
# lookups, which nothing else resolves keylessly, and the registry it answers
# from is named in the result.
SCREEN_GRAPHQL = "https://ga.staging.wenglab.org/graphql"

# The Registry of cCREs V4, served by the UCSC Genome Browser API without a
# key. The GraphQL host above answers region searches from the earlier
# registry -- chr1:10000-30000 came back as a success with no elements where
# V4 holds five -- and labels its signals the other way round: for
# EH38E1516908 it reports promoter_zscore 1.91 and enhancer_zscore 5.78, while
# the registry's own H3K4me3 max-Z is 5.83 and H3K27ac max-Z 1.92. A promoter
# element therefore arrived with its promoter mark reported as its enhancer
# mark. (Both measured 2026-12-28.)
UCSC_TRACK_URL = "https://api.genome.ucsc.edu/getData/track"
UCSC_CCRE_TRACK = "cCREregistry"
UCSC_GENE_TRACK = "ncbiRefSeqSelect"
_UCSC_GENOME = {
    "GRCH38": "hg38",
    "HG38": "hg38",
    "MM10": "mm10",
    "GRCM38": "mm10",
}
# The registry's V4 class names, and the short codes earlier versions (and
# this tool's callers) use for the three main ones.
_CLASS_CODE = {
    "Promoter": "PLS",
    "Proximal enhancer": "pELS",
    "Distal enhancer": "dELS",
    "CA-CTCF": "CA-CTCF",
    "CA-H3K4me3": "CA-H3K4me3",
    "CA-TF": "CA-TF",
    "CA": "CA",
    "TF": "TF",
}
# What a caller may write for each class, including the names the earlier
# registry used (CTCF-only is V4's CA-CTCF, DNase-H3K4me3 its CA-H3K4me3).
_CLASS_ALIASES = {
    "pls": "PLS",
    "promoter": "PLS",
    "pels": "pELS",
    "proximal enhancer": "pELS",
    "dels": "dELS",
    "distal enhancer": "dELS",
    "ctcf-only": "CA-CTCF",
    "ca-ctcf": "CA-CTCF",
    "dnase-h3k4me3": "CA-H3K4me3",
    "ca-h3k4me3": "CA-H3K4me3",
    "ca-tf": "CA-TF",
    "ca": "CA",
    "tf": "TF",
}
# How many base pairs one call will read. chr1:1-100,000,000 answers with
# 97,172 elements and 29 MB, which is a download rather than a locus scan.
_MAX_REGION_BP = 10_000_000
# How many genes to report for an element, matching the registry's own
# nearest-gene view.
_NEAREST_GENES = 3

# SCREEN passes a z-score rank window for each assay; -10..10 spans the full
# range so that no element is filtered out by signal strength unless the caller
# narrows it via the *_min arguments below.
_RANK_FLOOR = -10
_RANK_CEIL = 10

# SCREEN encodes proximality in the element class itself: PLS (promoter-like)
# and pELS (proximal enhancer-like) are the TSS-proximal classes, dELS is the
# distal one. The API's own `info.isproximal` comes back false for every element
# -- checked over 263 cCREs spanning three loci, including 80 pELS and 16 PLS,
# which are proximal by definition -- so forwarding it verbatim made
# `is_proximal` useless: filtering on it returned nothing anywhere, which reads
# as "this locus has no proximal elements" rather than "this field is unset".
_PROXIMAL_ELEMENT_TYPES = ("PLS", "pELS")


def _is_proximal(element_type, api_value):
    """Whether a cCRE is TSS-proximal, from its element class.

    Falls back to the class when the API leaves `isproximal` unset, and honours
    a true value from the API if one is ever returned.
    """
    if api_value:
        return True
    return str(element_type or "") in _PROXIMAL_ELEMENT_TYPES


@register_tool("ScreenCcreTool")
class ScreenCcreTool(BaseTool):
    """
    Tool for querying the ENCODE SCREEN registry of candidate cis-regulatory
    elements (cCREs).

    Supported operations (set via fields.operation):
    - search_region: list cCREs overlapping a genomic region
    - get_ccre: look up one or more cCREs by SCREEN accession
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = 30
        self.operation = tool_config.get("fields", {}).get("operation", "search_region")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        arguments = arguments or {}
        try:
            if self.operation == "search_region":
                return self._search_region(arguments)
            if self.operation == "get_ccre":
                return self._get_ccre(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": "ENCODE SCREEN API request timed out",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to ENCODE SCREEN API",
            }
        except Exception as e:  # never raise out of run()
            return {"status": "error", "error": f"ENCODE SCREEN API error: {e}"}

    # ---------------------------------------------------------------- helpers
    def _post(self, query: str, variables: Dict[str, Any]) -> Dict[str, Any]:
        resp = requests.post(
            SCREEN_GRAPHQL,
            json={"query": query, "variables": variables},
            timeout=self.timeout,
            headers={"Content-Type": "application/json"},
        )
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _norm_chrom(chrom: str) -> str:
        chrom = str(chrom).strip()
        return chrom if chrom.startswith("chr") else f"chr{chrom}"

    def _ucsc_track(self, genome: str, track: str, chrom: str, start: int, end: int):
        """One UCSC track query, as (rows, error)."""
        resp = requests.get(
            UCSC_TRACK_URL,
            params={
                "track": track,
                "genome": genome,
                "chrom": chrom,
                "start": start,
                "end": end,
            },
            timeout=self.timeout,
            headers={"Accept": "application/json"},
        )
        if not (200 <= resp.status_code < 300):
            # UCSC says why in its own body -- an unknown chromosome is a 400
            # naming it -- and that is more use than the status alone.
            detail = (resp.text or "")[:200].strip()
            return None, (
                f"UCSC Genome Browser API returned HTTP {resp.status_code}"
                + (f": {detail}" if detail else "")
            )
        try:
            payload = resp.json()
        except ValueError:
            return None, (
                "UCSC Genome Browser API returned a non-JSON page instead of "
                "registry data"
            )
        if isinstance(payload, dict) and payload.get("error"):
            return None, f"UCSC Genome Browser API: {payload['error']}"
        rows = payload.get(track) if isinstance(payload, dict) else None
        if rows is None:
            return None, (
                f"UCSC Genome Browser API answered without the '{track}' track; "
                "the answer cannot be read as registry data"
            )
        return (rows if isinstance(rows, list) else []), None

    @staticmethod
    def _nearest_genes(elements, genes) -> None:
        """Fill each element's nearby_genes from the RefSeq genes around it.

        The registry's own view of this is the nearest genes by distance, so
        that is what is reported: a cCRE's gene link is the question a
        regulatory element is looked up for, and coordinates alone do not
        answer it.
        """
        spans = []
        for g in genes:
            name = g.get("name2") or g.get("name")
            start, end = g.get("txStart"), g.get("txEnd")
            if name and start is not None and end is not None:
                spans.append((name, int(start), int(end)))
        for el in elements:
            start, end = el.get("start"), el.get("end")
            if start is None or end is None:
                el["nearby_genes"] = []
                continue
            ranked = sorted(
                spans,
                key=lambda s: 0 if s[1] <= end and s[2] >= start else min(
                    abs(s[1] - end), abs(start - s[2])
                ),
            )
            seen, names = set(), []
            for name, _s, _e in ranked:
                if name not in seen:
                    seen.add(name)
                    names.append(name)
                if len(names) == _NEAREST_GENES:
                    break
            el["nearby_genes"] = names

    @staticmethod
    def _nearby_genes(genesallpc) -> list:
        """Protein-coding gene symbols SCREEN associates with a cCRE.

        Reads genesallpc.pc.intersecting_genes[].name. Returns [] when SCREEN
        reports none, so the key is always present rather than sometimes
        missing. Order is as SCREEN returns it.
        """
        if not isinstance(genesallpc, dict):
            return []
        pc = genesallpc.get("pc") or {}
        genes = pc.get("intersecting_genes") or []
        names = []
        for g in genes:
            if isinstance(g, dict) and g.get("name"):
                names.append(g["name"])
        return names

    @staticmethod
    def _graphql_error(payload: Dict[str, Any]) -> str:
        """Join GraphQL error messages into one string for the error envelope."""
        return "SCREEN query error: " + "; ".join(
            err.get("message", "") for err in payload["errors"]
        )

    # ------------------------------------------------------------- operations
    def _search_region(self, args: Dict[str, Any]) -> Dict[str, Any]:
        chrom = args.get("chrom")
        start = args.get("start")
        end = args.get("end")
        if chrom is None or start is None or end is None:
            return {
                "status": "error",
                "error": "Missing required parameters: chrom, start, end",
            }
        try:
            start = int(start)
            end = int(end)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "start and end must be integers (1-based genomic coordinates)",
            }
        if end <= start:
            return {"status": "error", "error": "end must be greater than start"}
        if end - start > _MAX_REGION_BP:
            return {
                "status": "error",
                "error": (
                    f"Region spans {end - start:,} bp; this reads the registry "
                    f"directly, so ask for at most {_MAX_REGION_BP:,} bp at a "
                    "time (chr1:1-100,000,000 alone holds 97,172 elements)."
                ),
            }

        assembly = args.get("assembly", "GRCh38")
        genome = _UCSC_GENOME.get(str(assembly).upper())
        if genome is None:
            return {
                "status": "error",
                "error": (
                    f"Unsupported assembly '{assembly}'. The Registry of cCREs "
                    "covers human (GRCh38) and mouse (mm10)."
                ),
            }

        element_type = args.get("element_type")  # optional class filter
        wanted = None
        if element_type is not None:
            wanted = _CLASS_ALIASES.get(str(element_type).strip().lower())
            if wanted is None:
                return {
                    "status": "error",
                    "error": (
                        f"Unknown element_type '{element_type}'. Use one of "
                        "PLS (Promoter), pELS (Proximal enhancer), dELS "
                        "(Distal enhancer), CA-CTCF (CTCF-only), CA-H3K4me3 "
                        "(DNase-H3K4me3), CA-TF, CA or TF."
                    ),
                }

        chrom = self._norm_chrom(chrom)
        rows, error = self._ucsc_track(genome, UCSC_CCRE_TRACK, chrom, start, end)
        if error:
            return {"status": "error", "error": error}

        results = []
        for r in rows:
            element_class = r.get("cCRE_class")
            code = _CLASS_CODE.get(element_class, element_class)
            if wanted is not None and code != wanted:
                continue
            element_start = r.get("chromStart")
            element_end = r.get("chromEnd")
            # The element's own width, one of its reported properties rather
            # than a derived convenience.
            length = (
                element_end - element_start
                if element_start is not None and element_end is not None
                else None
            )
            # V4 publishes one maximum z-score per assay, so the element's
            # promoter/enhancer/CTCF signal and its *_max are the same number;
            # both keys are kept because callers read both.
            k4me3 = r.get("H3K4me3_maxZ")
            k27ac = r.get("H3K27ac_maxZ")
            ctcf = r.get("CTCF_maxZ")
            results.append(
                {
                    "accession": r.get("name"),
                    "chrom": r.get("chrom"),
                    "start": element_start,
                    "end": element_end,
                    "length": length,
                    "element_type": code,
                    "element_class": element_class,
                    "is_proximal": code in _PROXIMAL_ELEMENT_TYPES,
                    "dnase_zscore": r.get("DNase_maxZ"),
                    "promoter_zscore": k4me3,
                    "enhancer_zscore": k27ac,
                    "ctcf_zscore": ctcf,
                    "k4me3_max": k4me3,
                    "k27ac_max": k27ac,
                    "ctcf_max": ctcf,
                }
            )

        genes, gene_error = self._ucsc_track(
            genome,
            UCSC_GENE_TRACK,
            chrom,
            max(0, start - 100_000),
            end + 100_000,
        )
        if gene_error:
            # The elements are real; only their gene links are missing, and a
            # null says that rather than an empty list claiming no gene.
            for el in results:
                el["nearby_genes"] = None
        else:
            self._nearest_genes(results, genes)

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "assembly": assembly,
                "region": f"{chrom}:{start}-{end}",
                "count": len(results),
                "element_type_filter": element_type,
                "element_class_matched": wanted,
                "registry_version": "ENCODE Registry of cCREs V4 (2024)",
                "source": (
                    "ENCODE Registry of cCREs V4, served by the UCSC Genome "
                    "Browser API (track cCREregistry)"
                ),
                "nearby_genes_source": (
                    f"nearest {_NEAREST_GENES} RefSeq genes by distance "
                    f"(UCSC {UCSC_GENE_TRACK})"
                ),
                **({"nearby_genes_error": gene_error} if gene_error else {}),
            },
        }

    def _get_ccre(self, args: Dict[str, Any]) -> Dict[str, Any]:
        accession = args.get("accession")
        if not accession:
            return {
                "status": "error",
                "error": "Missing required parameter: accession (e.g. 'EH38E2666166')",
            }
        accessions = accession if isinstance(accession, list) else [str(accession)]
        assembly = args.get("assembly", "GRCh38")

        query = """
        query A($a:String!,$acc:[String!]){
          cCREQuery(assembly:$a, accession:$acc){
            accession group rDHS ctcf_bound
            coordinates{ chromosome start end }
          }
        }
        """
        payload = self._post(query, {"a": assembly, "acc": accessions})
        if payload.get("errors"):
            return {"status": "error", "error": self._graphql_error(payload)}

        rows = (payload.get("data") or {}).get("cCREQuery") or []
        results = []
        for r in rows:
            coords = r.get("coordinates") or {}
            results.append(
                {
                    "accession": r.get("accession"),
                    "element_type": r.get("group"),
                    "rdhs": r.get("rDHS"),
                    "ctcf_bound": r.get("ctcf_bound"),
                    "chrom": coords.get("chromosome"),
                    "start": coords.get("start"),
                    "end": coords.get("end"),
                }
            )
        if not results:
            return {
                "status": "error",
                "error": (
                    f"No cCRE found for accession(s) {accessions} in assembly "
                    f"{assembly}. This lookup is answered by the SCREEN "
                    "GraphQL service, which serves the registry before V4, so "
                    "an accession introduced in V4 is not resolved here; its "
                    "coordinates and class come from "
                    "SCREEN_search_cCREs_by_region."
                ),
            }
        found = {r.get("accession") for r in results}
        missing = [a for a in accessions if a not in found]
        return {
            "status": "success",
            "data": results,
            "metadata": {
                "assembly": assembly,
                "requested": accessions,
                "count": len(results),
                # Asking for three accessions and getting two back read as
                # though one of them held nothing.
                "not_found": missing,
                "registry_version": (
                    "ENCODE Registry of cCREs before V4 (SCREEN GraphQL); "
                    "SCREEN_search_cCREs_by_region answers from V4"
                ),
                "source": "ENCODE SCREEN Registry of cCREs",
            },
        }
