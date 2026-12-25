# impc_tool.py
"""
IMPC (International Mouse Phenotyping Consortium) Solr API tool for ToolUniverse.

IMPC provides standardized phenotyping data for knockout mouse lines,
covering all protein-coding genes in the mouse genome.

Data includes:
- Gene summaries with production/phenotyping status
- Mammalian Phenotype (MP) ontology annotations from knockout mice
- Statistical results from phenotyping pipelines
- Viability and fertility assessments

API Documentation: https://www.mousephenotype.org/help/programmatic-data-access/
Base URL: https://www.ebi.ac.uk/mi/impc/solr/
No authentication required.
"""

import requests
from typing import Dict, Any, Optional
from .base_tool import BaseTool
from .tool_registry import register_tool

# Base URL for IMPC Solr API
IMPC_SOLR_BASE = "https://www.ebi.ac.uk/mi/impc/solr"


@register_tool("IMPCTool")
class IMPCTool(BaseTool):
    """
    Tool for querying IMPC mouse phenotyping data via Solr API.

    Provides access to:
    - Gene information and phenotyping status
    - Mouse knockout phenotype associations (MP terms)
    - Statistical results from standardized phenotyping
    - Viability and fertility data

    No authentication required. Data freely available (CC-BY 4.0).
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_gene_summary"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the IMPC API call."""
        operation = self.operation

        if operation == "get_gene_summary":
            return self._get_gene_summary(arguments)
        elif operation == "get_phenotypes_by_gene":
            return self._get_phenotypes_by_gene(arguments)
        elif operation == "search_genes":
            return self._search_genes(arguments)
        elif operation == "get_gene_phenotype_hits":
            return self._get_gene_phenotype_hits(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _solr_query(
        self,
        core: str,
        query: str,
        rows: int = 50,
        start: int = 0,
        fields: Optional[str] = None,
        filter_query: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a Solr query against an IMPC core."""
        url = f"{IMPC_SOLR_BASE}/{core}/select"
        params = {
            "q": query,
            "rows": rows,
            "start": start,
            "wt": "json",
        }
        if fields:
            params["fl"] = fields
        if filter_query:
            params["fq"] = filter_query

        try:
            response = requests.get(url, params=params, timeout=self.timeout)
            response.raise_for_status()
            data = response.json()
            return {
                "status": "success",
                "response": data.get("response", {}),
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"IMPC Solr API timeout after {self.timeout}s",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"IMPC API HTTP error: {e.response.status_code}",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"IMPC API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    @staticmethod
    def _pagination(arguments: Dict[str, Any], default: int, maximum: int):
        limit = arguments.get("limit", default)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= maximum
        ):
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": f"limit must be an integer between 1 and {maximum}",
                    "parameter": "limit",
                },
            )
        offset = arguments.get("offset", 0)
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return (
                None,
                None,
                {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                    "parameter": "offset",
                },
            )
        return limit, offset, None

    @staticmethod
    def _page_fields(total: Any, returned: int, limit: int, offset: int):
        total_is_exact = (
            isinstance(total, int) and not isinstance(total, bool) and total >= 0
        )
        if not total_is_exact:
            total = None
        has_more = offset + returned < total if total_is_exact else None
        truncated = offset > 0 or has_more is True or not total_is_exact
        return {
            "total_results_is_exact": total_is_exact,
            "limit": limit,
            "offset": offset,
            "has_more": has_more,
            "next_offset": offset + returned if has_more and returned else None,
            "truncated": truncated,
            "result_set_complete": not truncated,
        }

    def _mouse_gene(self, symbol: str) -> tuple:
        """The one mouse gene a symbol means, however the caller wrote it.

        IMPC compares symbols letter by letter and knows mouse ones only, so
        PCSK9, pcsk9 and TP53 (Trp53 in mouse) match nothing by themselves. Its
        gene records carry the human ortholog's symbol and synonyms. Returns
        ``(gene, None)``, ``(None, None)`` when no single gene fits, or
        ``(None, error)`` when the lookup failed, which says nothing about it.
        """
        symbol = symbol.strip().replace('"', "")
        for clause in (
            f'marker_symbol:"{symbol}" OR marker_symbol:"{symbol.capitalize()}"',
            f'human_gene_symbol:"{symbol.upper()}"',
            f'human_symbol_synonym:"{symbol.upper()}" OR marker_synonym:"{symbol}"',
        ):
            result = self._solr_query(
                core="gene",
                query=clause,
                rows=2,
                fields="marker_symbol,mgi_accession_id,phenotype_status",
            )
            if result["status"] != "success":
                return None, {
                    "status": "error",
                    "error": (
                        f"No IMPC record is filed under '{symbol}' as written, and "
                        "looking up which mouse gene it means failed: "
                        f"{result['error']}"
                    ),
                }
            docs = result["response"].get("docs", [])
            if docs:
                return (docs[0] if len(docs) == 1 else None), None
        return None, None

    def _explain_no_results(self, arguments, operation, empty):
        """Ask again for the mouse gene the symbol means, or say why it is empty.

        "0 phenotypes" used to be the answer for a gene IMPC has never
        phenotyped, for one without a significant finding and for a symbol that
        is not a mouse gene.
        """
        symbol = arguments["gene_symbol"]
        gene, error = self._mouse_gene(symbol)
        if error:
            return error
        mgi_id = (gene or {}).get("mgi_accession_id")
        if not mgi_id:
            empty["message"] = (
                f"IMPC has no single mouse gene called '{symbol}', so this is not "
                "a finding about a gene. Look the mouse symbol or MGI ID up with "
                "IMPC_search_genes."
            )
            return empty
        found = gene.get("marker_symbol")
        if found == symbol:
            result = empty
        else:
            result = operation({**arguments, "gene_symbol": "", "mgi_id": mgi_id})
            if result["status"] != "success":
                return result
            result["matched_gene"] = f"{symbol} -> mouse {found} ({mgi_id})"
            result["data"]["gene_symbol"] = found
        data = result["data"]
        if not (data.get("total_phenotype_calls") or data.get("total_results")):
            status = gene.get("phenotype_status") or "not phenotyped"
            result["message"] = (
                f"IMPC has no matching result for mouse {found}. Its phenotyping "
                f"status is: {status}."
            )
        return result

    def _get_gene_summary(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get gene summary from IMPC including phenotyping status, viability, and basic info.

        Queries the 'gene' core for a given gene symbol.
        """
        gene_symbol = arguments.get("gene_symbol", "")
        mgi_id = arguments.get("mgi_id", "")

        if not gene_symbol and not mgi_id:
            return {
                "status": "error",
                "error": "Either gene_symbol or mgi_id is required",
            }

        if mgi_id:
            query = f'mgi_accession_id:"{mgi_id}"'
        else:
            query = f'marker_symbol:"{gene_symbol}"'

        fields = (
            "mgi_accession_id,marker_symbol,marker_name,marker_synonym,"
            "marker_type,human_gene_symbol,status,imits_phenotype_started,"
            "imits_phenotype_complete,imits_phenotype_status,"
            "mouse_production_status,assignment_status,"
            "allele_name,es_cell_status,mouse_status,phenotype_status,"
            "production_centre,phenotyping_centre,p_value,mp_id,mp_term,"
            "mp_term_synonym,top_level_mp_id,top_level_mp_term,"
            "hp_id,hp_term,disease_id,disease_term,disease_source,"
            "human_curated,mouse_curated,mgi_predicted,impc_predicted,"
            "has_qc,legacy_phenotype_status,phenotyping_data_available,"
            # The 'gene' core carries the phenotype-system summary under
            # significant_top_level_mp_terms / not_significant_top_level_mp_terms,
            # NOT under top_level_mp_term/mp_term (which it does not send at
            # all). Requesting only the old names returned an empty
            # top_level_mp_terms on every call -- Nxn (MGI:109331) has
            # significant vision/eye, muscle and nervous-system phenotypes in
            # the core while top_level_mp_terms read [].
            "significant_top_level_mp_terms,not_significant_top_level_mp_terms"
        )

        result = self._solr_query(core="gene", query=query, rows=5, fields=fields)

        if result["status"] != "success":
            return result

        docs = result["response"].get("docs", [])
        num_found = result["response"].get("numFound", 0)

        if num_found == 0 and not mgi_id:
            gene, error = self._mouse_gene(gene_symbol)
            if error:
                return error
            gene = gene or {}
            if gene.get("marker_symbol") not in (None, gene_symbol):
                found, found_id = gene["marker_symbol"], gene["mgi_accession_id"]
                summary = self._get_gene_summary({"mgi_id": found_id})
                summary["matched_gene"] = f"{gene_symbol} -> mouse {found} ({found_id})"
                return summary

        if num_found == 0:
            return {
                "status": "success",
                "data": None,
                "message": f"Gene not found in IMPC: {gene_symbol or mgi_id}. "
                "The gene may not yet be phenotyped by IMPC.",
            }

        gene_data = docs[0]

        # The phenotype-system summary the 'gene' core actually carries. These
        # replace the always-empty top_level_mp_term read: significant lists the
        # top-level MP systems in which the knockout has a significant call,
        # not_significant the systems tested without one.
        significant_systems = gene_data.get("significant_top_level_mp_terms") or []
        not_significant_systems = (
            gene_data.get("not_significant_top_level_mp_terms") or []
        )

        # The 'gene' core's phenotype-summary fields (imits_phenotype_complete,
        # mp_id, ...) are inconsistently populated -- confirmed live that App
        # (MGI:88059) has none of them set here despite having 9 real
        # significant phenotype calls in the 'genotype-phenotype' core. A
        # cheap rows=0 existence check against that core catches what the
        # 'gene' core's summary fields silently miss.
        resolved_mgi_id = gene_data.get("mgi_accession_id") or mgi_id
        has_real_phenotype_calls = False
        if resolved_mgi_id:
            gp_check = self._solr_query(
                core="genotype-phenotype",
                query=f'marker_accession_id:"{resolved_mgi_id}"',
                rows=0,
            )
            has_real_phenotype_calls = (
                gp_check.get("status") == "success"
                and gp_check["response"].get("numFound", 0) > 0
            )

        return {
            "status": "success",
            "data": {
                "mgi_id": gene_data.get("mgi_accession_id"),
                "symbol": gene_data.get("marker_symbol"),
                "name": gene_data.get("marker_name"),
                "synonyms": gene_data.get("marker_synonym", []),
                "human_ortholog": gene_data.get("human_gene_symbol", []),
                "marker_type": gene_data.get("marker_type"),
                # The 'gene' core has no latest_* variants of these; the four
                # keys below are the ones it actually carries. Measured over
                # 300 genes: phenotype_status / phenotyping_centre /
                # production_centre are set on 140, mouse_production_status on
                # 151 and assignment_status on 208 -- including 57 genes that
                # have an assignment but no mouse-production state yet.
                "phenotype_status": gene_data.get("phenotype_status"),
                "production_status": gene_data.get("mouse_production_status")
                or gene_data.get("assignment_status"),
                "phenotyping_centre": gene_data.get("phenotyping_centre"),
                "production_centre": gene_data.get("production_centre"),
                "has_phenotype_data": has_real_phenotype_calls
                or gene_data.get("imits_phenotype_complete") == "1"
                or bool(significant_systems)
                or bool(gene_data.get("mp_id")),
                # The alleles IMPC phenotyped. A gene summary that reports a
                # phenotype status and not which allele produced it cannot be
                # ordered from, and the query asked for the names already --
                # 147 of them on one response.
                "allele_names": gene_data.get("allele_name", []),
                "es_cell_status": gene_data.get("es_cell_status"),
                "mouse_status": gene_data.get("mouse_status"),
                "assignment_status": gene_data.get("assignment_status"),
                # The top-level MP phenotype systems the 'gene' core carries.
                # top_level_mp_terms mirrors significant_top_level_mp_terms (the
                # systems with a significant call) so existing callers keep a
                # populated field; the significant / not_significant lists are
                # surfaced explicitly beside it.
                "top_level_mp_terms": significant_systems
                or gene_data.get("top_level_mp_term", []),
                "significant_top_level_mp_terms": significant_systems,
                "not_significant_top_level_mp_terms": not_significant_systems,
                # Per-term MP/HP annotations and disease associations are not in
                # the 'gene' core (it answers only the system-level summary
                # above); these read the core's keys for forward-compatibility
                # and are empty today. Use IMPC_get_phenotypes_by_gene for the
                # per-term MP calls and IMPC_get_gene_phenotype_hits for stats.
                "mp_terms": gene_data.get("mp_term", []),
                "mp_ids": gene_data.get("mp_id", []),
                "hp_terms": gene_data.get("hp_term", []),
                "disease_associations": [
                    {"disease_id": did, "disease_term": dt}
                    for did, dt in zip(
                        gene_data.get("disease_id", []),
                        gene_data.get("disease_term", []),
                    )
                ]
                if gene_data.get("disease_id")
                else [],
                "phenotype_detail_tool": "IMPC_get_phenotypes_by_gene",
            },
            "source": "IMPC (International Mouse Phenotyping Consortium)",
        }

    def _get_phenotypes_by_gene(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get all phenotype annotations for a gene from IMPC knockout mice.

        Queries the 'genotype-phenotype' core for significant phenotype calls.
        """
        gene_symbol = arguments.get("gene_symbol", "")
        mgi_id = arguments.get("mgi_id", "")
        rows, offset, pagination_error = self._pagination(arguments, 100, 500)
        if pagination_error is not None:
            return pagination_error

        if not gene_symbol and not mgi_id:
            return {
                "status": "error",
                "error": "Either gene_symbol or mgi_id is required",
            }

        if mgi_id:
            query = f'marker_accession_id:"{mgi_id}"'
        else:
            query = f'marker_symbol:"{gene_symbol}"'

        fields = (
            "marker_symbol,marker_accession_id,allele_symbol,allele_accession_id,"
            "mp_term_id,mp_term_name,top_level_mp_term_id,top_level_mp_term_name,"
            "zygosity,sex,life_stage_name,parameter_name,procedure_name,"
            "pipeline_name,phenotyping_center,p_value,effect_size,"
            "statistical_method,resource_name"
        )

        result = self._solr_query(
            core="genotype-phenotype",
            query=query,
            rows=rows,
            start=offset,
            fields=fields,
        )

        if result["status"] != "success":
            return result

        docs = result["response"].get("docs", [])
        num_found = result["response"].get("numFound", 0)

        # Organize phenotypes by MP term to deduplicate
        phenotype_map = {}
        for doc in docs:
            mp_id = doc.get("mp_term_id")
            if mp_id and mp_id not in phenotype_map:
                phenotype_map[mp_id] = {
                    "mp_term_id": mp_id,
                    "mp_term_name": doc.get("mp_term_name"),
                    "top_level_mp_term_id": doc.get("top_level_mp_term_id"),
                    "top_level_mp_term_name": doc.get("top_level_mp_term_name"),
                    "zygosity": doc.get("zygosity"),
                    "sex": doc.get("sex"),
                    "life_stage": doc.get("life_stage_name"),
                    "procedure": doc.get("procedure_name"),
                    "parameter": doc.get("parameter_name"),
                    "p_value": doc.get("p_value"),
                    "effect_size": doc.get("effect_size"),
                    "phenotyping_center": doc.get("phenotyping_center"),
                    "allele_symbol": doc.get("allele_symbol"),
                    # HOW the call was made. A phenotype hit is a statistical
                    # result: which pipeline ran it, which test produced the
                    # p-value, and which IMPC data release it comes from. The
                    # query asked for all three and the row dropped them.
                    "statistical_method": doc.get("statistical_method"),
                    "pipeline_name": doc.get("pipeline_name"),
                    "resource_name": doc.get("resource_name"),
                    # And which allele, by accession -- a symbol is not a key.
                    "allele_accession_id": doc.get("allele_accession_id"),
                    "marker_accession_id": doc.get("marker_accession_id"),
                }

        phenotypes = list(phenotype_map.values())

        # Group by top-level MP term for summary
        top_level_groups = {}
        for p in phenotypes:
            top_names = p.get("top_level_mp_term_name") or ["Uncategorized"]
            if isinstance(top_names, str):
                top_names = [top_names]
            for tname in top_names:
                if tname not in top_level_groups:
                    top_level_groups[tname] = []
                top_level_groups[tname].append(p["mp_term_name"])

        page_fields = self._page_fields(num_found, len(docs), rows, offset)
        answer = {
            "status": "success",
            "data": {
                "gene_symbol": gene_symbol
                or (docs[0].get("marker_symbol", "") if docs else ""),
                "mgi_id": mgi_id
                or (docs[0].get("marker_accession_id", "") if docs else ""),
                "total_phenotype_calls": num_found,
                "phenotype_calls_returned": len(docs),
                "unique_phenotypes": len(phenotypes),
                "unique_phenotypes_scope": "current_page_only",
                "phenotypes": phenotypes,
                "phenotype_summary_by_system": {
                    system: terms for system, terms in sorted(top_level_groups.items())
                },
                **page_fields,
            },
            "source": "IMPC genotype-phenotype associations",
        }
        if num_found == 0 and not mgi_id:
            return self._explain_no_results(
                arguments, self._get_phenotypes_by_gene, answer
            )
        return answer

    def _search_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search IMPC for genes matching a query string.

        Useful for finding MGI IDs from gene symbols or partial names.
        """
        query_str = arguments.get("query", "")
        rows, offset, pagination_error = self._pagination(arguments, 20, 100)
        if pagination_error is not None:
            return pagination_error

        if not query_str:
            return {"status": "error", "error": "query parameter is required"}

        # Search across multiple fields. Without an exact-match boost, Solr's
        # default relevance scoring can rank an exact gene-symbol match well
        # below unrelated fuzzy/substring matches (confirmed live: querying
        # "App" put the exact match 12th out of 20) -- boost it to the front.
        query = (
            f'marker_symbol:"{query_str}"^100 OR '
            f"marker_symbol:{query_str}* OR "
            f"marker_name:*{query_str}* OR "
            f"marker_synonym:*{query_str}* OR "
            f'mgi_accession_id:"{query_str}"'
        )

        fields = (
            "mgi_accession_id,marker_symbol,marker_name,marker_synonym,"
            "marker_type,human_gene_symbol,phenotype_status,"
            "mouse_production_status,assignment_status"
        )

        result = self._solr_query(
            core="gene", query=query, rows=rows, start=offset, fields=fields
        )

        if result["status"] != "success":
            return result

        docs = result["response"].get("docs", [])
        num_found = result["response"].get("numFound", 0)

        genes = []
        for doc in docs:
            genes.append(
                {
                    "mgi_id": doc.get("mgi_accession_id"),
                    "symbol": doc.get("marker_symbol"),
                    "name": doc.get("marker_name"),
                    "synonyms": doc.get("marker_synonym", []),
                    "human_ortholog": doc.get("human_gene_symbol", []),
                    # Same two keys as the gene summary above; the 'gene'
                    # core has no latest_* variants of either.
                    "phenotype_status": doc.get("phenotype_status"),
                    "production_status": doc.get("mouse_production_status")
                    or doc.get("assignment_status"),
                    # `production_status` falls back from one of these to the
                    # other, so neither was visible on its own: a gene with an
                    # assignment but no mouse yet reads the same as one in
                    # production. And `marker_type` separates a protein-coding
                    # gene from a pseudogene, which a phenotyping search
                    # should not hide.
                    "assignment_status": doc.get("assignment_status"),
                    "mouse_production_status": doc.get("mouse_production_status"),
                    "marker_type": doc.get("marker_type"),
                }
            )

        page_fields = self._page_fields(num_found, len(docs), rows, offset)
        return {
            "status": "success",
            "data": {
                "query": query_str,
                "genes": genes,
                "count": len(genes),
                "total_found": num_found,
                **page_fields,
            },
            "source": "IMPC gene search",
        }

    def _get_gene_phenotype_hits(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get statistical results for a gene including p-values and effect sizes.

        Queries the 'statistical-result' core for detailed phenotyping statistics.
        """
        gene_symbol = arguments.get("gene_symbol", "")
        mgi_id = arguments.get("mgi_id", "")
        rows, offset, pagination_error = self._pagination(arguments, 100, 500)
        if pagination_error is not None:
            return pagination_error
        significant_only = arguments.get("significant_only", True)

        if not gene_symbol and not mgi_id:
            return {
                "status": "error",
                "error": "Either gene_symbol or mgi_id is required",
            }

        if mgi_id:
            query = f'marker_accession_id:"{mgi_id}"'
        else:
            query = f'marker_symbol:"{gene_symbol}"'

        filter_query = None
        if significant_only:
            filter_query = "significant:true"

        fields = (
            "marker_symbol,marker_accession_id,allele_symbol,"
            "mp_term_id,mp_term_name,top_level_mp_term_id,top_level_mp_term_name,"
            "parameter_name,procedure_name,pipeline_name,"
            "zygosity,sex,phenotyping_center,"
            "p_value,effect_size,statistical_method,significant,"
            "female_ko_parameter_estimate,male_ko_parameter_estimate,"
            "female_percentage_change,male_percentage_change,"
            "classification_tag,life_stage_name,"
            # Requested because the rows now report them: the allele's own
            # accession and the IMPC data release the call comes from.
            "allele_accession_id,resource_name"
        )

        result = self._solr_query(
            core="statistical-result",
            query=query,
            rows=rows,
            start=offset,
            fields=fields,
            filter_query=filter_query,
        )

        if result["status"] != "success":
            return result

        docs = result["response"].get("docs", [])
        num_found = result["response"].get("numFound", 0)

        hits = []
        for doc in docs:
            hits.append(
                {
                    "parameter": doc.get("parameter_name"),
                    "procedure": doc.get("procedure_name"),
                    "mp_term_id": doc.get("mp_term_id"),
                    "mp_term_name": doc.get("mp_term_name"),
                    "top_level_mp_term": doc.get("top_level_mp_term_name"),
                    "p_value": doc.get("p_value"),
                    "effect_size": doc.get("effect_size"),
                    "significant": doc.get("significant"),
                    "zygosity": doc.get("zygosity"),
                    "sex": doc.get("sex"),
                    "life_stage": doc.get("life_stage_name"),
                    "statistical_method": doc.get("statistical_method"),
                    "classification_tag": doc.get("classification_tag"),
                    "female_ko_estimate": doc.get("female_ko_parameter_estimate"),
                    "male_ko_estimate": doc.get("male_ko_parameter_estimate"),
                    "phenotyping_center": doc.get("phenotyping_center"),
                    "allele_symbol": doc.get("allele_symbol"),
                    "pipeline_name": doc.get("pipeline_name"),
                    "marker_accession_id": doc.get("marker_accession_id"),
                    "allele_accession_id": doc.get("allele_accession_id"),
                    # The MP term's top-level id beside its name, which is
                    # what groups hits across genes.
                    "top_level_mp_term_id": doc.get("top_level_mp_term_id"),
                    "resource_name": doc.get("resource_name"),
                }
            )

        page_fields = self._page_fields(num_found, len(docs), rows, offset)
        answer = {
            "status": "success",
            "data": {
                "gene_symbol": gene_symbol
                or (docs[0].get("marker_symbol", "") if docs else ""),
                "total_results": num_found,
                "results_returned": len(hits),
                "significant_only": significant_only,
                "hits": hits,
                **page_fields,
            },
            "source": "IMPC statistical results",
        }
        if num_found == 0 and not mgi_id:
            return self._explain_no_results(
                arguments, self._get_gene_phenotype_hits, answer
            )
        return answer
