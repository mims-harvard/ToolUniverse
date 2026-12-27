# mgnify_expanded_tool.py
"""
MGnify Expanded REST API tool for ToolUniverse.

MGnify (formerly EBI Metagenomics) provides analysis and archiving of
metagenomics data. This expanded tool covers genomes, taxonomy, biomes,
and samples - complementing the existing study/analysis search tools.

API: https://www.ebi.ac.uk/metagenomics/api/v1
No authentication required. Free for academic/research use.
"""

import requests
from urllib.parse import quote
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

MGNIFY_BASE_URL = "https://www.ebi.ac.uk/metagenomics/api/v1"


@register_tool("MGnifyExpandedTool")
class MGnifyExpandedTool(BaseTool):
    """
    Expanded tool for querying MGnify metagenomics database.

    Covers genome catalog, taxonomic profiling, biome browsing,
    and sample metadata - extending existing study/analysis tools.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 60)
        self.endpoint_type = tool_config.get("fields", {}).get(
            "endpoint_type", "genome"
        )
        self.query_mode = tool_config.get("fields", {}).get("query_mode", "detail")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the MGnify API call."""
        try:
            return self._dispatch(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"MGnify API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to MGnify API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            status_code = e.response.status_code if e.response is not None else None
            query_id = (
                arguments.get("study_accession")
                or arguments.get("analysis_id")
                or arguments.get("genome_id")
                or arguments.get("sample_accession")
            )
            if status_code == 404:
                detail = f" for '{query_id}'" if query_id else ""
                return {
                    "status": "error",
                    "error": (
                        f"MGnify API returned 404 Not Found{detail}. Check that the "
                        "accession/ID is correct (e.g. a typo, or an ID from a "
                        "different record type)."
                    ),
                }
            return {
                "status": "error",
                "error": f"MGnify API HTTP error: {status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying MGnify: {str(e)}",
            }

    def _dispatch(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate endpoint based on config."""
        key = f"{self.endpoint_type}/{self.query_mode}"
        dispatch_map = {
            "genome/detail": self._genome_detail,
            "genome/search": self._genome_search,
            "biome/list": self._biome_list,
            "study/detail": self._study_detail,
            "analysis/taxonomy": self._analysis_taxonomy,
            "analysis/go_terms": self._analysis_go_terms,
            "analysis/interpro": self._analysis_interpro,
            "analysis/downloads": self._analysis_downloads,
            "sample/list": self._sample_list,
        }
        handler = dispatch_map.get(key)
        if handler is None:
            return {
                "status": "error",
                "error": f"Unknown endpoint_type/query_mode: {key}",
            }
        return handler(arguments)

    def _genome_detail(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed information about a MGnify genome."""
        genome_id = arguments.get("genome_id", "")
        if not genome_id:
            return {
                "status": "error",
                "error": "genome_id parameter is required (e.g., MGYG000000001)",
            }

        url = f"{MGNIFY_BASE_URL}/genomes/{genome_id}"
        response = requests.get(url, params={"format": "json"}, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        data = raw.get("data", {})
        attrs = data.get("attributes", {})

        # The single-genome record was thinner than a row of
        # MGnify_search_genomes over the same /genomes attributes: the search
        # handler (see _genome_search) already carried busco_completeness,
        # rna_5s, the NCBI cross-accession, the ENA study accession, the
        # create/update timestamps and num_genomes_total, and this detail
        # handler -- the tool whose record IS the genome -- dropped them.
        # Carry the full attribute set the /genomes/{id} record answers.
        result = {
            "genome_id": data.get("id"),
            "accession": attrs.get("accession"),
            "type": attrs.get("type"),
            "taxonomy": attrs.get("taxon-lineage"),
            "length": attrs.get("length"),
            "num_contigs": attrs.get("num-contigs"),
            "n50": attrs.get("n-50"),
            "gc_content": attrs.get("gc-content"),
            "completeness": attrs.get("completeness"),
            "contamination": attrs.get("contamination"),
            "busco_completeness": attrs.get("busco-completeness"),
            "num_proteins": attrs.get("num-proteins"),
            # MIMAG quality criteria: a "high-quality" MAG needs the 5S, 16S
            # and 23S rRNAs and at least 18 tRNAs. rna_5s completed the set;
            # the eukaryotic 5.8S/18S/28S and non-coding RNA counts round it out.
            "rna_5s": attrs.get("rna-5s"),
            "rna_16s": attrs.get("rna-16s"),
            "rna_23s": attrs.get("rna-23s"),
            "rna_5_8s": attrs.get("rna-5-8s"),
            "rna_18s": attrs.get("rna-18s"),
            "rna_28s": attrs.get("rna-28s"),
            "nc_rnas": attrs.get("nc-rnas"),
            "trnas": attrs.get("trnas"),
            "geographic_origin": attrs.get("geographic-origin"),
            "geographic_range": attrs.get("geographic-range"),
            # Where the genome is accessioned elsewhere. A MAG with no ENA or
            # NCBI/IMG/PATRIC accession cannot be fetched from anywhere else.
            "ena_genome_accession": attrs.get("ena-genome-accession"),
            "ena_sample_accession": attrs.get("ena-sample-accession"),
            "ena_study_accession": attrs.get("ena-study-accession"),
            "ncbi_genome_accession": attrs.get("ncbi-genome-accession"),
            "ncbi_sample_accession": attrs.get("ncbi-sample-accession"),
            "ncbi_study_accession": attrs.get("ncbi-study-accession"),
            "img_genome_accession": attrs.get("img-genome-accession"),
            "patric_genome_accession": attrs.get("patric-genome-accession"),
            "pangenome_size": attrs.get("pangenome-size"),
            "pangenome_core_size": attrs.get("pangenome-core-size"),
            "pangenome_accessory_size": attrs.get("pangenome-accessory-size"),
            "num_genomes_total": attrs.get("num-genomes-total"),
            "eggnog_coverage": attrs.get("eggnog-coverage"),
            "ipr_coverage": attrs.get("ipr-coverage"),
            "first_created": attrs.get("first-created"),
            "last_update": attrs.get("last-update"),
        }

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "MGnify",
                "query": genome_id,
                "endpoint": "genomes/detail",
            },
        }

    def _genome_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search/list MGnify genomes with optional filters."""
        params = {"format": "json"}

        pagination_args = self._validate_pagination(arguments, default_page_size=25)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        params["page"] = page
        params["page_size"] = page_size

        # Fix-R4A-1: the /genomes endpoint filters on `taxon_lineage`, not
        # `lineage`. MGnify drops unknown query params rather than erroring, so
        # sending `lineage` returned the ENTIRE unfiltered catalogue as a
        # success -- confirmed live that taxonomy="Bacteroides",
        # taxonomy="COMPLETELY_BOGUS_XYZ" and no taxonomy at all all returned
        # the same 56,782 genomes, while ?taxon_lineage=Bacteroides upstream
        # returns the correct 136.
        if arguments.get("taxonomy"):
            params["taxon_lineage"] = arguments["taxonomy"]

        # ...and `genome_type` has no working equivalent on this endpoint at
        # all: ?genome_type=, ?type= and ?genome-type= each return the full
        # 56,782. Rather than accept the filter and ignore it, fail closed and
        # point at the per-genome `type` field callers can filter on instead.
        if arguments.get("genome_type"):
            return {
                "status": "error",
                "error": (
                    "The MGnify /genomes endpoint does not support filtering by "
                    "genome_type; passing it would silently return the entire "
                    "unfiltered catalogue. Omit genome_type and filter the "
                    "returned records on their 'type' field instead."
                ),
            }

        url = f"{MGNIFY_BASE_URL}/genomes"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        results = []
        for item in raw.get("data", []):
            attrs = item.get("attributes", {})
            results.append(
                {
                    "genome_id": item.get("id"),
                    "type": attrs.get("type"),
                    "taxonomy": attrs.get("taxon-lineage"),
                    "completeness": attrs.get("completeness"),
                    "contamination": attrs.get("contamination"),
                    "length": attrs.get("length"),
                    "num_proteins": attrs.get("num-proteins"),
                    "gc_content": attrs.get("gc-content"),
                    # Where the genome came from, and under which accessions
                    # elsewhere. A MAG with a completeness and no ENA or NCBI
                    # accession cannot be fetched from anywhere else, and the
                    # geography is how an environmental genome is interpreted.
                    "accession": attrs.get("accession"),
                    "ena_genome_accession": attrs.get("ena-genome-accession"),
                    "ena_sample_accession": attrs.get("ena-sample-accession"),
                    "ena_study_accession": attrs.get("ena-study-accession"),
                    "ncbi_genome_accession": attrs.get("ncbi-genome-accession"),
                    "geographic_origin": attrs.get("geographic-origin"),
                    "geographic_range": attrs.get("geographic-range"),
                    # Assembly quality beside completeness: a 90%-complete
                    # genome in 900 contigs is not the same object as one in 9.
                    "num_contigs": attrs.get("num-contigs"),
                    "n_50": attrs.get("n-50"),
                    "busco_completeness": attrs.get("busco-completeness"),
                    # The MIMAG quality criteria: a "high-quality" MAG needs
                    # the 5S, 16S and 23S rRNAs and at least 18 tRNAs, and the
                    # row carried completeness and contamination without them.
                    "rna_5s": attrs.get("rna-5s"),
                    "rna_16s": attrs.get("rna-16s"),
                    "rna_23s": attrs.get("rna-23s"),
                    "trnas": attrs.get("trnas"),
                    # How much of the genome is functionally annotated, which
                    # is what makes num_proteins interpretable.
                    "eggnog_coverage": attrs.get("eggnog-coverage"),
                    "ipr_coverage": attrs.get("ipr-coverage"),
                    "first_created": attrs.get("first-created"),
                    "num_genomes_total": attrs.get("num-genomes-total"),
                    "pangenome_size": attrs.get("pangenome-size"),
                    "last_update": attrs.get("last-update"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {"source": "MGnify", "endpoint": "genomes/search"},
            ),
        }

    def _biome_list(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Browse the MGnify biome hierarchy.

        The API has no depth (or lineage) filter on /biomes -- both are rejected
        with HTTP 400 "invalid query parameter" -- so ``depth`` is applied
        client-side on each biome's lineage (``root`` = 1, ``root:Engineered`` = 2),
        and ``lineage`` lists that biome plus all its descendants via
        /biomes/{lineage}/children.
        """
        pagination_args = self._validate_pagination(arguments, default_page_size=25)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        depth = arguments.get("depth")
        lineage = arguments.get("lineage")

        url = f"{MGNIFY_BASE_URL}/biomes"
        if lineage:
            url = f"{MGNIFY_BASE_URL}/biomes/{quote(str(lineage), safe=':')}/children"

        if depth is None:
            params = {"format": "json", "page_size": page_size, "page": page}
            raw = self._get_json(url, params)
            results = self._biome_rows(raw)
        else:
            depth = int(depth)
            rows = []
            fetch_page = 1
            while True:  # the API caps a page at 250 biomes (491 in total)
                raw = self._get_json(
                    url, {"format": "json", "page_size": 250, "page": fetch_page}
                )
                rows.extend(self._biome_rows(raw))
                total_pages = raw.get("meta", {}).get("pagination", {}).get("pages", 1)
                if fetch_page >= (total_pages or 1) or fetch_page >= 10:
                    break
                fetch_page += 1
            matching = [r for r in rows if r["biome_id"].count(":") + 1 == depth]
            total = len(matching)
            start = (page - 1) * page_size
            results = matching[start : start + page_size]
            # Paged locally, so describe the filtered list in MGnify's shape.
            raw = {
                "meta": {
                    "pagination": {
                        "count": total,
                        "page": page,
                        "pages": max(1, -(-total // page_size)),
                    }
                }
            }

        metadata = self._pagination_metadata(
            raw,
            results,
            page,
            page_size,
            {"source": "MGnify", "endpoint": "biomes"},
        )
        metadata["pages"] = metadata["total_pages"]
        return {
            "status": "success",
            "data": results,
            "metadata": metadata,
        }

    def _get_json(self, url: str, params: Dict[str, Any]) -> Dict[str, Any]:
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _biome_rows(raw: Dict[str, Any]) -> list:
        rows = []
        for item in raw.get("data", []):
            attrs = item.get("attributes", {})
            rows.append(
                {
                    "biome_id": item.get("id"),
                    "biome_name": attrs.get("biome-name"),
                    "samples_count": attrs.get("samples-count"),
                }
            )
        return rows

    def _study_detail(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get detailed information about a specific MGnify study."""
        study_accession = arguments.get("study_accession", "")
        if not study_accession:
            return {
                "status": "error",
                "error": "study_accession parameter is required (e.g., MGYS00002008)",
            }

        url = f"{MGNIFY_BASE_URL}/studies/{study_accession}"
        response = requests.get(url, params={"format": "json"}, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        data = raw.get("data", {})
        attrs = data.get("attributes", {})
        rels = data.get("relationships", {})

        # The MGnify studies/{accession} endpoint exposes "is-private" (not
        # "is-public"), and does not include analyses/downloads counts under
        # relationships.*.meta.count (only a "related" link with no count) --
        # confirmed live against the API. Invert is-private into is_public,
        # and surface samples-count (which the API does return) instead of
        # the two counts that could never be populated from this endpoint.
        # Use MGnify_list_analyses / MGnify_list_analysis_downloads to get
        # exact analyses/downloads counts for a study.
        is_private = attrs.get("is-private")
        result = {
            "study_id": data.get("id"),
            "study_name": attrs.get("study-name"),
            "study_abstract": attrs.get("study-abstract"),
            "bioproject": attrs.get("bioproject"),
            # The ENA/SRA secondary study accession (e.g. 'ERP104174'): the
            # join key back to the raw sequencing study in ENA/SRA, which the
            # study record always carries and this detail handler dropped.
            "secondary_accession": attrs.get("secondary-accession"),
            "centre_name": attrs.get("centre-name"),
            # SUBMITTED vs HARVESTED -- whether MGnify took the study from a
            # submitter or imported it -- and when it was publicly released.
            "data_origination": attrs.get("data-origination"),
            "public_release_date": attrs.get("public-release-date"),
            "is_public": (not is_private) if is_private is not None else None,
            "last_update": attrs.get("last-update"),
            "samples_count": attrs.get("samples-count"),
            "biomes": [b.get("id") for b in rels.get("biomes", {}).get("data", [])],
        }

        return {
            "status": "success",
            "data": result,
            "metadata": {
                "source": "MGnify",
                "query": study_accession,
                "endpoint": "studies/detail",
            },
        }

    def _sample_list(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List MGnify biological samples with full geographic/host/environment metadata.

        Provides per-sample provenance (latitude, longitude, collection-date,
        geo-loc-name, biosample, host-tax-id, environment biome/feature/material)
        that the study/analysis/genome tools never surface. A single sample can
        be fetched with sample_accession; otherwise a filterable page is returned.
        """
        sample_accession = (arguments.get("sample_accession") or "").strip()

        if sample_accession:
            url = f"{MGNIFY_BASE_URL}/samples/{sample_accession}"
            response = requests.get(
                url, params={"format": "json"}, timeout=self.timeout
            )
            response.raise_for_status()
            raw = response.json()
            results = [self._format_sample(raw.get("data", {}))]
            return {
                "status": "success",
                "data": results,
                "metadata": {
                    "source": "MGnify",
                    "query": sample_accession,
                    "returned": len(results),
                    "endpoint": "samples/detail",
                },
            }

        params = {"format": "json"}
        pagination_args = self._validate_pagination(arguments, default_page_size=25)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        params["page"] = page
        params["page_size"] = page_size

        study = (arguments.get("study_accession") or "").strip()
        if study:
            params["study_accession"] = study
        biome = (arguments.get("biome") or "").strip()
        if biome:
            params["biome_name"] = biome

        url = f"{MGNIFY_BASE_URL}/samples"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        raw = response.json()

        results = [self._format_sample(item) for item in raw.get("data", [])]
        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {"source": "MGnify", "endpoint": "samples"},
            ),
        }

    @staticmethod
    def _format_sample(item: Dict[str, Any]) -> Dict[str, Any]:
        """Flatten a MGnify sample JSON:API record into a metadata row."""
        attrs = item.get("attributes", {}) if isinstance(item, dict) else {}
        # attributes["environment-biome"] is null for most samples (confirmed
        # live); the real per-sample biome path lives in the sample's own
        # "biome" relationship instead (e.g. "root:Host-associated:Human:
        # Digestive system:Large intestine"), which the list endpoint already
        # includes per item -- fall back to it rather than dropping the tag
        # entirely.
        biome_rel = (
            (item.get("relationships") or {}).get("biome", {}).get("data") or {}
            if isinstance(item, dict)
            else {}
        )
        return {
            "sample_accession": item.get("id"),
            "biosample": attrs.get("biosample"),
            "sample_name": attrs.get("sample-name"),
            "sample_alias": attrs.get("sample-alias"),
            "sample_desc": attrs.get("sample-desc"),
            "latitude": attrs.get("latitude"),
            "longitude": attrs.get("longitude"),
            "geo_loc_name": attrs.get("geo-loc-name"),
            "collection_date": attrs.get("collection-date"),
            "host_tax_id": attrs.get("host-tax-id"),
            "species": attrs.get("species"),
            "environment_biome": attrs.get("environment-biome") or biome_rel.get("id"),
            "environment_feature": attrs.get("environment-feature"),
            "environment_material": attrs.get("environment-material"),
            "last_update": attrs.get("last-update"),
            # The submitter's own per-sample metadata. pH, temperature, depth
            # and host details live here and nowhere else in the record, and
            # the fixed environment-* fields are null for most samples.
            "sample_metadata": {
                str(entry.get("key")): entry.get("value")
                for entry in (attrs.get("sample-metadata") or [])
                if isinstance(entry, dict) and entry.get("key")
            },
        }

    def _analysis_downloads(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List downloadable result files for a MGnify analysis.

        Enumerates the taxonomy/functional outputs (predicted CDS FASTA, eggNOG /
        InterPro / antiSMASH GFF, Diamond TSV, etc.) with their format, description
        and direct download URL — which the parsed-annotation tools cannot do.
        """
        analysis_id = (arguments.get("analysis_id") or "").strip()
        if not analysis_id:
            return {
                "status": "error",
                "error": "analysis_id is required (e.g., MGYA00585482)",
            }

        pagination_args = self._validate_pagination(arguments, default_page_size=100)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        url = f"{MGNIFY_BASE_URL}/analyses/{analysis_id}/downloads"
        response = requests.get(
            url,
            params={"format": "json", "page": page, "page_size": page_size},
            timeout=self.timeout,
        )
        response.raise_for_status()
        raw = response.json()

        results = []
        for item in raw.get("data", []):
            attrs = item.get("attributes", {})
            fmt = attrs.get("file-format") or {}
            desc = attrs.get("description") or {}
            checksum = attrs.get("file-checksum") or {}
            results.append(
                {
                    "file_id": item.get("id"),
                    "alias": attrs.get("alias"),
                    # The file's extension. A download row that names a format
                    # ("GFF") and not the extension does not say what will
                    # arrive -- gff, gff.gz or gff.bgz are different files.
                    # `compression` was already carried further down.
                    "extension": fmt.get("extension"),
                    "label": desc.get("label"),
                    "description": desc.get("description"),
                    "file_format": fmt.get("name"),
                    "compression": fmt.get("compression"),
                    # The file's checksum and algorithm, so a download can be
                    # verified for integrity. Carried beside the URL the caller
                    # fetches; MGnify nests them under `file-checksum`.
                    "file_checksum": checksum.get("checksum") or None,
                    "checksum_algorithm": checksum.get("checksum-algorithm")
                    or None,
                    "group_type": attrs.get("group-type"),
                    "download_url": (item.get("links") or {}).get("self"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {
                    "analysis_id": analysis_id,
                    "source": "MGnify",
                    "endpoint": "analyses/downloads",
                },
            ),
        }

    @staticmethod
    def _validate_pagination(arguments: Dict[str, Any], default_page_size: int):
        """Validate MGnify's one-based page controls without silent clamping."""
        page = arguments.get("page", 1)
        page_size = arguments.get("page_size", default_page_size)
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return {
                "status": "error",
                "error": "page must be a positive integer",
                "parameter": "page",
            }
        if (
            isinstance(page_size, bool)
            or not isinstance(page_size, int)
            or not 1 <= page_size <= 100
        ):
            return {
                "status": "error",
                "error": "page_size must be an integer between 1 and 100",
                "parameter": "page_size",
            }
        return page, page_size

    @staticmethod
    def _pagination_metadata(
        raw: Dict[str, Any],
        results: list,
        requested_page: int,
        page_size: int,
        extra: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Build exact continuation metadata from MGnify JSON:API pagination."""
        pagination = raw.get("meta", {}).get("pagination", {})
        page = pagination.get("page", requested_page)
        pages = pagination.get("pages")
        total = pagination.get("count", len(results))
        try:
            page = int(page)
        except (TypeError, ValueError):
            page = requested_page
        try:
            pages = int(pages) if pages is not None else None
        except (TypeError, ValueError):
            pages = None
        try:
            total = int(total)
        except (TypeError, ValueError):
            total = len(results)
        has_more = page < pages if pages is not None else page * page_size < total
        metadata = {
            "total_results": total,
            "returned_count": len(results),
            "page": page,
            "requested_page": requested_page,
            "page_size": page_size,
            "total_pages": pages,
            "has_more": has_more,
            "next_page": page + 1 if has_more else None,
            "truncated": has_more,
            "result_set_complete": not has_more,
            "next_url": (raw.get("links") or {}).get("next"),
        }
        metadata.update(extra)
        return metadata

    def _fetch_analysis_annotations(
        self,
        analysis_id: str,
        annotation_type: str,
        page: int = 1,
        page_size: int = 25,
    ) -> Dict[str, Any]:
        """Shared helper to fetch paginated annotations from an analysis."""
        url = f"{MGNIFY_BASE_URL}/analyses/{analysis_id}/{annotation_type}"
        params = {"format": "json", "page": page, "page_size": page_size}
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        return response.json()

    def _analysis_taxonomy(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get taxonomic composition from a MGnify analysis (SSU or LSU)."""
        analysis_id = arguments.get("analysis_id", "")
        if not analysis_id:
            return {
                "status": "error",
                "error": "analysis_id is required (e.g., MGYA00585482)",
            }

        rna_type = arguments.get("rna_type", "ssu")
        if rna_type not in ("ssu", "lsu"):
            return {
                "status": "error",
                "error": "rna_type must be either 'ssu' or 'lsu'",
                "parameter": "rna_type",
            }

        pagination_args = self._validate_pagination(arguments, default_page_size=25)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        raw = self._fetch_analysis_annotations(
            analysis_id, f"taxonomy/{rna_type}", page, page_size
        )

        results = []
        for item in raw.get("data", []):
            attrs = item.get("attributes", {})
            results.append(
                {
                    "organism_id": item.get("id"),
                    "name": attrs.get("name"),
                    "rank": attrs.get("rank"),
                    "domain": attrs.get("domain"),
                    "count": attrs.get("count"),
                    "lineage": attrs.get("lineage"),
                    # Which MGnify pipeline version produced the assignment.
                    # Counts from different pipeline versions are not
                    # comparable, and the row did not say which it was.
                    "pipeline_version": attrs.get("pipeline-version"),
                    "hierarchy": attrs.get("hierarchy"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {
                    "analysis_id": analysis_id,
                    "rna_type": rna_type,
                    "source": "MGnify",
                    "endpoint": f"analyses/taxonomy/{rna_type}",
                },
            ),
        }

    def _analysis_go_terms(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get GO term functional annotations from a MGnify analysis."""
        analysis_id = arguments.get("analysis_id", "")
        if not analysis_id:
            return {
                "status": "error",
                "error": "analysis_id is required (e.g., MGYA00585482)",
            }

        pagination_args = self._validate_pagination(arguments, default_page_size=25)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        raw = self._fetch_analysis_annotations(analysis_id, "go-terms", page, page_size)

        results = []
        for item in raw.get("data", []):
            attrs = item.get("attributes", {})
            results.append(
                {
                    "go_id": attrs.get("accession"),
                    "description": attrs.get("description"),
                    "count": attrs.get("count"),
                    "category": attrs.get("lineage"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {
                    "analysis_id": analysis_id,
                    "source": "MGnify",
                    "endpoint": "analyses/go-terms",
                },
            ),
        }

    def _analysis_interpro(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Get InterPro protein domain annotations from a MGnify analysis."""
        analysis_id = arguments.get("analysis_id", "")
        if not analysis_id:
            return {
                "status": "error",
                "error": "analysis_id is required (e.g., MGYA00585482)",
            }

        pagination_args = self._validate_pagination(arguments, default_page_size=25)
        if isinstance(pagination_args, dict):
            return pagination_args
        page, page_size = pagination_args
        raw = self._fetch_analysis_annotations(
            analysis_id, "interpro-identifiers", page, page_size
        )

        results = []
        for item in raw.get("data", []):
            attrs = item.get("attributes", {})
            results.append(
                {
                    "interpro_id": attrs.get("accession"),
                    "description": attrs.get("description"),
                    "count": attrs.get("count"),
                }
            )

        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {
                    "analysis_id": analysis_id,
                    "source": "MGnify",
                    "endpoint": "analyses/interpro-identifiers",
                },
            ),
        }
