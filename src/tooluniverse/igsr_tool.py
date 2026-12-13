"""
IGSR Tool - International Genome Sample Resource (1000 Genomes Project)

IGSR hosts the 1000 Genomes Project data and related datasets that provide
a comprehensive catalog of human genetic variation across global populations.
The resource includes 4,989 samples from 212 populations grouped into
superpopulations (AFR, AMR, EAS, EUR, SAS).

API base: https://www.internationalgenome.org/api/beta
No authentication required. Elasticsearch-based API.

Reference: Byrska-Bishop et al., Cell 2022, 185(18):3426-3440
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool


IGSR_BASE_URL = "https://www.internationalgenome.org/api/beta"


def _pagination_arguments(
    arguments: Dict[str, Any], *, default_limit: int
) -> tuple[int | None, int | None, str | None]:
    """Validate IGSR's real 500-record page boundary without clamping."""
    raw_limit = arguments.get("limit", default_limit)
    raw_offset = arguments.get("offset", 0)
    try:
        if isinstance(raw_limit, bool) or isinstance(raw_offset, bool):
            raise ValueError
        limit = int(raw_limit)
        offset = int(raw_offset)
        if isinstance(raw_limit, float) and not raw_limit.is_integer():
            raise ValueError
        if isinstance(raw_offset, float) and not raw_offset.is_integer():
            raise ValueError
        if not 1 <= limit <= 500 or offset < 0:
            raise ValueError
    except (TypeError, ValueError):
        return None, None, "limit must be 1-500 and offset must be non-negative"
    return limit, offset, None


def _data_collections(record: dict) -> list:
    """The data collections a population or sample belongs to.

    `dataTypes` says whether alignments, variants or sequence exist;
    `alignment` and `variants` name the sequencing behind each; and
    `dataReusePolicy` is the document that governs using them. The population
    search returned none of it, while the sample search beside it read the
    same block for its titles alone.
    """
    out = []
    for collection in record.get("dataCollections") or []:
        if not isinstance(collection, dict):
            continue
        out.append(
            {
                "title": collection.get("title"),
                "data_types": [t for t in (collection.get("dataTypes") or []) if t],
                "alignment": [a for a in (collection.get("alignment") or []) if a],
                "variants": [v for v in (collection.get("variants") or []) if v],
                "sequence": [q for q in (collection.get("sequence") or []) if q],
                "data_reuse_policy": collection.get("dataReusePolicy"),
            }
        )
    return out


@register_tool("IGSRTool")
class IGSRTool(BaseTool):
    """
    Tool for querying the International Genome Sample Resource (1000 Genomes).

    Provides access to population, sample, and data collection metadata
    from the 1000 Genomes Project and related studies.

    Supported operations:
    - search_populations: Search/list populations with superpopulation filtering
    - search_samples: Search samples by population, data collection
    - list_data_collections: List available data collections/studies
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.parameter = tool_config.get("parameter", {})
        self.required = self.parameter.get("required", [])
        self.session = requests.Session()
        self.timeout = 30

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the IGSR API tool with given arguments."""
        operation = arguments.get("operation")
        if not operation:
            # Fall back to schema default (set per tool in JSON config)
            props = self.tool_config.get("parameter", {}).get("properties", {})
            operation = props.get("operation", {}).get("default")

        operation_handlers = {
            "search_populations": self._search_populations,
            "search_samples": self._search_samples,
            "list_data_collections": self._list_data_collections,
        }

        handler = operation_handlers.get(operation)
        if not handler:
            return {
                "status": "error",
                "error": "Unknown operation: {}. Available: {}".format(
                    operation, list(operation_handlers.keys())
                ),
            }

        try:
            return handler(arguments)
        except requests.exceptions.Timeout:
            return {"status": "error", "error": "IGSR API request timed out"}
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to IGSR API"}
        except Exception as e:
            return {"status": "error", "error": f"IGSR API error: {str(e)}"}

    def _es_search(self, index: str, body: Dict[str, Any]) -> Dict[str, Any]:
        """Execute an Elasticsearch search against IGSR API."""
        url = f"{IGSR_BASE_URL}/{index}/_search"
        response = self.session.post(
            url,
            json=body,
            headers={"Content-Type": "application/json"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        return response.json()

    @staticmethod
    def _total_hits(raw: Dict[str, Any]) -> int:
        """Number of documents matching the query, independent of page size.

        Elasticsearch reports this either as a bare integer or as
        ``{"value": N, "relation": ...}`` depending on server version.
        """
        total = raw.get("hits", {}).get("total", 0)
        if isinstance(total, dict):
            total = total.get("value", 0)
        return total or 0

    def _search_populations(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search 1000 Genomes populations by superpopulation or name."""
        superpopulation = arguments.get("superpopulation")
        query_text = arguments.get("query")
        limit, offset, pagination_error = _pagination_arguments(
            arguments, default_limit=25
        )
        if pagination_error:
            return {"status": "error", "error": pagination_error}
        assert limit is not None and offset is not None

        # Fetch all populations (212 total) when superpopulation filter is needed,
        # since the superpopulation.code field is not keyword-indexed in Elasticsearch.
        fetch_limit = 500 if superpopulation else limit
        body: Dict[str, Any] = {"size": fetch_limit}
        if not superpopulation:
            body["from"] = offset

        filters = []
        if query_text:
            filters.append(
                {
                    "bool": {
                        "should": [
                            {"match": {"name": query_text}},
                            {"match": {"description": query_text}},
                            {"match": {"code": query_text.upper()}},
                        ],
                        "minimum_should_match": 1,
                    }
                }
            )

        if filters:
            body["query"] = {"bool": {"filter": filters}}

        raw = self._es_search("population", body)

        populations = []
        for hit in raw.get("hits", {}).get("hits", []):
            src = hit["_source"]
            superpop = src.get("superpopulation", {})
            # Client-side superpopulation filter (field not keyword-indexed in ES)
            if (
                superpopulation
                and (superpop.get("code") or "").upper() != superpopulation.upper()
            ):
                continue
            populations.append(
                {
                    "code": src.get("code", ""),
                    "name": src.get("name", ""),
                    "description": src.get("description", ""),
                    "sample_count": src.get("samples", {}).get("count", 0),
                    "superpopulation_code": superpop.get("code", ""),
                    "superpopulation_name": superpop.get("name", ""),
                    "latitude": src.get("latitude"),
                    "longitude": src.get("longitude"),
                    # WHAT DATA EXISTS for the population, which is what
                    # decides whether it can be used. Each collection names
                    # its data types ("alignment", "variants"), the sequencing
                    # it came from ("PCR-free high coverage") and the reuse
                    # policy that governs it. The sibling sample search
                    # already read this block, for its titles only.
                    # Named `_details` because `data_collections` already
                    # means "the titles" in the sample handler below, and its
                    # schema declares an array of strings. One name, one
                    # meaning, rather than the same key holding two shapes in
                    # one module.
                    "data_collection_details": _data_collections(src),
                    "data_collections": [
                        dc.get("title")
                        for dc in (src.get("dataCollections") or [])
                        if isinstance(dc, dict) and dc.get("title")
                    ],
                    "overlapping_populations": [
                        {"code": p.get("code"), "name": p.get("name")}
                        for p in (src.get("overlappingPopulations") or [])
                        if isinstance(p, dict)
                    ],
                }
            )
        # `total` is the size of the matching result set, not of the page. When the
        # superpopulation filter is applied client-side the Elasticsearch hit count
        # ignores it, so the post-filter length is the authoritative total there.
        total = len(populations) if superpopulation else self._total_hits(raw)
        if superpopulation:
            populations = populations[offset : offset + limit]
        next_offset = offset + len(populations)
        has_more = next_offset < total

        return {
            "status": "success",
            "data": {
                "total": total,
                "returned": len(populations),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "populations": populations,
            },
            "metadata": {
                "source": "IGSR / 1000 Genomes Project (internationalgenome.org)",
                "filter_superpopulation": superpopulation,
                "filter_query": query_text,
            },
        }

    def _search_samples(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search 1000 Genomes samples by population or data collection."""
        population = arguments.get("population")
        data_collection = arguments.get("data_collection")
        sample_name = arguments.get("sample_name")
        limit, offset, pagination_error = _pagination_arguments(
            arguments, default_limit=25
        )
        if pagination_error:
            return {"status": "error", "error": pagination_error}
        assert limit is not None and offset is not None

        body: Dict[str, Any] = {"size": limit, "from": offset}

        filters = []
        if population:
            filters.append({"term": {"populations.code": population.upper()}})
        if data_collection:
            filters.append({"match": {"dataCollections.title": data_collection}})
        if sample_name:
            filters.append({"match": {"name": sample_name}})

        if filters:
            body["query"] = {"bool": {"filter": filters}}

        raw = self._es_search("sample", body)

        samples = []
        for hit in raw.get("hits", {}).get("hits", []):
            src = hit["_source"]
            pops = src.get("populations", [])
            pop_info = [
                {
                    "code": p.get("code", ""),
                    "name": p.get("name", ""),
                    "superpopulation": p.get("superpopulationCode", ""),
                }
                for p in pops
            ]
            dc_titles = [dc.get("title", "") for dc in src.get("dataCollections", [])]
            samples.append(
                {
                    "name": src.get("name", ""),
                    "sex": src.get("sex", ""),
                    "biosample_id": src.get("biosampleId", ""),
                    "populations": pop_info,
                    "data_collections": dc_titles,
                    # The same block the population handler returns: the
                    # titles alone could not say whether a sample has
                    # alignments or variants.
                    "data_collection_details": _data_collections(src),
                    # Where the sample came from -- the biobank/provider that
                    # distributes it (Coriell, with its URL), present on every
                    # sample. Provenance a caller needs to actually obtain the
                    # material, dropped on every row until now.
                    "source": [
                        {
                            "url": srcobj.get("url"),
                            "name": srcobj.get("name"),
                            "description": srcobj.get("description"),
                        }
                        for srcobj in (src.get("source") or [])
                        if isinstance(srcobj, dict)
                    ],
                    # Alternate identifiers for the same sample in other
                    # catalogues (e.g. Simons 'S_English-1'), the join key to
                    # those datasets.
                    "synonyms": [s for s in (src.get("synonyms") or []) if s],
                    # Pedigree/relatedness IGSR records for the sample, e.g.
                    # {"related_sample_name": "HG00124", "relationship":
                    # "Second Order"} -- which samples are not independent, a
                    # fact that changes how a population-genetics analysis may
                    # use them.
                    "related_samples": [
                        {
                            "related_sample_name": rel.get("relatedSampleName"),
                            "relationship": rel.get("relationship"),
                        }
                        for rel in (src.get("relatedSample") or [])
                        if isinstance(rel, dict)
                    ],
                }
            )

        total = self._total_hits(raw)
        next_offset = offset + len(samples)
        has_more = next_offset < total
        return {
            "status": "success",
            "data": {
                "total": total,
                "returned": len(samples),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "samples": samples,
            },
            "metadata": {
                "source": "IGSR / 1000 Genomes Project (internationalgenome.org)",
                "filter_population": population,
                "filter_data_collection": data_collection,
            },
        }

    def _list_data_collections(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List available 1000 Genomes data collections and studies."""
        limit, offset, pagination_error = _pagination_arguments(
            arguments, default_limit=50
        )
        if pagination_error:
            return {"status": "error", "error": pagination_error}
        assert limit is not None and offset is not None

        body: Dict[str, Any] = {"size": limit, "from": offset}
        raw = self._es_search("data-collection", body)

        collections = []
        for hit in raw.get("hits", {}).get("hits", []):
            src = hit["_source"]
            collections.append(
                {
                    "code": src.get("code", hit.get("_id", "")),
                    "title": src.get("title", ""),
                    "short_title": src.get("shortTitle", ""),
                    "sample_count": src.get("samples", {}).get("count", 0),
                    "population_count": src.get("populations", {}).get("count", 0),
                    "data_types": src.get("dataTypes", []),
                    "website": src.get("website"),
                    # The sequencing behind each data type -- the same
                    # alignment/sequence/variants detail the population and
                    # sample searches surface per embedded collection via
                    # data_collection_details. This dedicated data-collection
                    # listing returned only the data_types summary, so the tool
                    # named for data collections was thinner than the two tools
                    # that embed them.
                    "alignment": [a for a in (src.get("alignment") or []) if a],
                    "sequence": [q for q in (src.get("sequence") or []) if q],
                    "variants": [v for v in (src.get("variants") or []) if v],
                    # The document governing reuse of the collection -- which
                    # the population and sample handlers already return. A
                    # caller deciding whether it may use a collection could not
                    # find the policy from the tool that lists collections.
                    "data_reuse_policy": src.get("dataReusePolicy"),
                    # The publications describing the collection (name + URL),
                    # how it is cited.
                    "publications": [
                        {"name": pub.get("name"), "url": pub.get("url")}
                        for pub in (src.get("publications") or [])
                        if isinstance(pub, dict)
                    ],
                }
            )

        total = self._total_hits(raw)
        next_offset = offset + len(collections)
        has_more = next_offset < total
        return {
            "status": "success",
            "data": {
                "total": total,
                "returned": len(collections),
                "offset": offset,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "collections": collections,
            },
            "metadata": {
                "source": "IGSR / 1000 Genomes Project (internationalgenome.org)",
            },
        }
