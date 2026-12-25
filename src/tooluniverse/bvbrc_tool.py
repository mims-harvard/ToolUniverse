# bvbrc_tool.py
"""
BV-BRC (Bacterial and Viral Bioinformatics Resource Center) REST API tool for ToolUniverse.

BV-BRC (formerly PATRIC) is the primary NIAID-funded bioinformatics resource center
for bacterial and viral pathogen genomics. It provides access to genome assemblies,
antimicrobial resistance (AMR) data, genome features, and specialty genes across
hundreds of thousands of pathogen genomes.

API: https://www.bv-brc.org/api/
No authentication required. Free for academic/research use.
"""

import re

import requests
from typing import Dict, Any, Optional, List
from urllib.parse import quote
from .base_tool import BaseTool
from .tool_registry import register_tool

BVBRC_BASE_URL = "https://www.bv-brc.org/api"


# A value of these characters only is read as written; anything else -- a
# space, a slash, a comma -- has to be quoted.
_PLAIN_VALUE = re.compile(r"^[A-Za-z0-9._:*-]+$")


def _eq(field: str, value: Any) -> str:
    """An RQL equality test whose value may contain a space, slash or comma.

    BV-BRC's RQL parses the characters a drug or category name contains:
    eq(antibiotic,trimethoprim/sulfamethoxazole) matched 0 of its 505,818
    records, eq(superclass,STRESS*RESPONSE,*DEFENSE,*VIRULENCE) -- the tool's
    own documented option -- 0 of 126 million, and inside and(...) a value with
    a space fails too: taxon_id 11320 with epitope_type "Linear peptide"
    matched 0 of 7,988. In quotes the same values match. The quotes must reach
    the service percent-encoded.
    """
    text = str(value)
    if text.startswith('"') and text.endswith('"'):
        return f"eq({field},{text})"
    if "," in text:
        # A comma ends the argument, and quoting a comma value is refused
        # ("Query rejected by the search backend"), so the only form BV-BRC
        # accepts for "STRESS RESPONSE, DEFENSE, VIRULENCE" is its first word
        # with a wildcard. Callers are told, in filter_note.
        head = text.replace(",", " ").split()[0]
        return f"eq({field},{quote(head, safe='')}*)"
    if _PLAIN_VALUE.match(text):
        # Quoting is not free: eq(taxon_id,"1773") matches nothing, so a value
        # RQL reads as written is sent as written.
        return f"eq({field},{text})"
    return f"eq({field},%22{quote(text, safe='')}%22)"


@register_tool("BVBRCTool")
class BVBRCTool(BaseTool):
    """
    Tool for querying the BV-BRC pathogen genomics database.

    BV-BRC provides comprehensive pathogen genome data including genome metadata,
    antimicrobial resistance phenotypes, and annotated genome features. Covers
    bacteria and viruses with rich AMR surveillance data.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.data_type = fields.get("data_type", "genome")
        self.action = fields.get("action", "search")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the BV-BRC API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"BV-BRC API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to BV-BRC API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"BV-BRC API HTTP error: {e.response.status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying BV-BRC: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate query method."""
        if self.data_type == "genome" and self.action == "get":
            return self._get_genome(arguments)
        elif self.data_type == "genome" and self.action == "search":
            return self._search_genomes(arguments)
        elif self.data_type == "genome_amr":
            return self._search_amr(arguments)
        elif self.data_type == "genome_feature":
            return self._search_features(arguments)
        elif self.data_type == "epitope":
            return self._search_epitopes(arguments)
        elif self.data_type == "surveillance":
            return self._search_surveillance(arguments)
        elif self.data_type == "sp_gene":
            return self._search_specialty_genes(arguments)
        elif self.data_type == "protein_structure" and self.action == "get":
            return self._get_protein_structure(arguments)
        elif self.data_type == "protein_structure" and self.action == "search":
            return self._search_protein_structures(arguments)
        elif self.data_type == "taxonomy" and self.action == "get":
            return self._get_taxonomy(arguments)
        elif self.data_type == "taxonomy" and self.action == "search":
            return self._search_taxonomy(arguments)
        elif self.data_type == "pathway":
            return self._search_pathways(arguments)
        elif self.data_type == "subsystem":
            return self._search_subsystems(arguments)
        else:
            return {
                "status": "error",
                "error": f"Unknown data_type/action: {self.data_type}/{self.action}",
            }

    def _build_query_string(
        self,
        conditions: List[str],
        limit: int = 25,
        offset: int = 0,
        select_fields: Optional[List[str]] = None,
    ) -> str:
        """Build BV-BRC SOLR-like query string."""
        parts = []
        if len(conditions) == 1:
            parts.append(conditions[0])
        elif len(conditions) > 1:
            parts.append(f"and({','.join(conditions)})")

        # BV-BRC RQL uses limit(COUNT,START), where START is the zero-based
        # offset.  Always include START so callers can retrieve every page.
        parts.append(f"limit({limit},{offset})")

        if select_fields:
            parts.append(f"select({','.join(select_fields)})")

        return "&".join(parts)

    @staticmethod
    def _parse_content_range_total(header: Any) -> Optional[int]:
        """Extract the upstream match count from a ``Content-Range`` header.

        BV-BRC answers list queries with a header shaped like
        ``items 0-9/2431``, where the value after the slash is the number of
        records matching the query upstream -- independent of how many rows
        the current page returned.

        Returns ``None`` whenever the total cannot be determined (header
        absent, malformed, or reporting an unknown total as ``*``). This
        never raises: an unparseable header simply means "total unknown".
        """
        if not isinstance(header, str):
            return None
        try:
            total_part = header.rsplit("/", 1)[-1].strip()
            if not total_part or total_part == "*":
                return None
            total = int(total_part)
        except (ValueError, TypeError):
            return None
        return total if total >= 0 else None

    def _make_request_with_total(self, endpoint: str, query: str) -> Any:
        """Make a request to BV-BRC API, returning ``(payload, upstream_total)``.

        ``upstream_total`` is the number of records matching the query on the
        server (from the ``Content-Range`` header), or ``None`` when BV-BRC
        did not report one.
        """
        url = f"{BVBRC_BASE_URL}/{endpoint}/?{query}"
        headers = {"Accept": "application/json"}
        response = requests.get(url, headers=headers, timeout=self.timeout)
        response.raise_for_status()

        response_headers = getattr(response, "headers", None)
        try:
            content_range = response_headers.get(
                "Content-Range"
            ) or response_headers.get("X-Content-Range")
        except (AttributeError, TypeError):
            content_range = None

        return response.json(), self._parse_content_range_total(content_range)

    def _make_request(self, endpoint: str, query: str) -> Any:
        """Make a request to BV-BRC API and return the decoded payload."""
        data, _ = self._make_request_with_total(endpoint, query)
        return data

    def _search_metadata(
        self,
        results: List[Any],
        limit: int,
        upstream_total: Optional[int],
        offset: int = 0,
        **query_fields: Any,
    ) -> Dict[str, Any]:
        """Build the metadata block shared by every BV-BRC search operation.

        Distinguishes the rows on this page (``returned_results``) from the
        number of records matching the query upstream (``total_results``), and
        states plainly when the response was truncated.  ``offset`` is the
        zero-based start of this page; ``next_offset`` is where the next page
        starts when more records remain.
        """
        returned = len(results)
        seen = offset + returned

        if isinstance(upstream_total, int) and upstream_total >= seen:
            total = upstream_total
            total_known = True
        else:
            total = seen
            total_known = False

        metadata: Dict[str, Any] = {
            "source": "BV-BRC",
            "returned_results": returned,
            "returned": returned,
            "total_results": total,
            "offset": offset,
            "limit": limit,
        }

        if not total_known:
            # Only worth saying when it is not true: otherwise total_results
            # means what its name says, and a constant description string on
            # every response is noise.
            metadata["total_results_note"] = (
                "BV-BRC did not report a total; this is the number of rows "
                "returned and may undercount the true number of matches"
            )

        if total_known and total > seen:
            metadata["truncated"] = True
            metadata["truncation_note"] = (
                f"Showing {returned} of {total} matching records. "
                f"Raise 'limit' (maximum 100) or pass offset={seen} "
                f"to retrieve more."
            )
        elif not total_known and returned >= limit:
            metadata["truncated"] = True
            metadata["truncation_note"] = (
                f"BV-BRC did not report a total and this page is full at the "
                f"requested limit of {limit}, so more matching records may exist. "
                f"Raise 'limit' (maximum 100) or pass offset={seen} "
                f"to retrieve more."
            )
        else:
            metadata["truncated"] = False

        metadata["has_more"] = metadata["truncated"]
        metadata["next_offset"] = seen if metadata["truncated"] else None
        metadata.update(query_fields)
        return metadata

    def _get_genome(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a specific genome by ID."""
        genome_id = arguments.get("genome_id", "")
        if not genome_id:
            return {"status": "error", "error": "genome_id parameter is required"}

        # Do not use select(...): the genome collection currently exposes 80+
        # fields, including quality/assembly metrics (CheckM, N50, reference
        # status, accessions, and sequencing metadata).  Selecting a small
        # hand-written subset silently discarded most of the record.
        query = self._build_query_string(
            [_eq("genome_id", genome_id)],
            limit=1,
        )

        data = self._make_request("genome", query)

        if not data:
            return {
                "status": "success",
                "data": {},
                "metadata": {"source": "BV-BRC", "query_genome_id": genome_id},
            }

        record = dict(data[0] if isinstance(data, list) else data)
        metadata = {
            "source": "BV-BRC",
            "query_genome_id": genome_id,
            "related_data": {
                "amr": "Use BVBRC_search_amr with this genome_id.",
                "specialty_genes": (
                    "Use BVBRC_search_specialty_genes with this genome_id."
                ),
            },
        }

        include_related_default = (
            self.tool_config.get("parameter", {})
            .get("properties", {})
            .get("include_related", {})
            .get("default", False)
        )
        if arguments.get("include_related", include_related_default):
            related_limit = min(max(arguments.get("related_limit", 25), 1), 100)
            related_offset = max(arguments.get("related_offset", 0), 0)
            amr = self._search_amr(
                {
                    "genome_id": genome_id,
                    "limit": related_limit,
                    "offset": related_offset,
                }
            )
            specialty = self._search_specialty_genes(
                {
                    "genome_id": genome_id,
                    "limit": related_limit,
                    "offset": related_offset,
                }
            )
            record["related_records"] = {
                "amr": amr.get("data", []),
                "specialty_genes": specialty.get("data", []),
            }
            metadata["related_pagination"] = {
                "amr": amr.get("metadata", {}),
                "specialty_genes": specialty.get("metadata", {}),
            }

        return {
            "status": "success",
            "data": record,
            "metadata": metadata,
        }

    def _search_genomes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for genomes by keyword."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {"status": "error", "error": "keyword parameter is required"}

        limit = min(arguments.get("limit") or 10, 100)
        offset = max(arguments.get("offset") or 0, 0)

        conditions = [f"keyword({keyword})"]
        for argument, field in (
            ("genome_status", "genome_status"),
            ("genome_quality", "genome_quality"),
        ):
            value = arguments.get(argument)
            if value:
                conditions.append(_eq(field, value))

        numeric_filters = (
            ("min_checkm_completeness", "ge", "checkm_completeness"),
            ("max_checkm_contamination", "le", "checkm_contamination"),
        )
        for argument, operator, field in numeric_filters:
            value = arguments.get(argument)
            if value is not None:
                conditions.append(f"{operator}({field},{value})")

        for argument, operator, field in (
            ("collection_date_start", "ge", "collection_date"),
            ("collection_date_end", "le", "collection_date"),
        ):
            value = arguments.get(argument)
            if value:
                conditions.append(f"{operator}({field},{value})")

        select_fields = [
            "genome_id",
            "genome_name",
            "organism_name",
            "taxon_id",
            "genome_length",
            "gc_content",
            "genome_status",
            "genome_quality",
            "checkm_completeness",
            "checkm_contamination",
            "reference_genome",
            "host_name",
            "disease",
            "isolation_country",
            "collection_date",
            "assembly_accession",
        ]

        query = self._build_query_string(
            conditions,
            limit=limit,
            offset=offset,
            select_fields=select_fields,
        )

        data, upstream_total = self._make_request_with_total("genome", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query=keyword,
            ),
        }

    def _search_amr(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for antimicrobial resistance data."""
        conditions = []

        antibiotic = arguments.get("antibiotic")
        genome_id = arguments.get("genome_id")
        phenotype = arguments.get("resistant_phenotype")

        if antibiotic:
            conditions.append(_eq("antibiotic", antibiotic))
        if genome_id:
            conditions.append(_eq("genome_id", genome_id))
        if phenotype:
            conditions.append(_eq("resistant_phenotype", phenotype))

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of antibiotic, genome_id, or resistant_phenotype is required",
            }

        limit = min(arguments.get("limit") or 25, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "genome_id",
            "genome_name",
            "antibiotic",
            "resistant_phenotype",
            "measurement",
            "measurement_value",
            "measurement_unit",
            "laboratory_typing_method",
            "computational_method",
            # The breakpoint standard (CLSI/EUCAST) and its year decide how a
            # raw MIC maps to resistant/susceptible, so two labs can call the
            # same measurement differently; without them the phenotype cannot
            # be re-interpreted. pmid is the supporting publication -- the
            # citation behind the "evidence" the description promises.
            "testing_standard",
            "testing_standard_year",
            "pmid",
            "evidence",
            "taxon_id",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("genome_amr", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_antibiotic=antibiotic,
                query_genome_id=genome_id,
            ),
        }

    def _search_features(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for genome features (genes, CDS)."""
        conditions = [
            "eq(annotation,PATRIC)",
            "eq(feature_type,CDS)",
        ]

        gene = arguments.get("gene")
        product = arguments.get("product") or arguments.get("keyword")
        genome_id = arguments.get("genome_id")

        if gene:
            conditions.append(_eq("gene", gene))
        if product:
            conditions.append(f"keyword({product})")
        if genome_id:
            conditions.append(_eq("genome_id", genome_id))

        if not gene and not product and not genome_id:
            return {
                "status": "error",
                "error": "At least one of gene, product, keyword, or genome_id is required",
            }

        limit = min(arguments.get("limit") or 10, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "patric_id",
            "genome_name",
            "gene",
            "product",
            "feature_type",
            "aa_length",
            "accession",
            "start",
            "end",
            "strand",
            "genome_id",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("genome_feature", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_gene=gene,
                query_product=product,
            ),
        }

    def _search_epitopes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for pathogen epitopes (B-cell and T-cell)."""
        conditions = []

        taxon_id = arguments.get("taxon_id")
        protein_name = arguments.get("protein_name")
        epitope_type = arguments.get("epitope_type")
        organism = arguments.get("organism")

        if taxon_id:
            conditions.append(_eq("taxon_id", taxon_id))
        if protein_name:
            conditions.append(_eq("protein_name", protein_name))
        if epitope_type:
            conditions.append(_eq("epitope_type", epitope_type))
        if organism:
            conditions.append(f"keyword({organism})")

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of taxon_id, protein_name, epitope_type, or organism is required",
            }

        limit = min(arguments.get("limit") or 25, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "epitope_id",
            "epitope_type",
            "epitope_sequence",
            "organism",
            "protein_name",
            "start",
            "end",
            "bcell_assays",
            "tcell_assays",
            "mhc_allele",
            "taxon_id",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("epitope", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_taxon_id=taxon_id,
                query_protein_name=protein_name,
            ),
        }

    def _search_surveillance(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search influenza/pathogen surveillance data."""
        conditions = []

        subtype = arguments.get("subtype")
        geographic_group = arguments.get("geographic_group")
        host_group = arguments.get("host_group")
        collection_country = arguments.get("collection_country")

        if subtype:
            conditions.append(_eq("subtype", subtype))
        if geographic_group:
            conditions.append(_eq("geographic_group", geographic_group))
        if host_group:
            conditions.append(_eq("host_group", host_group))
        if collection_country:
            conditions.append(_eq("collection_country", collection_country))

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of subtype, geographic_group, host_group, or collection_country is required",
            }

        limit = min(arguments.get("limit") or 25, 100)
        offset = max(arguments.get("offset") or 0, 0)

        # Fix-11C-1: BV-BRC's surveillance collection commonly holds multiple
        # distinct records (e.g. separate lab submissions/panels) that share
        # identical sample_identifier/collection_date/subtype values. Without
        # a unique identifier in the response, these genuinely distinct
        # records looked like a duplication bug (same visible fields
        # repeated). Including sample_accession (human-readable submission
        # accession) and id (the record's unique key) lets callers tell
        # distinct records apart instead of appearing to be verbatim dupes.
        select_fields = [
            "sample_accession",
            "id",
            "sample_identifier",
            "collection_date",
            "geographic_group",
            "host_group",
            "host_species",
            "subtype",
            "collection_country",
            "pathogen_test_result",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("surveillance", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_subtype=subtype,
                query_geographic_group=geographic_group,
            ),
        }

    def _search_specialty_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for specialty genes (virulence factors, AMR genes, drug targets)."""
        conditions = []

        gene = arguments.get("gene")
        prop = arguments.get("property")
        source = arguments.get("source")
        taxon_id = arguments.get("taxon_id")
        genome_id = arguments.get("genome_id")

        if gene:
            conditions.append(_eq("gene", gene))
        if prop:
            # BV-BRC RQL requires wildcard for multi-word values in and() queries
            prop_val = prop.replace(" ", "*") if " " in prop else prop
            conditions.append(_eq("property", prop_val))
        if source:
            conditions.append(_eq("source", source))
        if taxon_id:
            conditions.append(_eq("taxon_id", taxon_id))
        if genome_id:
            conditions.append(_eq("genome_id", genome_id))

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of gene, property, source, taxon_id, or genome_id is required",
            }

        limit = min(arguments.get("limit") or 25, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "feature_id",
            "gene",
            "product",
            # `function` carries the full curated description (e.g. the
            # specific KPC/ADC allele family), which is usually richer and
            # more specific than the short `product` string.
            "function",
            "property",
            "source",
            "evidence",
            # A specialty gene is called by homology, and identity/e_value/
            # coverage are how good that call is -- a 100%-identity exact
            # match and a 40% distant homolog read the same without them.
            # `evidence` names only the method (BLAST/BLAT), not its quality.
            "identity",
            "e_value",
            "query_coverage",
            "subject_coverage",
            # `organism` is the organism of BV-BRC's *reference annotation
            # source*, not of the genome carrying the hit, and the two
            # routinely disagree -- sp_gene row genome_id=550.1655 reports
            # organism "Klebsiella pneumoniae" for a genome named
            # "Enterobacter cloacae strain 1-RC-17-04409-1" (and its own
            # taxon_id, 550, is E. cloacae). Selecting `organism` alone made
            # the tool answer "which species carries this resistance gene"
            # with the wrong species. `genome_name` is the carrying genome,
            # which is what that question means; the sibling
            # BVBRC_search_amr already selects it.
            "organism",
            "genome_name",
            "source_id",
            "taxon_id",
            "genome_id",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("sp_gene", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_gene=gene,
                query_property=prop,
                query_genome_id=genome_id,
            ),
        }

    def _get_protein_structure(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a specific protein structure by PDB ID."""
        pdb_id = arguments.get("pdb_id", "")
        if not pdb_id:
            return {"status": "error", "error": "pdb_id parameter is required"}

        url = f"{BVBRC_BASE_URL}/protein_structure/{pdb_id}"
        headers = {"Accept": "application/json"}
        response = requests.get(url, headers=headers, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        if not data:
            return {
                "status": "success",
                "data": {},
                "metadata": {"source": "BV-BRC", "query_pdb_id": pdb_id},
            }

        return {
            "status": "success",
            "data": data,
            "metadata": {"source": "BV-BRC", "query_pdb_id": pdb_id},
        }

    def _search_protein_structures(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for pathogen protein structures."""
        conditions = []

        taxon_id = arguments.get("taxon_id")
        gene = arguments.get("gene")
        method = arguments.get("method")

        if taxon_id:
            conditions.append(_eq("taxon_id", taxon_id))
        if gene:
            conditions.append(_eq("gene", gene))
        if method:
            conditions.append(_eq("method", method))

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of taxon_id, gene, or method is required",
            }

        limit = min(arguments.get("limit") or 10, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "pdb_id",
            "title",
            "organism_name",
            "gene",
            "method",
            "resolution",
            "release_date",
            "taxon_id",
            "pmid",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("protein_structure", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_taxon_id=taxon_id,
                query_gene=gene,
            ),
        }

    def _get_taxonomy(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get taxonomy details by taxon ID."""
        taxon_id = arguments.get("taxon_id", "")
        if not taxon_id:
            return {"status": "error", "error": "taxon_id parameter is required"}

        # /taxonomy/{id} is an NCBI-taxid lookup, so a species name reaches
        # BV-BRC as a nonexistent path and comes back as a bare "HTTP error:
        # 404" that says nothing about why. Reject the name here and name the
        # tool that turns it into an id.
        if not str(taxon_id).strip().isdigit():
            return {
                "status": "error",
                "error": (
                    f"taxon_id must be a numeric NCBI taxonomy ID (e.g. 573 for "
                    f"Klebsiella pneumoniae), but got '{taxon_id}'. To look a "
                    f"species up by name, call BVBRC_search_taxonomy with "
                    f"keyword='{taxon_id}' and use the taxon_id it returns."
                ),
            }

        url = f"{BVBRC_BASE_URL}/taxonomy/{taxon_id}"
        headers = {"Accept": "application/json"}
        response = requests.get(url, headers=headers, timeout=self.timeout)
        response.raise_for_status()
        data = response.json()

        if not data:
            return {
                "status": "success",
                "data": {},
                "metadata": {"source": "BV-BRC", "query_taxon_id": str(taxon_id)},
            }

        return {
            "status": "success",
            "data": data,
            "metadata": {"source": "BV-BRC", "query_taxon_id": str(taxon_id)},
        }

    def _search_taxonomy(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search pathogen taxonomy."""
        keyword = arguments.get("keyword", "")
        if not keyword:
            return {"status": "error", "error": "keyword parameter is required"}

        limit = min(arguments.get("limit") or 10, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "taxon_id",
            "taxon_name",
            "taxon_rank",
            "genomes",
            "lineage_names",
            "other_names",
        ]

        query = self._build_query_string(
            [f"keyword({keyword})"],
            limit=limit,
            offset=offset,
            select_fields=select_fields,
        )
        data, upstream_total = self._make_request_with_total("taxonomy", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query=keyword,
            ),
        }

    def _search_pathways(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for metabolic pathways in pathogen genomes."""
        conditions = []

        taxon_id = arguments.get("taxon_id")
        pathway_name = arguments.get("pathway_name")
        ec_number = arguments.get("ec_number")
        genome_id = arguments.get("genome_id")

        if taxon_id:
            conditions.append(_eq("taxon_id", taxon_id))
        if pathway_name:
            conditions.append(f"keyword({pathway_name})")
        if ec_number:
            conditions.append(_eq("ec_number", ec_number))
        if genome_id:
            conditions.append(_eq("genome_id", genome_id))

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of taxon_id, pathway_name, ec_number, or genome_id is required",
            }

        limit = min(arguments.get("limit") or 25, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "pathway_id",
            "pathway_name",
            "pathway_class",
            "genome_id",
            "genome_name",
            "ec_number",
            "ec_description",
            "taxon_id",
            # BV-BRC's pathway index has one row per gene/annotation-source
            # per pathway/EC pair (e.g. the same EC number annotated once
            # by RefSeq and once by PATRIC, or matched by multiple distinct
            # genes). Without these fields selected, those genuinely
            # distinct records collapse into what looks like exact
            # duplicate rows (confirmed live for M. tuberculosis
            # "Fatty acid metabolism": 10/10 rows identical without these
            # fields, vs. fadD15/fadD19/fadD35 etc. once selected).
            "gene",
            "feature_id",
            "product",
            "annotation",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("pathway", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_taxon_id=taxon_id,
                query_pathway_name=pathway_name,
            ),
        }

    def _search_subsystems(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for functional subsystems in pathogen genomes."""
        conditions = []

        taxon_id = arguments.get("taxon_id")
        superclass = arguments.get("superclass")
        subsystem_name = arguments.get("subsystem_name")
        role_name = arguments.get("role_name")
        genome_id = arguments.get("genome_id")

        if taxon_id:
            conditions.append(_eq("taxon_id", taxon_id))
        if superclass:
            # BV-BRC RQL requires wildcard for multi-word values in and() queries
            sc_val = superclass.replace(" ", "*") if " " in superclass else superclass
            conditions.append(_eq("superclass", sc_val))
        if subsystem_name:
            conditions.append(f"keyword({subsystem_name})")
        if role_name:
            conditions.append(f"keyword({role_name})")
        if genome_id:
            conditions.append(_eq("genome_id", genome_id))

        if not conditions:
            return {
                "status": "error",
                "error": "At least one of taxon_id, superclass, subsystem_name, role_name, or genome_id is required",
            }

        limit = min(arguments.get("limit") or 25, 100)
        offset = max(arguments.get("offset") or 0, 0)

        select_fields = [
            "subsystem_id",
            "subsystem_name",
            "superclass",
            "class",
            "subclass",
            "genome_name",
            "role_name",
            "taxon_id",
            "genome_id",
        ]

        query = self._build_query_string(
            conditions, limit=limit, offset=offset, select_fields=select_fields
        )
        data, upstream_total = self._make_request_with_total("subsystem", query)

        results = data if isinstance(data, list) else [data] if data else []
        return {
            "status": "success",
            "data": results,
            "metadata": self._search_metadata(
                results,
                limit,
                upstream_total,
                offset=offset,
                query_taxon_id=taxon_id,
                query_subsystem_name=subsystem_name,
                **(
                    {
                        "filter_note": (
                            f"BV-BRC cannot match the superclass "
                            f"'{superclass}' exactly, because a comma ends an "
                            f"argument of its query language; these rows are "
                            f"the ones whose superclass starts with "
                            f"'{str(superclass).replace(',', ' ').split()[0]}'."
                        )
                    }
                    if superclass and "," in str(superclass)
                    else {}
                ),
            ),
        }
