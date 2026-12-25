"""
FinnGen REST API tool for ToolUniverse.

FinnGen is a large-scale Finnish genomics initiative combining genome
data from Finnish biobanks with health registry data. It provides GWAS
summary statistics for >2,400 disease endpoints across ~500,000 Finns.

API: https://r12.finngen.fi/api/
No authentication required. Free for all use.
Release 12 (current): 486,367 participants.
"""

import json
import re
import requests
from typing import Dict, Any, List, Optional, Tuple
from .base_tool import BaseTool
from .response_cache import cached_text
from .tool_registry import register_tool

FINNGEN_BASE_URL = "https://r12.finngen.fi/api"
# FinnGen is GRCh38; resolve rsIDs against the GRCh38 Ensembl REST server.
FINNGEN_ENSEMBL_SERVER = "https://rest.ensembl.org"
FINNGEN_UA = "Mozilla/5.0 (compatible; ToolUniverse/1.0; +https://aiscientist.tools)"
FINNGEN_HEADERS = {"Accept": "application/json", "User-Agent": FINNGEN_UA}
_FG_RSID_RE = re.compile(r"^rs\d+$", re.IGNORECASE)
_FG_VARIANT_RE = re.compile(
    r"^(?:chr)?(\w+)[:\-](\d+)[:\-]([ACGTN]+)[:\-]([ACGTN]+)$", re.IGNORECASE
)


def _fg_canon_variant(variant: str) -> Optional[str]:
    """Normalize chr:pos:ref:alt / chr-pos-ref-alt to FinnGen's colon form 'chr:pos:ref:alt'."""
    m = _FG_VARIANT_RE.match((variant or "").strip())
    if not m:
        return None
    chrom, pos, ref, alt = m.groups()
    return f"{chrom}:{pos}:{ref.upper()}:{alt.upper()}"


def _fg_resolve_rsid(
    rsid: str, timeout: int
) -> Tuple[List[str], Optional[str], Dict[str, Any]]:
    """Resolve an rsID to candidate FinnGen 'chr:pos:ref:alt' variants on GRCh38.

    Multi-allelic SNPs (allele_string like 'C/G/T') yield one candidate per
    alternate allele; the caller tries each against FinnGen in turn. Returns
    (candidates, error_message, ensembl_record).
    """
    url = f"{FINNGEN_ENSEMBL_SERVER}/variation/human/{rsid}"
    resp = requests.get(
        url, headers={"Content-Type": "application/json"}, timeout=timeout
    )
    if resp.status_code == 404:
        return [], f"rsID '{rsid}' not found in Ensembl (GRCh38)", {}
    resp.raise_for_status()
    payload = resp.json()
    record = {
        "rsid": payload.get("name") or rsid,
        "synonyms": payload.get("synonyms") or [],
        "most_severe_consequence": payload.get("most_severe_consequence"),
        "minor_allele": payload.get("minor_allele"),
        "minor_allele_frequency": payload.get("MAF"),
        "var_class": payload.get("var_class"),
    }
    candidates: List[str] = []
    for m in payload.get("mappings", []):
        if m.get("assembly_name") != "GRCh38":
            continue
        alleles = (m.get("allele_string") or "").split("/")
        chrom = m.get("seq_region_name")
        pos = m.get("start")
        if len(alleles) < 2 or not chrom or not pos:
            continue
        ref = alleles[0]
        for alt in alleles[1:]:
            cand = f"{chrom}:{pos}:{ref}:{alt}"
            if cand not in candidates:
                candidates.append(cand)
    if not candidates:
        return (
            [],
            f"rsID '{rsid}' has no GRCh38 mapping with a clear ref/alt allele",
            record,
        )
    return candidates, None, record


def _phenotype_row(record: dict) -> dict:
    """One FinnGen phenotype, as both the list and the lookup should report it.

    `gc_lambda` is the genomic-control inflation factor at four quantiles,
    and it is on all 2,470 phenotypes of the /phenos list. It is how a caller
    tells a usable GWAS from one whose statistics are inflated or, for a rare
    phenotype, deflated -- AB1_TUBERCULOSIS_MILIARY reads 0.38 at the 0.5
    quantile. `assoc_files` is the summary-statistics file behind the
    phenotype.

    The single-phenotype lookup already returned gc_lambda and the list did
    not, from the same upstream record shape, so both now build this row and
    the fields present decide what it carries.
    """
    row = {
        "phenocode": record.get("phenocode"),
        "phenostring": record.get("phenostring"),
        "category": record.get("category"),
        "category_index": record.get("category_index"),
        "num_cases": record.get("num_cases"),
        "num_controls": record.get("num_controls"),
        "num_gw_significant": record.get("num_gw_significant"),
        # Keyed by quantile: {"0.001": .., "0.01": .., "0.1": .., "0.5": ..}
        "gc_lambda": record.get("gc_lambda"),
        "assoc_files": [f for f in (record.get("assoc_files") or []) if f],
    }
    # Only the per-phenotype endpoint carries the previous release's counts,
    # including the previous number of genome-wide significant hits -- the
    # sibling of num_gw_significant, which the list already carries.
    for key in ("num_cases_prev", "num_controls_prev", "num_gw_significant_prev"):
        if key in record:
            row[key] = record.get(key)
    return row


@register_tool("FinnGenTool")
class FinnGenTool(BaseTool):
    """
    Tool for querying FinnGen, the Finnish population genomics study.

    Provides access to phenotype metadata, variant fine-mapping regions,
    and regional GWAS associations for 2,470 disease endpoints from
    the Finnish biobank.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "list_phenotypes"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the FinnGen API call."""
        try:
            return self._dispatch(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"FinnGen API request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to FinnGen API",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"FinnGen API error: {str(e)}",
            }

    def _dispatch(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint."""
        dispatch_map = {
            "list_phenotypes": self._list_phenotypes,
            "get_phenotype": self._get_phenotype,
            "get_variant_finemapping": self._get_variant_finemapping,
            "get_region_associations": self._get_region_associations,
            "phewas_by_variant": self._phewas_by_variant,
        }
        handler = dispatch_map.get(self.endpoint_type)
        if not handler:
            return {
                "status": "error",
                "error": f"Unknown endpoint_type: {self.endpoint_type}",
            }
        return handler(arguments)

    def _list_phenotypes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List/search FinnGen phenotypes."""
        query = (arguments.get("query") or "").lower()
        category = (arguments.get("category") or "").lower()
        min_cases = arguments.get("min_cases")
        try:
            limit = max(1, int(arguments.get("limit") or 50))
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "Parameters 'limit' and 'offset' must be integers.",
            }

        url = f"{FINNGEN_BASE_URL}/phenos"

        def fetch() -> str:
            resp = requests.get(url, timeout=self.timeout)
            resp.raise_for_status()
            return json.dumps(resp.json())

        all_phenos = json.loads(cached_text(url, None, fetch))

        results = []
        for p in all_phenos:
            if query:
                searchable = f"{p.get('phenocode', '')} {p.get('phenostring', '')} {p.get('category', '')}".lower()
                if query not in searchable:
                    continue
            if category:
                # Match against human-readable category name OR phenocode prefix
                # e.g. "C3_" matches phenocodes starting with "C3_"; "Neoplasms" matches category name
                phenocode = p.get("phenocode", "").lower()
                cat_name = p.get("category", "").lower()
                if category not in cat_name and not phenocode.startswith(category):
                    continue
            if min_cases and p.get("num_cases", 0) < min_cases:
                continue
            results.append(_phenotype_row(p))

        results.sort(key=lambda x: x.get("num_cases", 0), reverse=True)
        total = len(results)
        results = results[offset : offset + limit]
        has_more = offset + len(results) < total

        return {
            "status": "success",
            "data": results,
            "metadata": {
                "source": "FinnGen r12",
                "total_matching": total,
                "returned": len(results),
                "total_phenotypes": len(all_phenos),
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "truncated": has_more,
                "next_offset": offset + len(results) if has_more else None,
            },
        }

    def _get_phenotype(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get details for a specific FinnGen phenotype."""
        phenocode = arguments.get("phenocode", "")
        if not phenocode:
            return {"status": "error", "error": "phenocode is required"}

        url = f"{FINNGEN_BASE_URL}/pheno/{phenocode}"
        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"Phenotype '{phenocode}' not found in FinnGen",
            }
        resp.raise_for_status()
        data = resp.json()

        result = _phenotype_row(data)

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "FinnGen r12",
                "release": "R12 (486,367 participants)",
            },
        }

    def _get_variant_finemapping(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get fine-mapping regions associated with a genomic variant."""
        variant = arguments.get("variant", "")
        if not variant:
            return {
                "status": "error",
                "error": "variant is required (format: chr:pos:ref:alt, e.g. 19:44908684:T:C)",
            }

        # Normalize separators: accept chr-pos-ref-alt or chr:pos:ref:alt
        variant = variant.replace("-", ":")

        url = f"{FINNGEN_BASE_URL}/variant/{variant}"
        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"Variant '{variant}' not found in FinnGen",
            }
        resp.raise_for_status()
        data = resp.json()

        # FinnGen answers with THREE top-level keys and this returned one of
        # them. `regions` is 455 fine-mapping region definitions -- a
        # phenocode and an interval, and no statistic. `results` is 2470
        # association rows carrying beta, mlogp, maf, n_case, n_control and
        # `phenostring`, the readable phenotype name. The tool's description
        # promises "which disease associations a variant contributes to" and
        # it returned `M13_ARTHROPATHIES` with no effect size, no p-value and
        # no phenotype name, while all of it sat in the same response.
        by_pheno: Dict[str, Dict[str, Any]] = {}
        for row in data.get("results") or []:
            if isinstance(row, dict) and row.get("phenocode"):
                by_pheno.setdefault(str(row["phenocode"]), row)

        def association_of(phenocode):
            row = by_pheno.get(str(phenocode))
            if not row:
                return None
            return {
                "phenostring": row.get("phenostring"),
                "category": row.get("category"),
                "beta": row.get("beta"),
                # The same association rows the phewas handler reads carry the
                # standard error of beta and the association p-value. beta and
                # mlogp were surfaced and these two were not, so a confidence
                # interval could not be formed (sebeta) and a p that underflowed
                # mlogp to its floor could not be distinguished (pval).
                "sebeta": row.get("sebeta"),
                "mlogp": row.get("mlogp"),
                "pval": row.get("pval"),
                "maf": row.get("maf"),
                "maf_case": row.get("maf_case"),
                "maf_control": row.get("maf_control"),
                "n_case": row.get("n_case"),
                "n_control": row.get("n_control"),
                "n_sample": row.get("n_sample"),
            }

        parsed_regions: List[Dict[str, Any]] = [
            {
                "phenocode": r.get("phenocode"),
                "chromosome": r.get("chr"),
                "start": r.get("start"),
                "end": r.get("end"),
                "type": r.get("type"),
                # The region's own results file, so the credible set behind
                # the interval can be fetched.
                "path": r.get("path"),
                # The association this region's phenotype actually shows for
                # the variant, joined on phenocode.
                "association": association_of(r.get("phenocode")),
            }
            for r in data.get("regions", [])
        ]
        matched = sum(1 for r in parsed_regions if r.get("association"))

        return {
            "status": "success",
            "data": parsed_regions,
            "metadata": {
                "source": "FinnGen r12",
                "variant": variant,
                "total_regions": len(parsed_regions),
                # The response's association rows, and how many regions one
                # could be joined to. A region with association null is one
                # FinnGen fine-mapped but did not report a phenome-wide row
                # for; saying so is the difference between "no association"
                # and "not looked up".
                "total_association_rows": len(data.get("results") or []),
                "regions_with_association": matched,
                "regions_without_association": len(parsed_regions) - matched,
            },
        }

    def _phewas_by_variant(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Phenome-wide scan: every FinnGen phenotype associated with a variant.

        The inverse of a GWAS -- fix a variant, scan all 2,470 FinnGen disease
        endpoints -- for Finnish-ancestry replication and pleiotropy. FinnGen's
        /api/variant/<v> answers one `results` row per phenotype in the same
        response the fine-mapping tool reads `regions` from; this surfaces those
        rows sorted by significance.
        """
        warnings: List[str] = []
        resolved_variant: Dict[str, Any] = {}
        variant = (arguments.get("variant") or "").strip()
        rsid = (arguments.get("rsid") or "").strip()

        # A bare rsID passed in the variant slot is still an rsID.
        if not rsid and _FG_RSID_RE.match(variant):
            rsid, variant = variant, ""

        candidates: List[str] = []
        if rsid:
            if not _FG_RSID_RE.match(rsid):
                return {
                    "status": "error",
                    "error": f"Invalid rsID '{rsid}' (expected e.g. rs7903146)",
                }
            candidates, err, record = _fg_resolve_rsid(rsid, self.timeout)
            if record:
                resolved_variant = record
            if err:
                return {"status": "error", "error": err}
            warnings.append(
                f"Resolved {rsid} to {len(candidates)} candidate variant(s) on "
                f"GRCh38 via Ensembl: {', '.join(candidates)}"
            )
        elif variant:
            canonical = _fg_canon_variant(variant)
            if not canonical:
                return {
                    "status": "error",
                    "error": (
                        f"Invalid variant '{variant}'. Expected chr:pos:ref:alt "
                        "(e.g. 10:112998590:C:T) in GRCh38, or an rsID."
                    ),
                }
            candidates = [canonical]
        else:
            return {
                "status": "error",
                "error": "Provide either 'rsid' (e.g. rs7903146) or 'variant' (chr:pos:ref:alt, GRCh38)",
            }

        try:
            limit = min(max(int(arguments.get("limit", 20)), 1), 1000)
            offset = max(int(arguments.get("offset", 0)), 0)
        except (TypeError, ValueError):
            return {
                "status": "error",
                "error": "Parameters 'limit' and 'offset' must be integers.",
            }
        max_pval = arguments.get("max_pval")

        # Try each candidate (multi-allelic rsIDs yield several); use the one
        # present in FinnGen. Absent variants answer 404.
        data = None
        chosen = candidates[0]
        for cand in candidates:
            resp = requests.get(
                f"{FINNGEN_BASE_URL}/variant/{cand}",
                headers=FINNGEN_HEADERS,
                timeout=self.timeout,
            )
            if resp.status_code == 404:
                continue
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, dict) and payload.get("results"):
                data = payload
                chosen = cand
                break

        if data is None:
            tried = ", ".join(candidates)
            return {
                "status": "success",
                "data": {"variant": candidates[0], "associations": []},
                "metadata": {
                    "source": "FinnGen r12",
                    "build": "GRCh38",
                    "total_associations": 0,
                    "note": f"Variant not present in FinnGen (GRCh38); tried {tried}",
                    "resolved_variant": resolved_variant or None,
                    "warnings": warnings,
                },
            }

        associations = [
            {
                "phenocode": r.get("phenocode"),
                "phenostring": r.get("phenostring"),
                "category": r.get("category"),
                "pval": r.get("pval"),
                "mlogp": r.get("mlogp"),
                "beta": r.get("beta"),
                "sebeta": r.get("sebeta"),
                "maf": r.get("maf"),
                "maf_case": r.get("maf_case"),
                "maf_control": r.get("maf_control"),
                "n_case": r.get("n_case"),
                "n_control": r.get("n_control"),
                "n_sample": r.get("n_sample"),
            }
            for r in data.get("results", [])
            if isinstance(r, dict) and r.get("phenocode")
        ]
        if max_pval is not None:
            associations = [
                a
                for a in associations
                if isinstance(a["pval"], (int, float)) and a["pval"] <= max_pval
            ]
        associations.sort(
            key=lambda a: a["pval"] if isinstance(a["pval"], (int, float)) else 1.0
        )
        total = len(associations)
        page = associations[offset : offset + limit]
        has_more = offset + len(page) < total

        vmeta = data.get("variant", {}) if isinstance(data, dict) else {}
        annotation = vmeta.get("annotation") if isinstance(vmeta, dict) else None
        rsids = annotation.get("rsids") if isinstance(annotation, dict) else None
        dash = chosen.replace(":", "-")

        return {
            "status": "success",
            "data": {
                "variant": vmeta.get("varid") or chosen,
                "rsids": rsids,
                "associations": page,
            },
            "metadata": {
                "source": "FinnGen r12 (486,367 Finns, 2,470 endpoints)",
                "ancestry": "Finnish",
                "build": "GRCh38",
                "total_associations": total,
                "returned": len(page),
                "limit": limit,
                "offset": offset,
                "has_more": has_more,
                "truncated": len(page) < total,
                "next_offset": offset + len(page) if has_more else None,
                "variant_url": f"https://r12.finngen.fi/variant/{dash}",
                "resolved_variant": resolved_variant or None,
                "warnings": warnings,
            },
        }

    def _get_region_associations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get regional association data for a phenotype in a genomic region."""
        phenocode = arguments.get("phenocode", "")
        region = arguments.get("region", "")
        if not phenocode or not region:
            return {
                "status": "error",
                "error": "Both phenocode and region are required. region format: chr:start-end (e.g. 9:22000000-22200000)",
            }

        url = f"{FINNGEN_BASE_URL}/region/{phenocode}/{region}"
        resp = requests.get(url, timeout=self.timeout)
        if resp.status_code == 404:
            return {
                "status": "error",
                "error": f"No data for phenotype '{phenocode}' in region '{region}'",
            }
        resp.raise_for_status()
        data = resp.json()

        pheno_info = data.get("phenotype", {})
        region_info = data.get("region", {})
        summaries = data.get("region_summary", [])

        # Parse credible sets from the summaries
        credible_sets: List[Dict[str, Any]] = []
        for summary in summaries:
            region_id = summary.get("region_id")
            for cs in summary.get("credible_sets", []):
                lead_variants = cs.get("lead_variants", [])
                parsed_leads = []
                for lv in lead_variants:
                    parsed_leads.append(
                        {
                            "variant_id": lv.get("id"),
                            "rsid": lv.get("rsid"),
                            "chromosome": lv.get("chr"),
                            "position": lv.get("position"),
                            "ref": lv.get("ref"),
                            "alt": lv.get("alt"),
                            "maf": lv.get("maf"),
                            "posterior_probability": lv.get("prob"),
                            "credible_set": lv.get("cs"),
                            # 1 when the credible set is low-purity: its variants
                            # are in weak LD and the fine-mapped signal is not
                            # well resolved, so the lead should be read with that
                            # caveat rather than as a confident causal variant.
                            "low_purity": lv.get("low_purity"),
                        }
                    )
                credible_sets.append(
                    {
                        "region_id": region_id,
                        "chromosome": cs.get("chr"),
                        "start": cs.get("start"),
                        "end": cs.get("end"),
                        # Which fine-mapping produced the credible set --
                        # 'susie', 'finemap' or 'conditional'. A SuSiE set and a
                        # conditional-analysis set are different objects, and the
                        # caller could not tell them apart. n_signals is how many
                        # independent signals the region holds and n_signals_prob
                        # the probability FinnGen assigns that count; `variants`
                        # is the full credible-set membership, not just the lead.
                        "method": cs.get("type"),
                        "n_signals": cs.get("n_signals"),
                        "n_signals_prob": cs.get("n_signals_prob"),
                        "variants": cs.get("variants"),
                        "lead_variants": parsed_leads,
                    }
                )

        result = {
            "phenotype": {
                "phenocode": pheno_info.get("phenocode"),
                "phenostring": pheno_info.get("phenostring"),
                "num_cases": pheno_info.get("num_cases"),
                "num_controls": pheno_info.get("num_controls"),
            },
            "region": {
                "chromosome": region_info.get("chromosome"),
                "start": region_info.get("start"),
                "end": region_info.get("stop"),
            },
            "credible_sets": credible_sets,
        }

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "FinnGen r12",
                "num_credible_sets": len(credible_sets),
            },
        }
