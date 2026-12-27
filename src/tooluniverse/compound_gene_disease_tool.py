"""Compound tool: gather gene-disease associations from multiple databases in one call.

Queries DisGeNET, OMIM, OpenTargets, GenCC, and ClinVar for a given gene or disease,
cross-references results, and returns a unified comparison table with concordance scores.
"""

from typing import Any, Dict, List

from .base_tool import BaseTool
from .compound_catalog import loaded_catalog
from .tool_registry import register_tool


def _truncate_msg(msg: str, limit: int = 240) -> str:
    """Truncate an error message on a word boundary, never mid-word.

    Sub-tool error messages (e.g. DisGeNET's "...resolve first (e.g.
    umls_search_concepts), then pass disease='C0152200'.") are the only
    actionable guidance a caller gets on a failed source; cutting them off
    mid-word at a fixed character count silently drops that guidance.
    """
    if len(msg) <= limit:
        return msg
    head = msg[:limit].rsplit(" ", 1)[0]
    return head + "..."


@register_tool("CompoundGeneDiseaseAssociationTool")
class CompoundGeneDiseaseAssociationTool(BaseTool):
    """Query multiple gene-disease databases in a single call."""

    SOURCES = ["DisGeNET", "OMIM", "OpenTargets", "GenCC", "ClinVar"]

    # Response caps, named so the slicing and the disclosure that restates what
    # it cut can never drift apart.
    ASSOCIATION_CAP = 50
    PER_SOURCE_CAP = 10

    def __init__(self, tool_config: Dict[str, Any], **kwargs):
        super().__init__(tool_config)
        self._tooluniverse = kwargs.get("tooluniverse")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        gene = arguments.get("gene") or arguments.get("gene_symbol")
        disease = arguments.get("disease")
        if not gene and not disease:
            return {
                "status": "error",
                "error": "At least one of 'gene' or 'disease' is required.",
            }

        tu = loaded_catalog(self._tooluniverse)

        results_by_source: Dict[str, Any] = {}
        sources_failed: List[str] = []
        notes: List[str] = []

        def _try_tool(source_name, tool_name, args):
            """Call a tool and handle errors gracefully."""
            try:
                r = tu.run_one_function({"name": tool_name, "arguments": args})
                if isinstance(r, dict) and r.get("status") == "error":
                    sources_failed.append(
                        f"{source_name}: {_truncate_msg(r.get('error', 'unknown error'))}"
                    )
                    return r
                return r
            except Exception as e:
                sources_failed.append(f"{source_name}: {_truncate_msg(str(e))}")
                return {"status": "error", "error": str(e)}

        # 1. DisGeNET
        if disease:
            r = _try_tool(
                "DisGeNET", "DisGeNET_search_disease", {"disease": disease, "limit": 20}
            )
        else:
            r = _try_tool(
                "DisGeNET", "DisGeNET_search_gene", {"gene": gene, "limit": 20}
            )
        results_by_source["DisGeNET"] = self._extract_genes_or_diseases(
            r, "DisGeNET", query_by_disease=bool(disease)
        )

        # 2. OMIM
        r = _try_tool("OMIM", "OMIM_search", {"query": disease or gene, "limit": 10})
        results_by_source["OMIM"] = self._extract_genes_or_diseases(
            r, "OMIM", query_by_disease=bool(disease)
        )

        # 3. OpenTargets
        # Fix-R30D-6: for a gene-only query, passing the gene symbol into
        # OpenTargets_get_disease_ids_by_name (a disease-name search) doesn't
        # look up the gene's associated diseases at all -- confirmed live it
        # returns 0-1 spurious hits that merely happen to contain the gene
        # symbol as a substring (e.g. "congenital muscular dystrophy due to
        # LMNA mutation"), not real gene->disease associations (OpenTargets
        # itself has 6084 for LMNA). Resolve the gene symbol to its Ensembl
        # ID first and query its associated-diseases list instead.
        if disease:
            r = self._opentargets_disease_genes(tu, disease, sources_failed, notes)
        else:
            r = self._opentargets_gene_diseases(tu, gene, sources_failed)
        results_by_source["OpenTargets"] = self._extract_genes_or_diseases(
            r, "OpenTargets", query_by_disease=bool(disease)
        )

        # 4. GenCC
        if gene:
            r = _try_tool("GenCC", "GenCC_search_gene", {"gene_symbol": gene})
        else:
            r = _try_tool("GenCC", "GenCC_search_disease", {"disease": disease})
        results_by_source["GenCC"] = self._extract_genes_or_diseases(
            r, "GenCC", query_by_disease=bool(disease)
        )

        # 5. ClinVar -- Fix-R80A-1: "query" is documented as an alias for
        # "condition" (a disease/phenotype free-text search), not a gene
        # lookup -- the exact same mistake already caught and fixed in the
        # sibling compound_variant_tool.py (Fix-R31D-4/R31A-3), but never
        # ported here. Confirmed live that {"query": "LDLR"} silently
        # returned ClinVar rows for LDLR-related variants anyway (a
        # coincidental partial match, not a deliberate gene lookup) whose
        # `genes` field then got mislabeled as "disease" entries below (see
        # that fix for why genes can't be used as disease names at all).
        # Branch on gene/disease the same way DisGeNET/OpenTargets already do
        # above.
        if disease:
            r = _try_tool(
                "ClinVar",
                "ClinVar_search_variants",
                {"condition": disease, "limit": 10},
            )
        else:
            r = _try_tool(
                "ClinVar", "ClinVar_search_variants", {"gene": gene, "limit": 10}
            )
        results_by_source["ClinVar"] = self._extract_genes_or_diseases(
            r, "ClinVar", query_by_disease=bool(disease)
        )

        clinvar_failed = any(f.startswith("ClinVar:") for f in sources_failed)
        # Only the gene->disease direction has the ClinVar data-shape limitation
        # (its rows carry no disease name). In the disease->gene direction ClinVar
        # DOES contribute (the variants' `genes` field), so no note is needed.
        if not clinvar_failed and not results_by_source["ClinVar"] and not disease:
            notes.append(
                "ClinVar was queried successfully but contributed no entries to "
                "the disease-name comparison: ClinVar_search_variants' response "
                "carries variant title/genes/clinical_significance, not a "
                "condition/disease name, so this tool cannot extract named "
                "disease associations from it. This is a data-shape limitation, "
                "not evidence ClinVar has no data for this gene/disease."
            )

        associations = self._build_concordance(results_by_source)

        limit = max(1, min(int(arguments.get("limit", self.ASSOCIATION_CAP)), 500))
        offset = max(0, int(arguments.get("offset", 0)))
        shown = associations[offset : offset + limit]
        association_has_more = offset + len(shown) < len(associations)

        source_limit = max(
            1, min(int(arguments.get("source_limit", self.PER_SOURCE_CAP)), 500)
        )
        source_offset = max(0, int(arguments.get("source_offset", 0)))
        per_source_results = {}
        per_source_pagination = {}
        for source, source_rows in results_by_source.items():
            page = source_rows[source_offset : source_offset + source_limit]
            has_more = source_offset + len(page) < len(source_rows)
            per_source_results[source] = page
            per_source_pagination[source] = {
                "offset": source_offset,
                "limit": source_limit,
                "returned": len(page),
                "has_more": has_more,
                "next_offset": source_offset + len(page) if has_more else None,
            }

        result: Dict[str, Any] = {
            "query": {"gene": gene, "disease": disease},
            "sources_queried": list(results_by_source.keys()),
            "sources_failed": sources_failed,
            "num_associations": len(associations),
            "association_offset": offset,
            "association_limit": limit,
            "associations_has_more": association_has_more,
            "next_association_offset": (
                offset + len(shown) if association_has_more else None
            ),
            "associations": shown,
            "truncated": len(associations) > len(shown),
            "per_source_results": per_source_results,
            "per_source_result_counts": {
                k: len(v) for k, v in results_by_source.items()
            },
            "per_source_pagination": per_source_pagination,
        }
        notes.extend(self._disclosure_notes(result, results_by_source))
        if notes:
            result["notes"] = notes
        return {"status": "success", "data": result}

    def _disclosure_notes(
        self,
        result: Dict[str, Any],
        results_by_source: Dict[str, List[Dict[str, Any]]],
    ) -> List[str]:
        """Restate every figure this response quietly cut or skewed.

        Both caps truncate real data, and a reader comparing "OpenTargets: 10"
        against "num_associations: 29" was left to guess whether OpenTargets
        really had ten diseases or had been cut off at ten. The concordance
        denominator skews the other way: `total_sources_queried` counts sources
        that never answered, so agreement reads as disagreement.
        """
        notes: List[str] = []
        if result["truncated"]:
            limit = result.get("association_limit", self.ASSOCIATION_CAP)
            offset = result.get("association_offset", 0)
            next_offset = result.get("next_association_offset")
            notes.append(
                f"'associations' is truncated: {result['num_associations']} "
                "associations were built ('num_associations') but only "
                f"{limit} per page are returned (offset {offset}), ranked by "
                "cross-source concordance then best score. An entity absent "
                "from this list is not evidence that no source reported it."
                + (
                    f" Re-run with offset={next_offset} for the next page."
                    if next_offset is not None
                    else ""
                )
            )
        pagination = result.get("per_source_pagination", {})
        cut = []
        for k, n in result["per_source_result_counts"].items():
            page = pagination.get(k, {})
            shown = page.get("returned", min(n, self.PER_SOURCE_CAP))
            if n > shown:
                cut.append(f"{k} {shown} of {n}")
        if cut:
            source_limit = next(
                (p["limit"] for p in pagination.values() if "limit" in p),
                self.PER_SOURCE_CAP,
            )
            notes.append(
                f"'per_source_results' is truncated to {source_limit} rows "
                f"per source ({', '.join(cut)}); 'per_source_result_counts' gives "
                "the untruncated count each source returned and "
                "'per_source_pagination' the next 'source_offset'. Do not read a "
                "source's row count there as how much data it has."
            )
        # Only worth saying when the denominator actually misleads. With every
        # source contributing, concordance / total_sources_queried is a fair
        # fraction, and a note that always fires is a note nobody reads.
        with_data = self._sources_with_data(results_by_source)
        if len(with_data) < len(results_by_source):
            notes.append(
                "'concordance' counts the sources that named an entity; its "
                f"companion 'total_sources_queried' is {len(results_by_source)}, "
                "every source this tool attempts, including any that failed or "
                f"returned nothing. Only {len(with_data)} of them contributed any "
                f"entity here ({', '.join(with_data) if with_data else 'none'}), so "
                "concordance / total_sources_queried understates agreement; divide "
                "by 'total_sources_with_data' on each row instead, and read "
                "'sources_failed' before reading a low concordance as disagreement "
                "rather than absence."
            )
        return notes

    def _opentargets_gene_diseases(
        self, tu, gene: str, sources_failed: List[str]
    ) -> Dict[str, Any]:
        """Resolve a gene symbol to its OpenTargets/Ensembl target ID, then
        fetch its real associated-diseases list. OpenTargets has no
        symbol-keyed "diseases for this gene" endpoint, so this chains the
        target-name search (for the ID) with the ID-based diseases lookup.

        Both calls are wrapped the same way `_try_tool` wraps every other
        source in `run()` -- an unhandled exception here (e.g. a network
        error) would otherwise propagate out of `run()` and kill the whole
        multi-source lookup instead of just marking OpenTargets failed."""
        try:
            search = tu.run_one_function(
                {
                    "name": "OpenTargets_get_target_id_description_by_name",
                    "arguments": {"targetName": gene},
                }
            )
            hits = (search or {}).get("data", {}).get("search", {}).get("hits", [])
            if not hits:
                sources_failed.append(f"OpenTargets: no target match for gene '{gene}'")
                return {
                    "status": "error",
                    "error": f"No target match for gene '{gene}'",
                }

            # Fix-R28D-2: OpenTargets_get_target_id_description_by_name is a
            # fuzzy free-text search, so an unrecognised symbol still comes back
            # with a full hit list ranked by text relevance. Falling back to
            # hits[0] when nothing matched exactly made the tool answer about a
            # DIFFERENT gene with no signal at all -- confirmed live that
            # {"gene": "THP"} (the clinical alias for uromodulin) returned
            # GLI2's holoprosencephaly associations at score 0.80, shaped
            # exactly like a correct answer. The hits carry only id/name/
            # description -- no synonym fields -- so the alias is genuinely
            # unresolvable here; report it as unresolved and name the
            # candidates instead of guessing.
            gene_upper = gene.upper()
            match = next(
                (h for h in hits if h.get("name", "").upper() == gene_upper), None
            )
            if match is None:
                candidates = [h.get("name", "") for h in hits if h.get("name")][:8]
                candidate_text = ", ".join(candidates) if candidates else "none named"
                msg = (
                    f"'{gene}' did not exactly match any OpenTargets target "
                    f"symbol, so no associated diseases were fetched (answering "
                    f"with another target's diseases would misattribute them to "
                    f"'{gene}'). The fuzzy target search returned these "
                    f"candidate symbols: {candidate_text}. Re-query with the "
                    f"exact approved symbol you mean."
                )
                sources_failed.append(f"OpenTargets: {msg}")
                return {"status": "error", "error": msg}
            ensembl_id = match.get("id")

            result = tu.run_one_function(
                {
                    "name": "OpenTargets_get_diseases_phenotypes_by_target_ensembl",
                    "arguments": {"ensemblId": ensembl_id},
                }
            )
            if isinstance(result, dict) and result.get("status") == "error":
                sources_failed.append(
                    f"OpenTargets: {_truncate_msg(result.get('error', 'unknown error'))}"
                )
            return result
        except Exception as e:
            sources_failed.append(f"OpenTargets: {_truncate_msg(str(e))}")
            return {"status": "error", "error": str(e)}

    def _opentargets_disease_genes(
        self, tu, disease: str, sources_failed: List[str], notes: List[str]
    ) -> Dict[str, Any]:
        """Resolve a disease name to its OpenTargets EFO id, then fetch its real
        associated-targets (gene) list -- the disease-direction parallel of
        _opentargets_gene_diseases. The bare disease-name search
        (get_disease_ids_by_name / get_disease_id_description_by_name) only
        returns matching disease *names*, NOT the genes associated with the
        disease, so without this chaining a disease-query's OpenTargets
        contribution was just the queried disease echoed back instead of its
        associated genes (the disease-direction twin of the gene-direction bug
        already fixed by Fix-R30D-6).

        `get_disease_id_description_by_name` is a fuzzy free-text search, so any
        string comes back with a relevance-ranked hit list whose top entry is
        often a differently-named record (diseaseName="CF" -> "cystic
        fibrosis"; "alzheimer" -> "Alzheimer disease"; "type 2 diabetes" ->
        "type 2 diabetes mellitus"). Taking hits[0]'s id blindly made the
        associated-genes list that followed belong to whichever disease the
        search ranked first, labelled under the caller's query with nothing
        signalling the substitution -- the identity-fabrication twin of
        Fix-R28D-2 on the gene direction. Disease names are free text, so an
        exact-name-or-error rule (used there for gene symbols) would reject
        ordinary queries; instead, prefer an exact (case-insensitive) name
        match when present, and whenever the chosen record is NOT one, disclose
        which disease was actually used -- its name and id -- plus the other
        candidates, so the caller can verify it or re-query."""
        try:
            search = tu.run_one_function(
                {
                    "name": "OpenTargets_get_disease_id_description_by_name",
                    "arguments": {"diseaseName": disease},
                }
            )
            hits = (search or {}).get("data", {}).get("search", {}).get("hits", [])
            if not hits:
                sources_failed.append(f"OpenTargets: no disease match for '{disease}'")
                return {"status": "error", "error": f"No disease match for '{disease}'"}
            requested = disease.strip().lower()
            exact = next(
                (h for h in hits if (h.get("name") or "").strip().lower() == requested),
                None,
            )
            chosen = exact if exact is not None else hits[0]
            efo_id = chosen.get("id")
            if exact is None:
                chosen_name = chosen.get("name") or efo_id
                others = [
                    h.get("name")
                    for h in hits[1:6]
                    if h.get("name") and h is not chosen
                ]
                notes.append(
                    f"OpenTargets has no disease whose name exactly matches the "
                    f"query '{disease}'; the associated-genes it contributed here "
                    f"are for the closest text match it returned, '{chosen_name}' "
                    f"({efo_id})."
                    + (
                        f" Other candidates OpenTargets returned: {', '.join(others)}."
                        if others
                        else ""
                    )
                    + " If that is not the disease you meant, re-query with its "
                    "exact OpenTargets disease name."
                )
            result = tu.run_one_function(
                {
                    "name": "OpenTargets_get_associated_targets_by_disease_efoId",
                    "arguments": {"efoId": efo_id},
                }
            )
            if isinstance(result, dict) and result.get("status") == "error":
                sources_failed.append(
                    f"OpenTargets: {_truncate_msg(result.get('error', 'unknown error'))}"
                )
            return result
        except Exception as e:
            sources_failed.append(f"OpenTargets: {_truncate_msg(str(e))}")
            return {"status": "error", "error": str(e)}

    def _extract_genes_or_diseases(
        self, result: Any, source: str, query_by_disease: bool = False
    ) -> List[Dict[str, Any]]:
        """Extract the association *targets* from a tool result, direction-aware:
        the associated GENES when the caller queried by disease
        (disease->gene), the associated DISEASE names when they queried by gene
        (gene->disease). Without the direction split, a disease query just
        echoed back the queried disease name and dropped the genes that are the
        actual answer (e.g. GenCC returns cystic fibrosis + CFTR; the useful
        part for a disease query is CFTR)."""
        items = []
        if not isinstance(result, dict):
            return items
        if result.get("status") == "error":
            return items

        data = result.get("data", result)

        # GenCC "submissions" carry BOTH disease_title and gene_symbol; pick the
        # one the caller is asking for.
        if isinstance(data, dict) and "submissions" in data:
            for sub in data["submissions"]:
                if isinstance(sub, dict):
                    if query_by_disease:
                        name = sub.get("gene_symbol") or sub.get("disease_title") or ""
                    else:
                        name = sub.get("disease_title") or sub.get("gene_symbol") or ""
                    items.append(
                        {
                            "name": str(name),
                            "score": None,
                            "source": source,
                            "evidence": sub.get("classification", ""),
                        }
                    )
            return items

        # OpenTargets gene->disease: "target.associatedDiseases.rows"
        if isinstance(data, dict) and "target" in data:
            rows = (
                (data.get("target") or {}).get("associatedDiseases", {}).get("rows", [])
            )
            for row in rows:
                disease = (row or {}).get("disease") or {}
                name = disease.get("name", "")
                if name:
                    items.append(
                        {"name": str(name), "score": row.get("score"), "source": source}
                    )
            return items

        # OpenTargets disease->gene: "disease.associatedTargets.rows"
        if isinstance(data, dict) and "disease" in data:
            rows = (
                (data.get("disease") or {}).get("associatedTargets", {}).get("rows", [])
            )
            for row in rows:
                target = (row or {}).get("target") or {}
                name = target.get("approvedSymbol", "")
                if name:
                    items.append(
                        {"name": str(name), "score": row.get("score"), "source": source}
                    )
            return items

        # OpenTargets bare disease-name search fallback: "search.hits" (names).
        if isinstance(data, dict) and "search" in data:
            hits = data["search"].get("hits", [])
            for hit in hits:
                if isinstance(hit, dict):
                    name = hit.get("name", "")
                    items.append({"name": str(name), "score": None, "source": source})
            return items

        # ClinVar_search_variants rows carry a variant title + a `genes` list +
        # clinical_significance -- NOT a condition/disease name. For a GENE
        # query, extracting those genes would mislabel them as diseases in the
        # concordance (Fix-R80A-1: "LDLR"/"LDLR-AS1" appeared as fake diseases)
        # -- so contribute nothing. For a DISEASE query, though, a
        # condition-search returns that disease's variants and their `genes`
        # field IS the disease-associated gene set (e.g. cystic fibrosis ->
        # CFTR), so extract it.
        if isinstance(data, dict) and "variants" in data:
            if query_by_disease:
                for v in data.get("variants") or []:
                    if isinstance(v, dict):
                        for g in v.get("genes", []) or []:
                            if g:
                                items.append(
                                    {"name": str(g), "score": None, "source": source}
                                )
            return items

        # OMIM_search: each row is {"entry": {"titles": {"preferredTitle": ...},
        # "mimNumber": ...}} -- the identifying text is nested one level under
        # "entry", not a top-level gene/disease field, so the generic
        # extraction below (which only looks at top-level keys) always found
        # nothing and silently produced zero items for every OMIM query.
        # OMIM titles conflate gene and disorder names in one string (e.g.
        # "VON HIPPEL-LINDAU TUMOR SUPPRESSOR; VHL"), so there's no clean
        # gene-only/disease-only split to make here -- surface the title as-is
        # for both query directions, same as ClinVar's disease->gene branch
        # falls back to what the source actually gives us.
        if isinstance(data, dict) and "entries" in data:
            for row in data.get("entries") or []:
                entry = (row or {}).get("entry") or {}
                title = (entry.get("titles") or {}).get("preferredTitle", "")
                if title:
                    items.append({"name": str(title), "score": None, "source": source})
            return items

        # Generic list: prefer the field the caller is asking for -- gene fields
        # for a disease query, disease fields for a gene query.
        if isinstance(data, dict):
            data = data.get(
                "results", data.get("data", data.get("genes", data.get("entries", [])))
            )
        if isinstance(data, list):
            gene_fields = ("gene_symbol", "geneName", "gene", "symbol")
            disease_fields = ("disease", "diseaseName", "disease_name", "title", "name")
            order = (
                gene_fields + disease_fields
                if query_by_disease
                else disease_fields + gene_fields
            )
            for item in data:
                if isinstance(item, dict):
                    name = next((item[f] for f in order if item.get(f)), "")
                    score = item.get(
                        "score", item.get("gda_score", item.get("associationScore"))
                    )
                    if name:
                        items.append(
                            {"name": str(name), "score": score, "source": source}
                        )
        return items

    @staticmethod
    def _sources_with_data(
        results_by_source: Dict[str, List[Dict[str, Any]]],
    ) -> List[str]:
        """Sources that contributed at least one entity.

        One definition, used both for the per-row concordance denominator and
        for the note that explains it, so the two cannot drift apart.
        """
        return [k for k, v in results_by_source.items() if v]

    def _build_concordance(
        self, results_by_source: Dict[str, List[Dict[str, Any]]]
    ) -> List[Dict[str, Any]]:
        """Build a concordance table showing which entities appear in which sources."""
        entity_sources: Dict[str, Dict[str, Any]] = {}

        for source, items in results_by_source.items():
            for item in items:
                name = item["name"].upper()
                if name not in entity_sources:
                    entity_sources[name] = {
                        "name": item["name"],
                        "sources": [],
                        "scores": {},
                    }
                entity_sources[name]["sources"].append(source)
                if item.get("score") is not None:
                    entity_sources[name]["scores"][source] = item["score"]

        # `total_sources_queried` counts every source attempted, so a source
        # that failed (missing API key) or that structurally cannot contribute
        # (ClinVar carries no disease name in the gene->disease direction) still
        # inflates it, and "concordance 1 of 5" reads as four sources
        # disagreeing when only two could ever have answered. Carry the honest
        # denominator alongside it rather than silently redefining the old one.
        associations = []
        for entity_data in entity_sources.values():
            sources = entity_data["sources"]
            associations.append(
                {
                    "name": entity_data["name"],
                    "sources": sorted(set(sources)),
                    "concordance": len(set(sources)),
                    "total_sources_queried": len(results_by_source),
                    "total_sources_with_data": len(
                        self._sources_with_data(results_by_source)
                    ),
                    "scores": entity_data["scores"],
                }
            )

        # Rank by cross-source concordance first (agreement = confidence), then
        # by the best association score within a tier, then name as a stable
        # tiebreak. Without the score term, entities in the same concordance tier
        # were ordered alphabetically, which could bury the most-relevant entity
        # below an alphabetically-earlier lower-scored one (e.g. for "sickle cell"
        # the causal gene HBB -- OpenTargets' top target at score 0.81 -- sorted
        # below BCL11A). Scores are computed here anyway; use them. Kept as an
        # internal sort key so the output shape is unchanged.
        for a in associations:
            vals = [v for v in a["scores"].values() if isinstance(v, (int, float))]
            a["_best_score"] = max(vals) if vals else None
        associations.sort(
            key=lambda a: (
                -a["concordance"],
                0 if a["_best_score"] is not None else 1,
                -(a["_best_score"] or 0),
                a["name"],
            )
        )
        for a in associations:
            a.pop("_best_score", None)
        return associations
