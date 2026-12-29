"""
PharmGKB API tool for ToolUniverse.

PharmGKB is a comprehensive resource that curates knowledge about the impact
of genetic variation on drug response for clinicians and researchers.

API Documentation: https://api.pharmgkb.org/v1/
"""

import re
import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .generic_drug_name import retry_with_generic_name
from .tool_registry import register_tool
from .http_utils import request_with_retry

# Base URL for PharmGKB/ClinPGx REST API
PHARMGKB_BASE_URL = "https://api.clinpgx.org/v1"

# The regulatory agencies whose drug labels PharmGKB/ClinPGx annotates. Measured
# on 2026-12-29: FDA 542 annotations, HCSC 403, EMA 342, PMDA 52.
LABEL_SOURCES = ("FDA", "EMA", "HCSC", "PMDA")

# The projection each entity search asks for. ClinPGx offers exactly three
# fixed views -- min, base and max -- and refuses a field list outright
# (`&fields=locations,relatedGenes` -> HTTP 400), so there is no way to ask for
# a few extra fields: a search either takes `base` or takes the whole `max`
# record.
#
# For a VARIANT, `base` is the wrong one. It carries no `locations` and no
# `relatedGenes`, so `PharmGKB_search_variants {"query":"rs1065852"}` came back
# as 334 bytes with no gene, no chromosome, no position, no assembly and no
# HGVS name -- while the tool's own description promised "associated gene info"
# and its return_schema declared `location` and `gene`. ClinPGx holds all of it
# under `max` (5,904 bytes for the same rsID): relatedGenes [CYP2D6], and
# `locations` on BOTH builds -- chr22:42,130,692 on GRCh38 and
# chr22:42,526,694 on GRCh37 -- each labelled with its own `assembly`. For a
# variant that is the answer, not an extra: a position without its build is not
# a position.
#
# Scoped to Variant on purpose. The Gene entity's `base` view already carries
# chr, chrStartPosB37, chrStartPosB38, chrStopPosB37/38 and buildVersion
# (confirmed live for CYP2D6), and a Chemical needs no coordinates at all, so
# widening those would multiply the payload for nothing. Variant `max` records
# measured 3.8-5.9 KB each (rs1065852, rs1799853, rs9923231, rs4149056).
_SEARCH_VIEWS = {"Variant": "max"}
_DEFAULT_SEARCH_VIEW = "base"

# What kind of HGVS name a string is, read off the RefSeq accession prefix.
# PharmGKB's own `altHgvs` keys cannot be used for this: on rs1065852 its "c"
# key holds the GENOMIC name NC_000022.11:g.42130692G>A and its "g" key holds
# the RefSeqGene name NG_008376.4:g.5119C>T, i.e. the labels are swapped
# relative to HGVS's own meaning of c. and g. The accession prefix is RefSeq's
# convention and does not move.
_HGVS_KINDS = (
    ("NC_", "genomic"),
    ("NG_", "refseqgene"),
    ("NM_", "transcript"),
    ("NP_", "protein"),
)

# PharmGKB's `begin`/`end` are 1-based. Established from the records
# themselves rather than from documentation: `begin` equals the position in the
# location's own HGVS name on every variant and every build checked --
# rs1065852 GRCh38 begin 42130692 == NC_000022.11:g.42130692G>A and GRCh37
# begin 42526694 == NC_000022.10:g.42526694G>A; rs1799853 GRCh38 94942290 ==
# NC_000010.11:g.94942290C>T and GRCh37 96702047 == NC_000010.10:g.96702047C>T;
# rs9923231 likewise on both.
_PHARMGKB_COORDINATE_SYSTEM = (
    "1-based, both endpoints inclusive: `begin` is the same position as the "
    "one in this row's HGVS name."
)


def _hgvs_by_kind(record: Dict[str, Any]) -> Dict[str, list]:
    """Group a variant's HGVS synonyms by what they name.

    `altNames.synonym` carries the genomic, transcript and protein spellings of
    the same variant on both builds -- for rs1065852, NC_000022.10:g.42526694G>A
    (GRCh37), NC_000022.11:g.42130692G>A (GRCh38), NM_000106.5:c.100C>T and
    NP_000097.3:p.Pro34Ser. The band's rule that an rsID, an HGVS string and a
    VCF tuple must resolve to the same variant is unanswerable without them,
    and `base` carries none.

    The reference-allele spellings ("...G=") are dropped: they name the
    reference, not the variant that was asked about.
    """
    grouped: Dict[str, list] = {}
    for name in (record.get("altNames") or {}).get("synonym") or []:
        text = str(name)
        if text.endswith("="):
            continue
        for prefix, kind in _HGVS_KINDS:
            if text.startswith(prefix):
                grouped.setdefault(kind, []).append(text)
                break
    return grouped


def _variant_coordinates(record: Dict[str, Any]) -> tuple[list, list]:
    """``(positions on a genome build, positions on another sequence)``.

    Every row names the build its numbers are in, because PharmGKB holds the
    same variant at two different positions and nothing in the old answer said
    which one a number was. Rows are merged across PharmGKB's duplicate
    `locations` entries -- the same position arrives separately from dbSNP,
    PharmVar and the ClinPGx haplotype builder -- keeping the UNION of the
    alternate alleles, never one of them: rs1065852's dbSNP row lists both A
    and C at chr22:42,130,692, and a different alternate allele is a different
    variant.

    Locations with no `assembly` (NG_008376.3, NT_187682.1, NW_...) are
    RefSeqGene and contig coordinates -- real positions, but not on a genome
    build -- so they are returned separately instead of being passed off as
    one. rs1065852 has three of them.
    """
    merged: Dict[tuple, Dict[str, Any]] = {}
    other: Dict[tuple, Dict[str, Any]] = {}
    for loc in record.get("locations") or []:
        if not isinstance(loc, dict):
            continue
        sequence = loc.get("sequence") or {}
        accession = sequence.get("resourceId")
        assembly = loc.get("assembly")
        key = (assembly, accession, loc.get("begin"), loc.get("end"))
        bucket = merged if assembly else other
        row = bucket.get(key)
        if row is None:
            row = {
                "assembly": assembly,
                # "[GRCh38]chr22" -> "chr22"; PharmGKB puts the build in front
                # of the chromosome name, which is already in `assembly`.
                "chromosome": re.sub(
                    r"^\[[^\]]*\]", "", str(sequence.get("name") or "")
                )
                or None,
                "reference_sequence": accession,
                "begin": loc.get("begin"),
                "end": loc.get("end"),
                "coordinate_system": _PHARMGKB_COORDINATE_SYSTEM,
                "reference_allele": loc.get("referenceAllele"),
                "variant_alleles": [],
                "variant_hgvs": [],
                "sources": [],
            }
            bucket[key] = row
        for allele in loc.get("variantAlleles") or []:
            if allele not in row["variant_alleles"]:
                row["variant_alleles"].append(allele)
        for name in loc.get("variantHgvs") or []:
            if name not in row["variant_hgvs"]:
                row["variant_hgvs"].append(name)
        source = loc.get("source")
        if source and source not in row["sources"]:
            row["sources"].append(source)
    return list(merged.values()), list(other.values())


def _summarize_variant(record: Dict[str, Any]) -> Dict[str, Any]:
    """Add the gene, the per-build coordinates and the HGVS names to a record.

    PharmGKB's own keys (`relatedGenes`, `locations`, `altNames`,
    `crossReferences`) are left exactly as the service sent them; this is a
    digest beside them, because the raw form takes five near-duplicate
    `locations` rows and a 36-entry synonym list to answer "where is it, on
    which build, in which gene".
    """
    genes = [
        {
            "symbol": gene.get("symbol"),
            "pharmgkb_id": gene.get("id"),
            "name": gene.get("name"),
        }
        for gene in record.get("relatedGenes") or []
        if isinstance(gene, dict)
    ]
    assemblies, other_sequences = _variant_coordinates(record)
    summary: Dict[str, Any] = {
        # Plural because PharmGKB really does relate one variant to several
        # genes: rs9923231 (the warfarin dosing variant) is related to BCKDK,
        # PRSS53 and VKORC1, so a singular `gene` would have to pick one.
        "genes": genes,
        "genome_coordinates": assemblies,
        "hgvs_names": _hgvs_by_kind(record),
    }
    if other_sequences:
        summary["non_assembly_coordinates"] = other_sequences
    if assemblies:
        summary["assemblies_reported"] = sorted(
            {str(row["assembly"]) for row in assemblies}
        )
    return {**record, **summary}


@register_tool("PharmGKBTool")
class PharmGKBTool(BaseTool):
    """
    Tool for querying PharmGKB REST API.

    PharmGKB provides pharmacogenomics data:

    - Drug-gene-variant clinical annotations
    - CPIC dosing guidelines
    - Drug and gene details
    - Pharmacogenetic pathways

    No authentication required for most endpoints.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get("operation", "search_drugs")
        self.session = requests.Session()

    @retry_with_generic_name
    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the PharmGKB API call."""
        operation = self.operation

        if operation == "search_drugs":
            return self._search_entity("Chemical", arguments)
        elif operation == "drug_details":
            return self._get_entity_details("Chemical", arguments)
        elif operation == "search_genes":
            return self._search_entity("Gene", arguments)
        elif operation == "gene_details":
            return self._get_entity_details("Gene", arguments)
        elif operation == "clinical_annotations":
            return self._get_clinical_annotations(arguments)
        elif operation == "search_variants":
            return self._search_entity("Variant", arguments)
        elif operation == "dosing_guidelines":
            return self._get_dosing_guidelines(arguments)
        elif operation == "drug_label_annotations":
            return self._get_drug_label_annotations(arguments)
        elif operation == "pathway":
            return self._get_pathway(arguments)
        elif operation == "variant_annotations":
            return self._get_variant_annotations(arguments)
        else:
            return self._error(f"Unknown operation: {operation}")

    def _error(self, message: str) -> Dict[str, Any]:
        return {"status": "error", "error": message}

    def _request_json(
        self, url: str, params: Dict[str, Any]
    ) -> tuple[int, Dict[str, Any], str]:
        try:
            response = request_with_retry(
                self.session,
                "GET",
                url,
                params=params,
                timeout=self.timeout,
                max_attempts=4,
                backoff_seconds=0.75,
            )
        except requests.RequestException as e:
            return 0, {}, f"PharmGKB API request failed: {str(e)}"

        try:
            payload = response.json()
        except ValueError:
            payload = {}

        if response.status_code >= 400:
            detail = (
                payload.get("error")
                if isinstance(payload, dict)
                else response.text[:200]
            )
            return (
                response.status_code,
                payload,
                f"PharmGKB API error {response.status_code}: {detail}",
            )

        if not payload:
            return (
                response.status_code,
                payload,
                "PharmGKB API returned non-JSON or empty response",
            )

        return response.status_code, payload, ""

    def _search_entity(
        self, entity_type: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Search for drugs, genes, or variants."""
        query = (
            arguments.get("query")
            or arguments.get("drug_name")
            or arguments.get("name")
            or arguments.get("drug")
            or ""
        )
        if not query:
            return self._error("query parameter is required")

        params = {"view": _SEARCH_VIEWS.get(entity_type, _DEFAULT_SEARCH_VIEW)}
        if entity_type == "Gene":
            params["symbol"] = query
        else:
            params["name"] = query

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/{entity_type.lower()}",
            params,
        )
        if status_code == 404 and entity_type == "Variant":
            # Gene name passed to variant search — try gene lookup as fallback
            _, gene_resp, gene_err = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/gene",
                {"symbol": query, "view": "base"},
            )
            if not gene_err:
                gene_data = gene_resp.get("data", [])
                if gene_data:
                    gene_id = gene_data[0].get("id", "")
                    return {
                        "status": "success",
                        "data": [],
                        "note": (
                            f"'{query}' is a gene symbol, not a variant rsID. "
                            f"PharmGKB gene found: {gene_id}. "
                            f"Use PharmGKB_get_gene_details with gene_id='{gene_id}' "
                            f"for gene-level pharmacogenomics data, or search with an rsID "
                            f"(e.g., 'rs1065852') for a specific variant."
                        ),
                    }
            return {
                "status": "success",
                "data": [],
                "note": f"No variants found matching '{query}'. Use an rsID (e.g., 'rs1065852') to search for a specific variant.",
            }
        if status_code == 404:
            return {"status": "success", "data": []}

        if error:
            return self._error(error)

        results = api_response.get("data", api_response)
        if entity_type == "Variant" and isinstance(results, list):
            results = [
                _summarize_variant(r) if isinstance(r, dict) else r for r in results
            ]
        return {"status": "success", "data": results}

    def _get_entity_details(
        self, entity_type: str, arguments: Dict[str, Any]
    ) -> Dict[str, Any]:
        """Get details for a specific entity by PharmGKB ID."""
        # Handle both chemical_id and drug_id interchangeably
        if entity_type == "Chemical":
            entity_id = (
                arguments.get("chemical_id")
                or arguments.get("drug_id")
                or arguments.get("id")
            )
        else:
            entity_id = arguments.get(f"{entity_type.lower()}_id") or arguments.get(
                "id"
            )

        if not entity_id:
            return self._error(f"{entity_type.lower()}_id parameter is required")

        _, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/{entity_type.lower()}/{entity_id}",
            {"view": "base"},
        )
        if error:
            return self._error(error)

        result = api_response.get("data", api_response)
        return {"status": "success", "data": result}

    def _page(
        self,
        results: list,
        arguments: Dict[str, Any],
        default_limit: int = 50,
        max_limit: int = 500,
    ) -> tuple[list, Dict[str, Any]]:
        """Cut a list of records to one page and say what was cut.

        PharmGKB's list endpoints take no server-side paging -- a `limit`
        query parameter is answered with HTTP 400 "No such property: 'limit'"
        -- so the whole match set arrives in one response and the page is
        taken here.
        """
        try:
            limit = int(arguments.get("limit", default_limit))
        except (TypeError, ValueError):
            limit = default_limit
        limit = max(1, min(limit, max_limit))
        try:
            offset = max(0, int(arguments.get("offset", 0)))
        except (TypeError, ValueError):
            offset = 0

        total = len(results)
        page = results[offset : offset + limit]
        has_more = offset + len(page) < total
        return page, {
            "total_results": total,
            "returned": len(page),
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "next_offset": offset + len(page) if has_more else None,
        }

    @staticmethod
    def _gene_filter(gene_symbol: Any, gene_id: Any, prefix: str) -> tuple[str, str]:
        """Pick the filter property for a gene symbol or a PharmGKB accession.

        Both take the value verbatim: `<prefix>.symbol=CYP2C19` and
        `<prefix>.accessionId=PA124` each answer 200, so no symbol-to-PA
        lookup is needed before filtering.
        """
        if gene_id:
            return f"{prefix}.accessionId", str(gene_id)
        return f"{prefix}.symbol", str(gene_symbol)

    def _get_clinical_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get clinical annotations by annotation ID or by gene."""
        annotation_id = arguments.get("annotation_id")
        if annotation_id:
            _, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/clinicalAnnotation/{annotation_id}",
                {"view": "base"},
            )
            if error:
                return self._error(error)
            result = api_response.get("data", api_response)
            return {"status": "success", "data": result}

        gene_symbol = arguments.get("gene") or arguments.get("gene_symbol")
        gene_id = arguments.get("gene_id")

        if gene_symbol or gene_id:
            # A gene-only call is answerable. /data/summaryAnnotation filters
            # on location.genes.symbol (77 annotations for CYP2C19 on
            # 2026-12-28) and on location.genes.accessionId. What rejects a
            # gene filter is /data/clinicalAnnotation, whose list form has no
            # `relatedGenes` property -- an endpoint difference, not an API
            # limit. The ids this listing returns resolve on the
            # /data/clinicalAnnotation/<id> path above.
            param_key, param_value = self._gene_filter(
                gene_symbol, gene_id, "location.genes"
            )
            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/summaryAnnotation",
                {param_key: param_value, "view": "min"},
            )
            if self._is_no_results(status_code):
                return {
                    "status": "success",
                    "data": [],
                    "note": f"No clinical annotations found for {param_key}={param_value}.",
                }
            if error:
                return self._error(error)

            results = api_response.get("data", [])
            if not isinstance(results, list):
                results = [results]
            page, metadata = self._page(results, arguments)
            metadata["view"] = "min"
            # The projection is disclosed rather than discovered: `min` keeps
            # the fields a caller triages on and drops the annotation's prose.
            # The list is the measured difference between the two projections,
            # not a recollection: a key-by-key diff of
            # /data/summaryAnnotation?location.genes.symbol=CYP2C19 under `min`
            # (106 KB, 77 records) and under `base` (629 KB, same 77 records)
            # gives exactly these ten. Three of them -- overrideLevel,
            # conflictingVariantAnnotationIds and objCls -- were missing from
            # this list, so the disclosure named 7 of 10 and read as complete.
            metadata["omitted_fields"] = [
                "allelePhenotypes",
                "conflictingVariantAnnotationIds",
                "history",
                "objCls",
                "overrideLevel",
                "pediatric",
                "relatedAlleles",
                "relatedDiseases",
                "score",
                "scoreDetails",
            ]
            # conflictingVariantAnnotationIds is the one a clinical reader
            # cannot afford to be unaware of, so it is named rather than left
            # inside a list: it is the handle on evidence that CONTRADICTS the
            # annotation, and an annotation that has it reads, without it, as
            # an unopposed verdict. It is populated in practice -- 3 of CYP2D6's
            # 122 annotations carry one (PA166222341, PA166237901, PA166135140)
            # -- though none of CYP2C19's 77 do. Switching this listing to
            # `base` to carry it would sextuple the payload, so the pointer is
            # given instead.
            metadata["conflicting_annotations_note"] = (
                "This 'min' listing cannot show whether an annotation has "
                "conflicting evidence: `conflictingVariantAnnotationIds` is one "
                "of the omitted fields. Fetch an annotation with "
                "annotation_id=<id> before reporting its level of evidence as "
                "an undisputed verdict."
            )
            return {
                "status": "success",
                "data": page,
                "metadata": metadata,
                "note": (
                    f"Showing {metadata['returned']} of "
                    f"{metadata['total_results']} clinical annotations for "
                    f"{param_key}={param_value}, in PharmGKB's 'min' listing "
                    "view: each entry carries levelOfEvidence, location (with "
                    "its star alleles), relatedChemicals and types, and omits "
                    "the fields in metadata.omitted_fields. Call with "
                    "annotation_id=<id> for the full annotation"
                    + (
                        "; continue the listing with metadata.next_offset."
                        if metadata["has_more"]
                        else "."
                    )
                ),
            }

        return self._error(
            "annotation_id (e.g., '1447954390') or gene (e.g., 'CYP2C19') is required."
        )

    def _get_dosing_guidelines(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get CPIC/DPWG dosing guidelines."""
        guideline_id = arguments.get("guideline_id")
        if guideline_id:
            _, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/guideline/{guideline_id}",
                {"view": "base"},
            )
            if error:
                return self._error(error)
            result = api_response.get("data", api_response)
            return {"status": "success", "data": result}

        gene_symbol = arguments.get("gene") or arguments.get("gene_symbol")
        gene_id = arguments.get("gene_id")
        if gene_symbol or gene_id:
            # Gene-based lookup works on /data/guidelineAnnotation, which
            # filters on relatedGenes.symbol (37 annotations for CYP2C19 on
            # 2026-12-28, of which 12 are CPIC and 20 DPWG) and on
            # relatedGenes.accessionId. The HTTP 400 "No such property:
            # 'relatedGenes'" is from /data/guideline, the single-record
            # endpoint used above -- that endpoint, not the API.
            param_key, param_value = self._gene_filter(
                gene_symbol, gene_id, "relatedGenes"
            )
            params: Dict[str, Any] = {param_key: param_value}
            source = arguments.get("source")
            if source:
                params["source"] = str(source).strip()

            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/guidelineAnnotation",
                params,
            )
            if self._is_no_results(status_code):
                return {
                    "status": "success",
                    "data": [],
                    "note": f"No dosing guidelines found for {param_key}={param_value}"
                    + (f", source='{params['source']}'." if source else "."),
                }
            if error:
                return self._error(error)

            results = api_response.get("data", [])
            if not isinstance(results, list):
                results = [results]
            # A guideline annotation is a big record -- 15-28 KB each,
            # because textMarkdown carries the whole guideline text -- so the
            # default page is small. Nothing inside a record is trimmed: the
            # recommendation is what the caller asked for.
            page, metadata = self._page(
                results, arguments, default_limit=5, max_limit=50
            )
            metadata["source_filter"] = params.get("source")
            metadata["sources_available"] = sorted(
                {str(r.get("source")) for r in results if r.get("source")}
            )
            return {
                "status": "success",
                "data": page,
                "metadata": metadata,
                "note": (
                    f"Showing {metadata['returned']} of "
                    f"{metadata['total_results']} guideline annotations for "
                    f"{param_key}={param_value}"
                    + (f", source='{params['source']}'" if source else "")
                    + ". Each entry is the full annotation, including its "
                    "recommendation and textMarkdown"
                    + (
                        ". Continue with metadata.next_offset, or narrow with "
                        "source=CPIC / source=DPWG."
                        if metadata["has_more"]
                        else "."
                    )
                ),
            }

        return self._error(
            "guideline_id (e.g., 'PA166251465') or gene (e.g., 'CYP2C19') is required."
        )

    @staticmethod
    def _is_no_results(status_code: int) -> bool:
        """HTTP 404 from list endpoints means 'no matches', not a hard failure."""
        return status_code == 404

    def _get_drug_label_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get FDA/EMA/HCSC/PMDA drug-label PGx annotations.

        Two modes:

        - By ID: pass label_id (e.g., 'PA166114907') for a single full annotation.
        - By source: pass source (FDA/EMA/HCSC/PMDA, default FDA) to list
          available label annotations (id + name), capped by limit.
        """
        label_id = arguments.get("label_id") or arguments.get("id")
        if label_id:
            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/label/{label_id}",
                {"view": "base"},
            )
            if self._is_no_results(status_code):
                return {
                    "status": "success",
                    "data": [],
                    "note": f"No drug-label annotation found for id '{label_id}'.",
                }
            if error:
                return self._error(error)
            result = api_response.get("data", api_response)
            return {"status": "success", "data": result}

        # Fix-Round3-004: listing mode had no way to filter by drug —
        # a caller who wanted "the FDA label for imatinib" had to page
        # through up to 500 unlabeled {id, name} entries by hand. The API
        # call already returns the full, unpaginated listing (`total` was
        # already computed from one request), so filtering client-side by
        # a case-insensitive substring match on `name` (e.g. "Annotation of
        # FDA Label for imatinib and ABL1, BCR") is free — no extra request.
        drug_name = arguments.get("drug_name") or arguments.get("drug")

        asked_source = arguments.get("source")
        # A drug question is about the drug, not about one agency. Asking for
        # warfarin returned the 2 FDA annotations and reported total_results 2,
        # while PharmGKB also holds 2 HCSC ones; clopidogrel came back as 1 FDA
        # annotation with a PMDA one unmentioned. Without an explicit source a
        # drug_name listing now covers all four agencies, and the source the
        # answer covers is named in the metadata either way.
        source = str(asked_source or ("ALL" if drug_name else "FDA")).upper()
        if source not in LABEL_SOURCES and source != "ALL":
            return self._error(
                f"Invalid source '{source}'. Use one of: "
                f"{', '.join(LABEL_SOURCES)}, or ALL for every agency."
            )
        sources = list(LABEL_SOURCES) if source == "ALL" else [source]

        results: list = []
        per_source: Dict[str, Any] = {}
        for one in sources:
            status_code, api_response, error = self._request_json(
                f"{PHARMGKB_BASE_URL}/data/label",
                {"source": one, "view": "min"},
            )
            if self._is_no_results(status_code):
                per_source[one] = 0
                continue
            if error:
                # One agency failing must not pass the rest off as the whole
                # answer, so the whole call fails rather than under-reporting.
                return self._error(error)
            found = api_response.get("data", [])
            if not isinstance(found, list):
                found = [found]
            if drug_name:
                needle = str(drug_name).lower()
                found = [r for r in found if needle in str(r.get("name", "")).lower()]
            per_source[one] = len(found)
            results.extend(found)

        page, metadata = self._page(results, arguments)
        metadata["source"] = source
        metadata["sources_searched"] = sources
        metadata["matches_per_source"] = per_source
        total = metadata["total_results"]
        has_more = metadata["has_more"]
        out: Dict[str, Any] = {
            "status": "success",
            "data": page,
            "metadata": metadata,
        }
        if drug_name and total == 0:
            out["note"] = (
                f"No {source} drug-label annotations matched drug_name='{drug_name}'."
            )
        elif has_more:
            out["note"] = (
                f"Showing {len(page)} of {total} {source} drug-label annotations"
                + (f" matching drug_name='{drug_name}'" if drug_name else "")
                + ". Continue with metadata.next_offset or call with label_id=<id> for full details."
            )
        return out

    def _get_pathway(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get a pharmacogenomic pathway by PharmGKB pathway ID (e.g., PA145011113)."""
        pathway_id = arguments.get("pathway_id") or arguments.get("id")
        if not pathway_id:
            return self._error(
                "pathway_id is required (e.g., 'PA145011113' for Warfarin Pathway, "
                "Pharmacokinetics). Browse https://www.pharmgkb.org/pathways to find "
                "pathway IDs."
            )

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/pathway/{pathway_id}",
            {"view": "base"},
        )
        if self._is_no_results(status_code):
            return {
                "status": "success",
                "data": [],
                "note": f"No pathway found for id '{pathway_id}'.",
            }
        if error:
            return self._error(error)

        result = api_response.get("data", api_response)
        return {"status": "success", "data": result}

    def _get_variant_annotations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get variant-level literature annotations filtered by gene or chemical.

        Provide exactly one of:

        - gene_id: PharmGKB Gene Accession ID (e.g., 'PA126' for CYP2C9),
          queried via location.genes.accessionId.
        - chemical_id: PharmGKB Chemical ID (e.g., 'PA451906' for warfarin),
          queried via relatedChemicals.accessionId.
        """
        gene_id = arguments.get("gene_id") or arguments.get("gene_accession_id")
        chemical_id = (
            arguments.get("chemical_id")
            or arguments.get("drug_id")
            or arguments.get("chemical_accession_id")
        )

        if gene_id:
            param_key = "location.genes.accessionId"
            param_value = gene_id
        elif chemical_id:
            param_key = "relatedChemicals.accessionId"
            param_value = chemical_id
        else:
            return self._error(
                "gene_id (e.g., 'PA126' for CYP2C9) or chemical_id "
                "(e.g., 'PA451906' for warfarin) is required. Use "
                "PharmGKB_search_genes / PharmGKB_search_drugs to resolve a "
                "name to its PharmGKB Accession ID."
            )

        status_code, api_response, error = self._request_json(
            f"{PHARMGKB_BASE_URL}/data/variantAnnotation",
            {param_key: param_value, "view": "min"},
        )
        if self._is_no_results(status_code):
            return {
                "status": "success",
                "data": [],
                "note": f"No variant annotations found for {param_key}={param_value}.",
            }
        if error:
            return self._error(error)

        results = api_response.get("data", [])
        if not isinstance(results, list):
            results = [results]
        page, metadata = self._page(results, arguments)
        out: Dict[str, Any] = {
            "status": "success",
            "data": page,
            "metadata": metadata,
        }
        if metadata["has_more"]:
            out["note"] = (
                f"Showing {metadata['returned']} of {metadata['total_results']} "
                f"variant annotations for {param_key}={param_value}. "
                "Continue with metadata.next_offset."
            )
        return out
