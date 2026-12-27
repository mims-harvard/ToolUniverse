"""
EpiGraphDB API tool for ToolUniverse.

EpiGraphDB is a database and analysis platform integrating epidemiological data
with knowledge graph approaches. It provides Mendelian Randomization analysis,
genetic correlations, drug repurposing insights, and GWAS-to-disease ontology mappings.

API: https://api.epigraphdb.org
No authentication required. Public access.

Documentation: https://epigraphdb.org
"""

import requests
from typing import Any

from .base_rest_tool import BaseRESTTool
from .tool_registry import register_tool
from .http_utils import upstream_reason_suffix

EPIGRAPHDB_BASE = "https://api.epigraphdb.org"

# A BMI query answers 43,410 risk-factor rows across a few hundred drugs, so
# each drug reports its most significant evidence rows and says how many it
# has. The caps are disclosed per drug (`evidence_truncated`, `gene_count`,
# `outcome_trait_count`) rather than left for the caller to infer.
EVIDENCE_ROWS_PER_DRUG = 5
GENES_PER_DRUG = 10


@register_tool("EpiGraphDBTool")
class EpiGraphDBTool(BaseRESTTool):
    """
    Tool for querying the EpiGraphDB API.

    Provides access to:
    - Mendelian Randomization (MR) results between GWAS traits
    - Genetic correlations between traits
    - Drug repurposing via genetic evidence (drugs targeting risk factor genes)
    - GWAS trait to EFO/disease ontology mapping
    - Gene druggability information via PPI network
    - Gene-drug associations from pharmacogenomics databases
    - OpenGWAS GWAS study search

    Uses IEU OpenGWAS trait IDs (e.g., 'ieu-a-2' for BMI, 'ieu-a-7' for CHD).
    No authentication required.
    """

    def __init__(self, tool_config: dict):
        super().__init__(tool_config)
        self.timeout = 45  # MR queries can be slow
        self.operation = tool_config.get("fields", {}).get("operation", "mr")

    def run(self, arguments: dict) -> dict:
        """Execute the EpiGraphDB API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"EpiGraphDB request timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to EpiGraphDB. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"EpiGraphDB HTTP error: {e.response.status_code}{upstream_reason_suffix(e.response)}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying EpiGraphDB: {str(e)}",
            }

    def _query(self, arguments: dict) -> dict:
        """Route to the appropriate endpoint."""
        op = self.operation
        if op == "mr":
            return self._get_mr(arguments)
        elif op == "genetic_cor":
            return self._get_genetic_cor(arguments)
        elif op == "drugs_risk_factors":
            return self._get_drugs_risk_factors(arguments)
        elif op == "gwas_efo":
            return self._get_gwas_efo(arguments)
        elif op == "gene_search":
            return self._search_gene(arguments)
        elif op == "gene_drugs":
            return self._get_gene_drugs(arguments)
        elif op == "opengwas_search":
            return self._search_opengwas(arguments)
        elif op == "literature_evidence":
            return self._get_literature_evidence(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {op}"}

    @staticmethod
    def _split_triple(name: str, predicate: str) -> tuple:
        """Split a SemMedDB triple 'name' into (subject, object).

        EpiGraphDB returns the triple as a single string like
        'troglitazone INHIBITS Leptin|LEP' plus a separate 'predicate' field.
        Split on the predicate token (surrounded by spaces) to recover the
        subject and object. Fall back to (name, None) when the split fails.
        """
        if predicate and name:
            sep = f" {predicate} "
            if sep in name:
                subject, _, obj = name.partition(sep)
                return subject.strip(), obj.strip()
        return name, None

    def _get_literature_evidence(self, arguments: dict) -> dict:
        """Get SemMedDB literature triple evidence supporting a GWAS trait.

        Surfaces the literature/support-path evidence (SemMedDB
        subject-predicate-object triples linked to a GWAS trait via mined
        PubMed articles), complementing the MR/gene-drug evidence paths.
        """
        trait = arguments.get("trait", "").strip()
        if not trait:
            return {
                "status": "error",
                "error": "trait parameter is required (e.g., 'body mass index')",
            }

        pval_threshold = float(arguments.get("pval_threshold", 1e-8))
        limit = max(1, min(int(arguments.get("limit", 100)), 1000))
        offset = max(0, int(arguments.get("offset", 0)))
        params = {
            "trait": trait,
            "pval_threshold": pval_threshold,
            "limit": limit,
            # The upstream API calls its zero-based offset parameter ``skip``.
            "skip": offset,
        }
        resp = requests.get(
            f"{EPIGRAPHDB_BASE}/literature/gwas",
            params=params,
            headers={"Accept": "application/json"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        results = resp.json().get("results", [])

        rows = []
        for r in results:
            triple = r.get("triple", {})
            gwas = r.get("gwas", {})
            lit = r.get("lit", {})
            predicate = triple.get("predicate")
            subject, obj = self._split_triple(triple.get("name", ""), predicate)
            gs = r.get("gs", {})
            rows.append(
                {
                    "triple_subject": subject,
                    "triple_predicate": predicate,
                    "triple_object": obj,
                    "pubmed_id": lit.get("id"),
                    "gwas_trait": gwas.get("trait"),
                    # The study the triple was linked through, and the
                    # association p-value -- which this tool takes
                    # `pval_threshold` to filter on and then did not report,
                    # so every row looked equally significant up to the cut.
                    "gwas_id": gwas.get("id"),
                    "pval": gs.get("pval"),
                    "local_count": gs.get("localCount"),
                    # SemMedDB's own id for the triple, which is how the same
                    # assertion is recognised across traits.
                    "triple_id": (r.get("triple") or {}).get("id"),
                }
            )

        metadata = {
            "trait": trait,
            "pval_threshold": pval_threshold,
            "source": "EpiGraphDB / SemMedDB",
            "description": (
                "SemMedDB literature triples (subject-predicate-object) mined "
                "from PubMed and linked to GWAS hits for the trait. Each row "
                "cites a supporting article (pubmed_id). This is the "
                "literature/support-path evidence, complementing MR and "
                "gene-drug evidence."
            ),
        }
        if not results:
            metadata["note"] = (
                f"No SemMedDB literature triples for '{trait}' at "
                f"pval_threshold={pval_threshold}. The trait is matched "
                "case-insensitively as a substring of GWAS labels; try a "
                "broader trait name or a less stringent pval_threshold."
            )

        # This endpoint does not return an exact match count.  A full page may
        # have a following page (including an empty sentinel page when the
        # total is an exact multiple of the limit), so preserve that
        # uncertainty instead of presenting the page length as a total.
        has_more = len(results) == limit
        total_count = None if has_more else offset + len(results)

        return {
            "status": "success",
            "data": {
                "literature_triples": rows,
                "returned_count": len(rows),
                "total_count": total_count,
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + len(results) if has_more else None,
                "result_set_complete": offset == 0 and not has_more,
            },
            "metadata": metadata,
        }

    @staticmethod
    def _casing_variants(trait: str) -> list:
        """Return trait label casing variants to try, original first.

        EpiGraphDB's /mr endpoint matches GWAS trait labels exactly and
        case-sensitively (e.g. 'coronary heart disease' returns nothing but
        'Coronary heart disease' returns results). Try the sentence-case form
        as a fallback so a lowercase input does not silently miss.
        """
        variants = [trait]
        for variant in (trait.capitalize(), trait.title()):
            if variant not in variants:
                variants.append(variant)
        return variants

    def _query_mr(self, exposure: str, outcome: str, pval_threshold: float) -> list:
        """Call the EpiGraphDB /mr endpoint for one exposure/outcome label pair."""
        params = {"pval_threshold": pval_threshold}
        if exposure:
            params["exposure_trait"] = exposure
        if outcome:
            params["outcome_trait"] = outcome
        resp = requests.get(
            f"{EPIGRAPHDB_BASE}/mr", params=params, timeout=self.timeout
        )
        resp.raise_for_status()
        return resp.json().get("results", [])

    def _get_mr(self, arguments: dict) -> dict:
        """Get Mendelian Randomization results between exposure and outcome traits."""
        exposure_trait = (arguments.get("exposure_trait") or "").strip()
        outcome_trait = (arguments.get("outcome_trait") or "").strip()
        if not exposure_trait and not outcome_trait:
            return {
                "status": "error",
                "error": "At least one of exposure_trait or outcome_trait is required",
            }

        pval_threshold = float(arguments.get("pval_threshold", 1e-5))

        results = self._query_mr(exposure_trait, outcome_trait, pval_threshold)
        used_exposure, used_outcome = exposure_trait, outcome_trait

        # Fallback: EpiGraphDB trait labels are case-sensitive, so retry with
        # sentence-case variants when the exact labels return nothing.
        if not results:
            exposure_variants = (
                self._casing_variants(exposure_trait) if exposure_trait else [""]
            )
            outcome_variants = (
                self._casing_variants(outcome_trait) if outcome_trait else [""]
            )
            for ex in exposure_variants:
                for out in outcome_variants:
                    if (ex, out) == (exposure_trait, outcome_trait):
                        continue  # already tried the exact labels above
                    retry = self._query_mr(ex, out, pval_threshold)
                    if retry:
                        results, used_exposure, used_outcome = retry, ex, out
                        break
                if results:
                    break

        limit = max(1, min(int(arguments.get("limit", 50)), 1000))
        offset = max(0, int(arguments.get("offset", 0)))
        page_results = results[offset : offset + limit]
        mr_results = []
        for r in page_results:
            exposure = r.get("exposure", {})
            outcome = r.get("outcome", {})
            mr = r.get("mr", {})
            mr_results.append(
                {
                    "exposure_id": exposure.get("id"),
                    "exposure_trait": exposure.get("trait"),
                    "outcome_id": outcome.get("id"),
                    "outcome_trait": outcome.get("trait"),
                    "beta": mr.get("b"),
                    "se": mr.get("se"),
                    "pval": mr.get("pval"),
                    "method": mr.get("method"),
                    "selection": mr.get("selection"),
                    "moescore": mr.get("moescore"),
                }
            )

        metadata = {
            "exposure_trait": used_exposure,
            "outcome_trait": used_outcome,
            "pval_threshold": pval_threshold,
            "source": "EpiGraphDB",
            "description": (
                "Mendelian Randomization evidence. beta = causal effect estimate. "
                "moescore > 0.9 suggests high-quality instruments."
            ),
        }
        if not results:
            # Don't let an exact-label miss read as 'no causal evidence'.
            metadata["note"] = (
                f"No MR results for exposure '{exposure_trait or '(any)'}' -> outcome "
                f"'{outcome_trait or '(any)'}'. EpiGraphDB matches exact, case-sensitive GWAS "
                "trait labels. Use EpiGraphDB_search_opengwas to find the exact "
                "trait label, then retry with that label."
            )
        elif (used_exposure, used_outcome) != (exposure_trait, outcome_trait):
            metadata["note"] = (
                f"Input labels did not match exactly; matched on '{used_exposure}'"
                f" -> '{used_outcome}' after case normalization."
            )

        has_more = offset + len(page_results) < len(results)
        return {
            "status": "success",
            "data": {
                "mr_results": mr_results,
                "total_count": len(results),
                "returned_count": len(mr_results),
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": offset + len(page_results) if has_more else None,
                "result_set_complete": offset == 0 and not has_more,
            },
            "metadata": metadata,
        }

    def _get_genetic_cor(self, arguments: dict) -> dict:
        """Get genetic correlations between a trait and other GWAS traits."""
        trait = arguments.get("trait", "").strip()
        if not trait:
            return {
                "status": "error",
                "error": "trait parameter is required (e.g., 'Body mass index')",
            }

        # /genetic-cor filters by |rg| only; pval_threshold is applied below.
        min_abs_rg = arguments.get("min_abs_rg")
        min_abs_rg = 0.8 if min_abs_rg is None else abs(float(min_abs_rg))
        pval_threshold = arguments.get("pval_threshold")
        pval_threshold = 0.05 if pval_threshold is None else float(pval_threshold)
        results = self._query_genetic_cor(trait, min_abs_rg)
        used_trait = trait
        # The /genetic-cor graph matches exact, case-sensitive trait labels;
        # retry sentence-case variants when the exact label returns nothing.
        if not results:
            for variant in self._casing_variants(trait):
                if variant == trait:
                    continue
                retry = self._query_genetic_cor(variant, min_abs_rg)
                if retry:
                    results, used_trait = retry, variant
                    break

        # Nothing above the cut-off is not nothing at all: say what lies below it.
        weaker = 0
        if not results and min_abs_rg > 0:
            for variant in dict.fromkeys([trait, *self._casing_variants(trait)]):
                weaker = len(self._query_genetic_cor(variant, 0.0))
                if weaker:
                    used_trait = variant
                    break

        def pval_of(row):
            cor = row.get("gc") or row.get("cor") or {}
            return cor["p"] if cor.get("p") is not None else cor.get("rg_pval")

        above_cutoff = len(results)
        results = [
            r for r in results if pval_of(r) is None or pval_of(r) <= pval_threshold
        ]
        removed_by_pval = above_cutoff - len(results)

        limit = max(1, min(int(arguments.get("limit", 50)), 500))
        offset = max(0, int(arguments.get("offset", 0)))
        page_results = results[offset : offset + limit]
        cor_results = []
        for r in page_results:
            # /genetic-cor now answers {trait, assoc_trait, gc: {rg, rg_SE, p, h2,
            # ...}}; the older shape was {trait1, trait2, cor: {rg_se, rg_pval, ...}}.
            # Reading only the old keys returned every field as null.
            trait1 = r.get("trait") or r.get("trait1") or {}
            trait2 = r.get("assoc_trait") or r.get("trait2") or {}
            cor = r.get("gc") or r.get("cor") or {}

            def pick(*keys):
                for key in keys:
                    if cor.get(key) is not None:
                        return cor[key]
                return None

            cor_results.append(
                {
                    "trait1_id": trait1.get("id"),
                    "trait1_trait": trait1.get("trait"),
                    "trait2_id": trait2.get("id"),
                    "trait2_trait": trait2.get("trait"),
                    "rg": pick("rg"),
                    "rg_se": pick("rg_SE", "rg_se"),
                    "rg_pval": pick("p", "rg_pval"),
                    "h2": pick("h2"),
                    "h2_intercept": pick("h2_intercept"),
                    # rg arrived with its standard error and h2 without one,
                    # and the two LDSC intercepts arrived with neither. The
                    # intercepts are how a genetic correlation is judged:
                    # rg_intercept away from 0 is sample overlap, h2_intercept
                    # away from 1 is population stratification or unmodelled
                    # confounding, and an rg of 0.95 means a different thing
                    # under each. Z is the test statistic the p-value came
                    # from, which survives a p of 1e-309 reaching the floor.
                    "z": pick("Z", "z"),
                    "rg_intercept": pick("rg_intercept"),
                    "rg_intercept_se": pick("rg_intercept_SE", "rg_intercept_se"),
                    "h2_se": pick("h2_SE", "h2_se"),
                    "h2_intercept_se": pick("h2_intercept_SE", "h2_intercept_se"),
                }
            )

        metadata = {
            "trait": used_trait,
            "source": "EpiGraphDB",
            "min_abs_rg": min_abs_rg,
            "pval_threshold": pval_threshold,
            "removed_by_pval_threshold": removed_by_pval,
            "description": (
                "rg = genetic correlation coefficient (-1 to 1). Only pairs with "
                f"|rg| > {min_abs_rg:g} and p <= {pval_threshold:g} are listed; lower "
                "min_abs_rg for weaker ones."
            ),
        }
        if weaker:
            metadata["note"] = (
                f"No correlation with |rg| > {min_abs_rg:g} for '{used_trait}', but "
                f"{weaker} weaker ones are stored: ask again with a lower min_abs_rg."
            )
        elif not results and removed_by_pval:
            metadata["note"] = (
                f"'{used_trait}' has {removed_by_pval} correlations with |rg| > "
                f"{min_abs_rg:g}, but none with p <= {pval_threshold:g}: ask again "
                "with a higher pval_threshold."
            )
        elif not results:
            # Many common labels (e.g. 'Body mass index') have no node in the
            # genetic-correlation graph even though they exist in OpenGWAS;
            # don't let that read as 'no shared genetics'.
            metadata["note"] = (
                f"No genetic correlations found for '{trait}'. The /genetic-cor "
                "graph matches exact, case-sensitive labels and covers part of "
                "OpenGWAS, so many traits return empty. Try a related "
                "label (e.g. 'Waist circumference' for adiposity) or rely on "
                "bidirectional MR for triangulation instead."
            )
        elif used_trait != trait:
            metadata["note"] = (
                f"Matched on '{used_trait}' after case normalization of '{trait}'."
            )

        has_more = offset + len(page_results) < len(results)
        return {
            "status": "success",
            "data": {
                "correlations": cor_results,
                "total_count": len(results),
                "offset": offset,
                "limit": limit,
                "returned": len(cor_results),
                "has_more": has_more,
                "next_offset": offset + len(page_results) if has_more else None,
            },
            "metadata": metadata,
        }

    def _query_genetic_cor(self, trait: str, min_abs_rg: float) -> list:
        """Call the EpiGraphDB /genetic-cor endpoint for one trait label."""
        params = {"trait": trait, "cor_coef_threshold": min_abs_rg}
        resp = requests.get(
            f"{EPIGRAPHDB_BASE}/genetic-cor", params=params, timeout=self.timeout
        )
        resp.raise_for_status()
        return resp.json().get("results", [])

    def _get_drugs_risk_factors(self, arguments: dict) -> dict:
        """Get drugs associated with a risk factor trait via genetic evidence."""
        trait = arguments.get("trait", "").strip()
        if not trait:
            return {
                "status": "error",
                "error": "trait parameter is required (e.g., 'Body mass index', 'LDL cholesterol')",
            }

        pval_threshold = float(arguments.get("pval_threshold", 1e-4))
        url = f"{EPIGRAPHDB_BASE}/drugs/risk-factors"
        # Exact, case-sensitive labels here too: "body mass index" has no drugs
        # and "Body mass index" has thousands of rows.
        used_trait, results = trait, []
        for variant in self._casing_variants(trait):
            resp = requests.get(
                url,
                params={"trait": variant, "pval_threshold": pval_threshold},
                timeout=self.timeout,
            )
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if results:
                used_trait = variant
                break

        note = None
        if not results:
            note = (
                f"No drugs for '{trait}'. EpiGraphDB matches exact GWAS trait labels "
                "here; find the label with EpiGraphDB_search_opengwas and retry."
            )
        elif used_trait != trait:
            note = f"Matched on '{used_trait}' after case normalization of '{trait}'."

        # Deduplicate by drug label. The grouping is the useful part; what
        # it used to throw away was everything the group was made of. Each of
        # the 43,410 rows a BMI query answers carries the Mendelian
        # randomisation estimate the repurposing claim rests on -- beta, its
        # standard error, the p-value, the method and the MOE score -- plus
        # the outcome trait the exposure was tested against. The wrapper kept
        # the first row's gene and variant, counted the rest, and dropped all
        # of it, so "ATORVASTATIN, APOE, rs7412, 7" was the whole answer for a
        # drug whose evidence includes b=-0.84 (se 0.020, FE IVW, moescore
        # 1.0) against self-reported heart attack.
        seen_drugs: dict[str, Any] = {}
        for r in results:
            drug = r.get("drug", {})
            drug_label = drug.get("label", "")
            gene = (r.get("gene") or {}).get("name")
            variant = (r.get("variant") or {}).get("name")
            assoc = r.get("assoc_trait") or {}
            mr = r.get("mr") or {}
            row = {
                "gene": gene,
                "variant": variant,
                "outcome_trait": assoc.get("trait"),
                "outcome_trait_id": assoc.get("id"),
                "beta": mr.get("b"),
                "se": mr.get("se"),
                "pval": mr.get("pval"),
                "method": mr.get("method"),
                "selection": mr.get("selection"),
                "moescore": mr.get("moescore"),
            }
            entry = seen_drugs.get(drug_label)
            if entry is None:
                entry = seen_drugs[drug_label] = {
                    "drug": drug_label,
                    "gene": gene,
                    "variant": variant,
                    "evidence_count": 0,
                    "genes": [],
                    "variants": [],
                    "outcome_traits": [],
                    "evidence": [],
                }
            entry["evidence_count"] += 1
            for key, value in (("genes", gene), ("variants", variant)):
                if value and value not in entry[key]:
                    entry[key].append(value)
            label = assoc.get("trait")
            if label and label not in entry["outcome_traits"]:
                entry["outcome_traits"].append(label)
            entry["evidence"].append(row)

        for entry in seen_drugs.values():
            # Most significant first, so a capped list is the strongest
            # evidence rather than whichever rows the graph happened to
            # return first. Rows with no p-value sort last instead of
            # ranking as if p were 0.
            entry["evidence"].sort(
                key=lambda row: (row["pval"] is None, row["pval"] or 0.0)
            )
            kept = entry["evidence"][:EVIDENCE_ROWS_PER_DRUG]
            entry["evidence_truncated"] = len(entry["evidence"]) > len(kept)
            entry["evidence"] = kept
            entry["gene_count"] = len(entry["genes"])
            entry["outcome_trait_count"] = len(entry["outcome_traits"])
            entry["genes"] = entry["genes"][:GENES_PER_DRUG]
            entry["outcome_traits"] = entry["outcome_traits"][:GENES_PER_DRUG]
            entry["variants"] = entry["variants"][:GENES_PER_DRUG]

        all_drugs = sorted(seen_drugs.values(), key=lambda x: -x["evidence_count"])
        limit = max(1, min(int(arguments.get("limit", 30)), 500))
        offset = max(0, int(arguments.get("offset", 0)))
        drug_list = all_drugs[offset : offset + limit]
        has_more = offset + len(drug_list) < len(all_drugs)

        return {
            "status": "success",
            "data": {
                # Which GWAS the exposure was actually taken from. The tool
                # echoed back the label the caller typed and not the IEU
                # OpenGWAS id behind it, so "Body mass index" gave no way to
                # tell which of the several BMI studies the estimates came
                # from. Read from the rows rather than resolved separately.
                "exposure_trait": (
                    (results[0].get("trait") or {}).get("trait") if results else None
                ),
                "exposure_trait_id": (
                    (results[0].get("trait") or {}).get("id") if results else None
                ),
                "drugs": drug_list,
                "total_evidence_count": len(results),
                "unique_drug_count": len(seen_drugs),
                "evidence_rows_per_drug": EVIDENCE_ROWS_PER_DRUG,
                "offset": offset,
                "limit": limit,
                "returned": len(drug_list),
                "has_more": has_more,
                "next_offset": offset + len(drug_list) if has_more else None,
            },
            "metadata": {
                "trait": used_trait,
                "pval_threshold": pval_threshold,
                **({"note": note} if note else {}),
                "source": "EpiGraphDB",
                "description": (
                    "Drugs whose target genes are associated with the trait via GWAS. "
                    "Useful for drug repurposing and prioritization. Each drug "
                    f"carries its {EVIDENCE_ROWS_PER_DRUG} most significant "
                    "Mendelian randomisation rows (lowest p-value first) out of "
                    "evidence_count, with the outcome trait each estimate was "
                    "measured against; evidence_truncated says when there are more. "
                    "Each estimate belongs to the exposure->outcome trait pair "
                    "rather than to the gene: the gene and variant are the "
                    "instrument linking the drug to that pair, so several rows "
                    "of one drug can share a beta while naming different genes."
                ),
            },
        }

    def _get_gwas_efo(self, arguments: dict) -> dict:
        """Map GWAS traits to EFO (Experimental Factor Ontology) terms."""
        trait = arguments.get("trait", "").strip()
        if not trait:
            return {
                "status": "error",
                "error": "trait parameter is required (e.g., 'Body mass index', 'coronary artery disease')",
            }

        params = {
            "trait": trait,
        }

        url = f"{EPIGRAPHDB_BASE}/ontology/gwas-efo"
        resp = requests.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()

        results = data.get("results", [])

        # Deduplicate by EFO term
        seen_efo: dict = {}
        for r in results:
            efo = r.get("efo", {})
            gwas = r.get("gwas", {})
            efo_id = efo.get("id", "")
            if efo_id not in seen_efo:
                seen_efo[efo_id] = {
                    "efo_id": efo_id,
                    "efo_label": efo.get("value"),
                    "gwas_id": gwas.get("id"),
                    "gwas_trait": gwas.get("trait"),
                    "score": r.get("r", {}).get("score"),
                    "gwas_studies": [],
                }
            seen_efo[efo_id]["gwas_studies"].append(
                {
                    "gwas_id": gwas.get("id"),
                    "gwas_trait": gwas.get("trait"),
                    "score": r.get("r", {}).get("score"),
                }
            )

        efo_list = list(seen_efo.values())

        return {
            "status": "success",
            "data": {
                "efo_mappings": efo_list,
                "total_count": len(efo_list),
            },
            "metadata": {
                "trait": trait,
                "source": "EpiGraphDB",
                "description": "Maps GWAS trait names to EFO ontology terms for standardization",
            },
        }

    def _search_gene(self, arguments: dict) -> dict:
        """Search for genes in EpiGraphDB by name or Ensembl ID."""
        gene_name = arguments.get("gene_name")
        gene_id = arguments.get("gene_id")

        if not gene_name and not gene_id:
            return {
                "status": "error",
                "error": "Either gene_name or gene_id (Ensembl ID) is required",
            }

        limit = max(1, min(int(arguments.get("limit", 10)), 200))
        params: dict[str, Any] = {"limit": limit}
        if gene_name:
            params["name"] = gene_name
        elif gene_id:
            params["id"] = gene_id

        url = f"{EPIGRAPHDB_BASE}/meta/nodes/Gene/search"
        resp = requests.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()

        results = data.get("results", [])
        genes = []
        for r in results:
            node = r.get("node", {})
            genes.append(
                {
                    "ensembl_id": node.get("ensembl_id"),
                    "name": node.get("_name"),
                    "description": node.get("description"),
                    "chr": node.get("chr"),
                    "start": node.get("start"),
                    "end": node.get("end"),
                    "gene_type": node.get("type"),
                    "druggability_tier": node.get("druggability_tier"),
                    "bio_druggable": node.get("bio_druggable"),
                    "small_mol_druggable": node.get("small_mol_druggable"),
                }
            )

        # The fuzzy-search endpoint exposes a limit (maximum 200) but no
        # offset or exact count.  A full name-search page is therefore known
        # to be potentially incomplete and must not be labelled as a total.
        truncated = bool(gene_name and len(genes) == limit)
        return {
            "status": "success",
            "data": {
                "genes": genes,
                "returned_count": len(genes),
                "total_found": None if truncated else len(genes),
                "limit": limit,
                "truncated": truncated,
                "result_set_complete": not truncated,
            },
            "metadata": {
                "query_name": gene_name,
                "query_id": gene_id,
                "source": "EpiGraphDB",
                "description": "Gene info including druggability tiers from EpiGraphDB",
                **(
                    {
                        "note": (
                            "The EpiGraphDB fuzzy gene-search endpoint returned its "
                            f"maximum page of {limit} rows but provides no offset. "
                            "Additional matches may exist; narrow gene_name or query "
                            "an exact Ensembl gene_id."
                        )
                    }
                    if truncated
                    else {}
                ),
            },
        }

    def _get_gene_drugs(self, arguments: dict) -> dict:
        """Get drug-gene associations from pharmacogenomics databases."""
        gene_name = (
            arguments.get("gene_name") or arguments.get("gene_symbol") or ""
        ).strip()
        if not gene_name:
            return {
                "status": "error",
                "error": "gene_name parameter is required (e.g., 'TP53', 'BRCA1', 'EGFR')",
            }

        url = f"{EPIGRAPHDB_BASE}/gene/drugs"
        results = []
        # Symbols are matched by exact case.
        for symbol in dict.fromkeys([gene_name, gene_name.upper()]):
            resp = requests.get(url, params={"gene_name": symbol}, timeout=self.timeout)
            resp.raise_for_status()
            results = resp.json().get("results", [])
            if results:
                gene_name = symbol
                break
        drug_associations = []
        for r in results:
            gene = r.get("gene", {})
            drug = r.get("drug", {})
            rel = r.get("r", {})
            drug_associations.append(
                {
                    "gene": gene.get("name"),
                    "drug": drug.get("label"),
                    "source": r.get("r_source"),
                    "pharmgkb_evidence": rel.get("pharmgkb_level_of_evidence"),
                    "cpic_level": rel.get("cpic_level"),
                    "pgx_on_fda_label": rel.get("pgx_on_fda_label"),
                    "guideline": rel.get("guideline"),
                    # /gene/drugs answers two row shapes, one per source, and
                    # only the CPIC one was read. All 43 rows of an EGFR query
                    # come from OPENTARGETS_DRUG_TO_TARGET and carry
                    # `action_type` and `phase` instead -- so the gene and the
                    # drug label came back beside four nulls, with neither the
                    # direction of the drug's effect nor how far it got in the
                    # clinic. DPYD returns three CPIC rows and one OpenTargets
                    # row, so a single query can hold both shapes.
                    "action_type": rel.get("action_type"),
                    "clinical_phase": rel.get("phase"),
                }
            )

        return {
            "status": "success",
            "data": {
                "gene_drug_associations": drug_associations,
                "total_count": len(drug_associations),
            },
            "metadata": {
                "gene_name": gene_name,
                "source": "EpiGraphDB (CPIC, PharmGKB)",
                "description": "Pharmacogenomics drug-gene associations with clinical evidence levels",
            },
        }

    def _search_opengwas(self, arguments: dict) -> dict:
        """Search OpenGWAS database for GWAS studies by trait name using NLP."""
        query = arguments.get("query", "").strip()
        if not query:
            return {
                "status": "error",
                "error": "query parameter is required (e.g., 'body mass index', 'coronary heart disease')",
            }

        top_n = max(1, min(int(arguments.get("top_n") or 10), 200))
        # Without include_meta_nodes the list mixes diseases, EFO terms and
        # literature terms with the studies.
        params = {
            "text": query,
            "include_meta_nodes": "Gwas",
            "limit": top_n,
        }

        url = f"{EPIGRAPHDB_BASE}/nlp/query/text"
        resp = requests.get(url, params=params, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()

        results_data = data.get("results", {})
        # NLP endpoint returns {"results": {"results": [...], "clean_text": ...}}
        if isinstance(results_data, dict):
            inner_results = results_data.get("results", [])
        else:
            inner_results = results_data if isinstance(results_data, list) else []

        studies = []
        for r in inner_results[:top_n]:
            if r.get("meta_node") == "Gwas" or not r.get("meta_node"):
                studies.append(
                    {
                        "id": r.get("id"),
                        "trait": r.get("name") or r.get("text"),
                        "similarity_score": r.get("score"),
                        "meta_node": r.get("meta_node"),
                    }
                )

        return {
            "status": "success",
            "data": {
                "gwas_studies": studies,
                "total_found": len(studies),
            },
            "metadata": {
                "query": query,
                "source": "EpiGraphDB / IEU OpenGWAS (NLP search)",
                "description": (
                    "Search OpenGWAS GWAS studies by trait name similarity. "
                    "Use returned 'id' values (e.g., 'ieu-a-2') in MR analyses."
                ),
            },
        }
