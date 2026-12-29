# mgnify_expanded_tool.py
"""
MGnify Expanded REST API tool for ToolUniverse.

MGnify (formerly EBI Metagenomics) provides analysis and archiving of
metagenomics data. This expanded tool covers genomes, taxonomy, biomes,
and samples - complementing the existing study/analysis search tools.

API: https://www.ebi.ac.uk/metagenomics/api/v2, and v1 where v2 holds less
(see mgnify_v2.py).
No authentication required. Free for academic/research use.
"""

import csv
import gzip
import time
import requests
from urllib.parse import quote
from typing import Any, Callable, Dict, List, Optional, Tuple
from . import mgnify_v2
from .base_tool import BaseTool
from .tool_registry import register_tool

MGNIFY_BASE_URL = mgnify_v2.V1_URL
MGNIFY_V2_URL = mgnify_v2.V2_URL

# v1 answers in 10-35 s when it does; its HTTP 500 comes after 30-66 s.
_V1_TIMEOUT = 40

# The files in which each pipeline publishes the counts that v2 does not serve.
_SUMMARY_FILES = {
    "go": ("Complete GO annotation", "GO Term counts"),
    "interpro": ("InterPro summary", "InterPro Identifier counts"),
}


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

        path = f"genomes/{quote(str(genome_id), safe='')}"
        raw, version = self._v1_or_v2(
            path,
            {"format": "json"},
            lambda: {
                "data": mgnify_v2.genome(self._get_json(f"{MGNIFY_V2_URL}/{path}", {}))
            },
        )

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
                **self._origin(
                    version,
                    ["busco_completeness", "ncbi_sample_accession", "first_created"],
                ),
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

        v2_params = {"page": page, "page_size": page_size}
        if arguments.get("taxonomy"):
            v2_params["search"] = mgnify_v2.genome_search(arguments["taxonomy"])
        raw, version = self._v1_or_v2(
            "genomes",
            params,
            lambda: self._v2_page("genomes/", v2_params, mgnify_v2.genome),
        )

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
                {
                    "source": "MGnify",
                    "endpoint": "genomes/search",
                    # MGnify_get_genome has all of these but the first two.
                    **self._origin(
                        version,
                        [
                            "busco_completeness",
                            "first_created",
                            "num_proteins",
                            "rna_5s",
                            "rna_16s",
                            "rna_23s",
                            "trnas",
                            "eggnog_coverage",
                            "ipr_coverage",
                            "pangenome_size",
                        ],
                    ),
                },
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

        path = "biomes"
        v2_filter = {}
        if lineage:
            path = f"biomes/{quote(str(lineage), safe=':')}/children"
            v2_filter["biome_lineage"] = lineage

        if depth is None:
            raw, version = self._v1_or_v2(
                path,
                {"format": "json", "page_size": page_size, "page": page},
                lambda: self._v2_page(
                    "biomes/",
                    {**v2_filter, "page": page, "page_size": page_size},
                    mgnify_v2.biome,
                ),
            )
            results = self._biome_rows(raw)
        else:
            depth = int(depth)
            try:  # v1 caps a page at 250 biomes (491 in total)
                rows = self._all_biomes(
                    lambda number: mgnify_v2.v1_records(
                        self._get_json(
                            f"{MGNIFY_BASE_URL}/{path}",
                            {"format": "json", "page_size": 250, "page": number},
                            timeout=min(self.timeout, _V1_TIMEOUT),
                        )
                    )
                )
                version = "v1"
            except (requests.exceptions.RequestException, ValueError):
                rows = self._all_biomes(
                    lambda number: self._v2_page(
                        "biomes/",
                        {
                            **v2_filter,
                            "max_depth": depth,
                            "page": number,
                            "page_size": 100,
                        },
                        mgnify_v2.biome,
                    )
                )
                version = "v2"
            matching = [r for r in rows if r["biome_id"].count(":") + 1 == depth]
            start = (page - 1) * page_size
            results = matching[start : start + page_size]
            # Paged locally, so describe the filtered list in MGnify's shape.
            raw = mgnify_v2.page_of(
                "", {"page": page, "page_size": page_size}, len(matching), results
            )
            raw["links"] = {}

        metadata = self._pagination_metadata(
            raw,
            results,
            page,
            page_size,
            {
                "source": "MGnify",
                "endpoint": "biomes",
                **self._origin(version, ["samples_count"]),
            },
        )
        metadata["pages"] = metadata["total_pages"]
        return {
            "status": "success",
            "data": results,
            "metadata": metadata,
        }

    def _get_json(
        self, url: str, params: Dict[str, Any], timeout: Optional[int] = None
    ) -> Dict[str, Any]:
        response = requests.get(url, params=params, timeout=timeout or self.timeout)
        response.raise_for_status()
        return response.json()

    def _v1_or_v2(
        self,
        path: str,
        params: Dict[str, Any],
        read_v2: Callable[[], Dict[str, Any]],
    ) -> Tuple[Dict[str, Any], str]:
        """Read v1 while it answers; read_v2 gives the same shape when it does not."""
        try:
            answer = self._get_json(
                f"{MGNIFY_BASE_URL}/{path}",
                params,
                timeout=min(self.timeout, _V1_TIMEOUT),
            )
            return mgnify_v2.v1_records(answer), "v1"
        except (requests.exceptions.RequestException, ValueError):
            # Slow, failing, turned off, or a record newer than v1's frozen data.
            return read_v2(), "v2"

    def _v2_page(
        self,
        path: str,
        params: Dict[str, Any],
        convert: Callable[[Dict[str, Any]], Dict[str, Any]],
    ) -> Dict[str, Any]:
        url = f"{MGNIFY_V2_URL}/{path}"
        answer = self._get_json(url, params)
        rows = [convert(item) for item in answer["items"]]
        return mgnify_v2.page_of(url, params, answer["count"], rows)

    @staticmethod
    def _origin(
        version: str, not_provided: List[str], remark: str = ""
    ) -> Dict[str, Any]:
        """Say which API answered and which fields it could not fill."""
        if version == "v1":
            return {"api_version": "v1", "note": mgnify_v2.V1_NOTE}
        return {
            "api_version": "v2",
            "note": mgnify_v2.V2_NOTE + remark,
            "fields_not_provided": not_provided,
        }

    def _all_biomes(self, read_page: Callable[[int], Dict[str, Any]]) -> list:
        rows = []
        for number in range(1, 11):
            raw = read_page(number)
            rows.extend(self._biome_rows(raw))
            pages = raw.get("meta", {}).get("pagination", {}).get("pages", 1)
            if number >= (pages or 1):
                break
        return rows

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

        path = f"studies/{quote(str(study_accession), safe='')}"

        def read_v2() -> Dict[str, Any]:
            record = mgnify_v2.study(self._get_json(f"{MGNIFY_V2_URL}/{path}", {}))
            samples = self._get_json(
                f"{MGNIFY_V2_URL}/{path}/samples/", {"page": 1, "page_size": 1}
            )
            record["attributes"]["samples-count"] = samples["count"]
            return {"data": record}

        raw, version = self._v1_or_v2(path, {"format": "json"}, read_v2)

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
                **self._origin(
                    version,
                    [
                        field
                        for field, key in (
                            ("study_abstract", "study-abstract"),
                            ("centre_name", "centre-name"),
                            ("data_origination", "data-origination"),
                            ("public_release_date", "public-release-date"),
                        )
                        if key not in attrs
                    ],
                    mgnify_v2.V2_STUDY_REMARK,
                ),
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
            path = f"samples/{quote(sample_accession, safe='')}"
            raw, version = self._v1_or_v2(
                path,
                {"format": "json"},
                lambda: {
                    "data": mgnify_v2.sample(
                        self._get_json(f"{MGNIFY_V2_URL}/{path}", {})
                    )
                },
            )
            results = [self._format_sample(raw.get("data", {}))]
            return {
                "status": "success",
                "data": results,
                "metadata": {
                    "source": "MGnify",
                    "query": sample_accession,
                    "returned": len(results),
                    "endpoint": "samples/detail",
                    **self._origin(version, self._empty_sample_fields(results)),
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

        def read_v2() -> Dict[str, Any]:
            if study and biome:
                raise ValueError(
                    "MGnify API v1 does not answer, and API v2 cannot combine "
                    "study_accession with biome; give one of them"
                )
            v2_params = {"page": page, "page_size": page_size}
            path = "samples/"
            if study:
                path = f"studies/{quote(study, safe='')}/samples/"
            elif biome:
                v2_params["biome_lineage"] = biome
            return self._v2_page(path, v2_params, mgnify_v2.sample)

        raw, version = self._v1_or_v2("samples", params, read_v2)

        results = [self._format_sample(item) for item in raw.get("data", [])]
        return {
            "status": "success",
            "data": results,
            "metadata": self._pagination_metadata(
                raw,
                results,
                page,
                page_size,
                {
                    "source": "MGnify",
                    "endpoint": "samples",
                    **self._origin(
                        version,
                        self._empty_sample_fields(results),
                        mgnify_v2.V2_SAMPLE_BIOME_REMARK if biome else "",
                    ),
                },
            ),
        }

    @staticmethod
    def _empty_sample_fields(rows: list) -> List[str]:
        """The fields v2 filled in no row: it holds few of a sample's details."""
        return [
            field
            for field in (rows[0] if rows else {})
            if not any(row[field] for row in rows)
        ]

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
        files = [
            mgnify_v2.download(f) for f in self._analysis(analysis_id)["downloads"]
        ]
        raw = self._local_page(files, page, page_size)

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
                    "checksum_algorithm": checksum.get("checksum-algorithm") or None,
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
                    "fields_not_provided": ["file_checksum", "checksum_algorithm"],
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

    def _analysis(self, analysis_id: str) -> Dict[str, Any]:
        """Read one analysis with the list of its result files."""
        return self._get_json(
            f"{MGNIFY_V2_URL}/analyses/{quote(str(analysis_id), safe='')}", {}
        )

    @staticmethod
    def _local_page(rows: list, page: int, page_size: int) -> Dict[str, Any]:
        start = (page - 1) * page_size
        raw = mgnify_v2.page_of(
            "",
            {"page": page, "page_size": page_size},
            len(rows),
            rows[start : start + page_size],
        )
        raw["links"] = {}  # there is no address for this page alone
        return raw

    def _summary_rows(self, url: str) -> List[List[str]]:
        """Read a CSV or TSV table of counts, gzipped or not, without its header."""
        for attempt in (1, 2, 3):
            try:
                response = requests.get(url, timeout=self.timeout)
                break
            except requests.exceptions.ConnectionError:
                # The file server now and then refuses a connection.
                if attempt == 3:
                    raise
                time.sleep(attempt)
        response.raise_for_status()
        content = response.content
        if content[:2] == b"\x1f\x8b":
            content = gzip.decompress(content)
        lines = content.decode("utf-8").splitlines()
        delimiter = "\t" if lines and "\t" in lines[0] else ","
        rows = list(csv.reader(lines, delimiter=delimiter))
        if rows and "count" in rows[0]:
            rows = rows[1:]
        return rows

    def _annotation_counts(
        self, analysis_id: str, kind: str, page: int, page_size: int
    ) -> Tuple[List[Dict[str, Any]], Dict[str, Any], Dict[str, Any]]:
        """Read the GO or InterPro counts of an analysis from its summary file.

        v2 does not serve these counts, but lists the files that v1 took them
        from. Returns the records of the page, the page and extra metadata.
        """
        analysis = self._analysis(analysis_id)
        files = {f["short_description"]: f["url"] for f in analysis["downloads"]}
        url = next((files[n] for n in _SUMMARY_FILES[kind] if n in files), None)
        version = analysis.get("pipeline_version")
        if url:
            records = []
            for row in self._summary_rows(url):
                if kind == "go":  # accession, description, category, count
                    accession, description, lineage, count = row
                elif row[0].startswith("IPR"):  # pipeline V6
                    accession, description, count = row
                else:  # pipeline V5
                    count, accession, description = row
                if not accession.startswith(("GO:", "IPR")):
                    raise ValueError(f"{url} is not a table of {kind} counts")
                record = {
                    "accession": accession,
                    "description": description,
                    "count": int(count),
                }
                if kind == "go":
                    record["lineage"] = lineage
                records.append(record)
            raw = self._local_page(records, page, page_size)
            return raw["data"], raw, {"source_file": url}
        if kind == "interpro" and "InterPro matches" in files:
            # Pipelines V1-V4 published no InterPro table; only v1 has counts.
            try:
                raw = mgnify_v2.v1_records(
                    self._get_json(
                        f"{MGNIFY_BASE_URL}/analyses/{analysis_id}/interpro-identifiers",
                        {"format": "json", "page": page, "page_size": page_size},
                    )
                )
            except (requests.exceptions.RequestException, ValueError) as error:
                raise RuntimeError(
                    f"analysis {analysis_id} is from pipeline {version}, whose "
                    "InterPro counts are only in MGnify API v1, which does not "
                    f"answer now ({type(error).__name__}). Try again, or count the "
                    f"matches in {files['InterPro matches']}"
                ) from error
            records = [item.get("attributes", {}) for item in raw["data"]]
            return records, raw, {"api_version": "v1"}
        return (
            [],
            self._local_page([], page, page_size),
            {
                "note": (
                    f"MGnify published no {kind} counts for this analysis "
                    f"(pipeline {version}, {analysis.get('experiment_type')}). "
                    "MGnify_list_analysis_downloads lists what it has."
                )
            },
        )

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
        path = f"analyses/{quote(str(analysis_id), safe='')}/annotations"
        params = {"page": page, "page_size": page_size}
        url = f"{MGNIFY_V2_URL}/{path}/taxonomies__{rna_type}"
        answer = self._get_json(url, params)
        items = answer["items"]
        version = None
        if any("|" not in item["organism"] for item in items):
            # Pipeline V6 no longer writes its version beside each taxon.
            version = (self._analysis(analysis_id).get("pipeline_version") or "")[1:]
        raw = mgnify_v2.page_of(
            url,
            params,
            answer["count"],
            [mgnify_v2.organism(item, version) for item in items],
        )
        note = {}
        if not answer["count"]:
            note["note"] = (
                f"MGnify has no {rna_type.upper()} taxonomy for this analysis. "
                "Pipelines V1-V3 published theirs only as files, see "
                "MGnify_list_analysis_downloads."
            )
        elif any(not item.get("count") for item in items):
            note["note"] = (
                "A null count means that the MGnify API has no number for the "
                "taxon, as for all analyses of pipeline V6 seen so far. The numbers "
                f"are in the 'SILVA-{rna_type.upper()} taxonomy table', see "
                "MGnify_list_analysis_downloads."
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
                    **note,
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
        records, raw, extra = self._annotation_counts(
            analysis_id, "go", page, page_size
        )

        results = []
        for attrs in records:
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
                    **extra,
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
        records, raw, extra = self._annotation_counts(
            analysis_id, "interpro", page, page_size
        )

        results = []
        for attrs in records:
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
                    **extra,
                },
            ),
        }
