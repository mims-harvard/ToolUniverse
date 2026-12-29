# depmap_tool.py
"""
DepMap (Dependency Map) API tool for ToolUniverse.

DepMap provides cancer cell line dependency data from CRISPR knockout screens,
drug sensitivity data, and multi-omics characterization of cancer cell lines.

Data includes:
- CRISPR gene effect scores (gene essentiality)
- Drug sensitivity data
- Cell line metadata (lineage, mutations)
- Gene expression data

API Documentation: https://depmap.sanger.ac.uk/documentation/api/
Base URL: https://api.cellmodelpassports.sanger.ac.uk
"""

import json
import re

import requests
from typing import Dict, Any, List, Optional
from .base_tool import BaseTool
from .exact_match import NotOneRecord, the_one_named
from .tool_registry import register_tool

# Base URL for Sanger Cell Model Passports API
DEPMAP_BASE_URL = "https://api.cellmodelpassports.sanger.ac.uk"


# /search/models returns at most this many hits whatever page[size] asks for.
_SEARCH_RESULT_CAP = 20


def _related_name_filter(relationship: str, value: str) -> dict:
    """A flask-rest-jsonapi filter on the `name` of a model's related resource.

    The Cell Model Passports API takes `filter` as a JSON *list* of filter
    objects, and `op: "has"` walks a relationship, so a model is selected by
    its sample's tissue (or cancer type) name like this. The bracketed-key
    form `filter[tissue]=Lung` that an earlier round tried is refused by the
    service, which is why this was believed impossible.
    """
    return {
        "name": "sample",
        "op": "has",
        "val": {
            "name": relationship,
            "op": "has",
            "val": {"name": "name", "op": "eq", "val": value},
        },
    }


# One request returns every CRISPR knockout record of a gene at this page
# size. _CRISPR_MAX_PAGES stops the loop if the API ever pages without end.
_CRISPR_PAGE_SIZE = 2000
_CRISPR_MAX_PAGES = 10


# The gene attributes the tool returns. A whole /genes record also lists every
# screen the gene appears in, which made one page of 1000 genes tens of MB.
_GENE_FIELDS = (
    "symbol,hgnc_id,ensembl_gene_id,hgnc_status,location,"
    "method_of_action,hgnc_merge_comment"
)

_ATTEMPTS = 4
_ATTEMPT_TIMEOUT = 8


def _model_key(name: Any) -> str:
    """A model name without case and punctuation ('HCT-116' -> 'hct116')."""
    return re.sub(r"[^0-9a-z]", "", str(name).lower())


@register_tool("DepMapTool")
class DepMapTool(BaseTool):
    """
    Tool for querying DepMap/Sanger Cell Model Passports API.

    Provides access to:
    - Cancer cell line dependency data (CRISPR screens)
    - Drug sensitivity profiles
    - Cell line metadata and annotations
    - Gene effect scores for target validation

    No authentication required for non-commercial use.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        self.operation = tool_config.get("fields", {}).get(
            "operation", "get_cell_lines"
        )

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the DepMap API call."""
        operation = self.operation

        if operation == "get_cell_lines":
            return self._get_cell_lines(arguments)
        elif operation == "get_cell_line":
            return self._get_cell_line(arguments)
        elif operation == "search_cell_lines":
            return self._search_cell_lines(arguments)
        elif operation == "get_gene_dependencies":
            return self._get_gene_dependencies(arguments)
        elif operation == "get_drug_response":
            return self._get_drug_response(arguments)
        elif operation == "search_genes":
            return self._search_genes(arguments)
        else:
            return {"status": "error", "error": f"Unknown operation: {operation}"}

    def _get(self, url: str, params: Dict[str, Any]) -> requests.Response:
        """GET, asked again when the API stalls.

        About one request in seven, of any kind, hangs for 30 s and then
        answers HTTP 500, while the same request sent again answers in about a
        second (measured 2026-12-24). So an attempt is given up early.
        """
        attempt_timeout = min(self.timeout, _ATTEMPT_TIMEOUT)
        for attempt in range(1, _ATTEMPTS + 1):
            last = attempt == _ATTEMPTS
            try:
                response = requests.get(
                    url,
                    params=params,
                    timeout=self.timeout if last else attempt_timeout,
                )
            except (requests.exceptions.Timeout, requests.exceptions.ConnectionError):
                if last:
                    raise
                continue
            if last or response.status_code < 500:
                return response
        raise AssertionError("unreachable")

    @staticmethod
    def _parse_model_list(data: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Map a JSON:API /models response's ``data`` array to model rows.

        The row was {model_id, model_name}. A /models list item carries 24
        attributes, and the ones that were dropped are what the tool's own
        description means by "for target validation studies": whether the
        line has CRISPR knockout data at all, and expression, mutation,
        RNA-seq, CNV, methylation, proteomics, fusion and drug-response
        data. PK-59 is crispr_ko_available false and mutations_available
        true, and a caller planning a knockout screen could not see either.

        Its measured characteristics went too: mutations_per_mb 24.79 is the
        tumour mutational burden, ploidy_wes 3.51 the ploidy, model_type
        says cell line against organoid, and growth_properties adherent
        against suspension.

        tissue and cancer_type genuinely are not on this resource -- they
        live on related sample/patient resources, one request per model --
        which is why they are absent here and why DepMap_get_cell_line
        exists.
        """
        availability_keys = (
            "crispr_ko",
            "expression",
            "mutations",
            "rnaseq",
            "cnv",
            "methylation",
            "proteomics",
            "fusions",
            "drugs",
        )
        models = []
        for item in data.get("data", []):
            attributes = item.get("attributes", {}) or {}
            names = attributes.get("names")
            models.append(
                {
                    "model_id": item.get("id"),
                    "model_name": names[0] if names else None,
                    "model_names": [n for n in (names or []) if n],
                    "model_type": attributes.get("model_type"),
                    "growth_properties": attributes.get("growth_properties"),
                    "model_treatment": attributes.get("model_treatment"),
                    "mutations_per_mb": attributes.get("mutations_per_mb"),
                    "ploidy_wes": attributes.get("ploidy_wes"),
                    "ploidy_wgs": attributes.get("ploidy_wgs"),
                    "ploidy": attributes.get("ploidy"),
                    "pubmed_id": attributes.get("pmed"),
                    "doi": attributes.get("doi"),
                    "comment": attributes.get("comment"),
                    "commercially_available": attributes.get("commercial_available"),
                    # Which assays exist for the line, which is the question a
                    # target-validation screen starts from.
                    "data_available": {
                        key: attributes.get(f"{key}_available")
                        for key in availability_keys
                    },
                }
            )
        return models

    def _get_cell_lines(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get list of cancer cell lines with metadata.

        Filter by tissue type or cancer type.
        """
        tissue = arguments.get("tissue")
        cancer_type = arguments.get("cancer_type")
        page_size = arguments.get("page_size", 20)
        page = arguments.get("page", 1)
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            return {
                "status": "error",
                "error": "page must be an integer of 1 or more.",
            }

        try:
            # tissue/cancer_type are not attributes of the model resource --
            # they live on its related sample/tissue/cancer_type resources --
            # and `filter[tissue]=Lung` really does fail. An earlier round
            # measured only that bracketed-key form and concluded the service
            # cannot filter at all, so the tool accepted both parameters,
            # dropped them, and told the caller upstream filtering was
            # impossible. It is not: the API is flask-rest-jsonapi and takes a
            # filter LIST, whose `has` operator walks relationships. Measured
            # live 2026-12-29 against /models: unfiltered count 2292,
            # tissue=Lung 343, tissue=Breast 82, cancer_type="Non-Small Cell
            # Lung Carcinoma" 125, each with matching rows.
            url = f"{DEPMAP_BASE_URL}/models"
            params = {
                "page[size]": min(page_size, 100),
                # Zero rows past the first page were reachable: the endpoint
                # pages with page[number] (verified live: page[number]=3 at
                # page[size]=2 returns MUTZ-5 and TM-31, and links.last names
                # page 1146), and no page argument was ever sent.
                "page[number]": page,
            }
            filters = []
            if tissue:
                filters.append(_related_name_filter("tissue", tissue))
            if cancer_type:
                filters.append(_related_name_filter("cancer_type", cancer_type))
            if filters:
                params["filter"] = json.dumps(filters)
            response = self._get(url, params)
            response.raise_for_status()
            data = response.json()

            # Parse cell line data. tissue/cancer_type/sample_site/gender/
            # ethnicity are not attributes on /models list items at all
            # (they live on each item's related sample/patient resources,
            # only resolvable one model at a time via DepMap_get_cell_line)
            # -- left unset here rather than reading nonexistent keys.
            cell_lines = self._parse_model_list(data)

            total = data.get("meta", {}).get("count", len(cell_lines))
            size = min(page_size, 100)
            returned_so_far = (page - 1) * size + len(cell_lines)
            has_more = returned_so_far < total
            result = {
                "status": "success",
                "data": {
                    "cell_lines": cell_lines,
                    "count": len(cell_lines),
                    "total": total,
                },
                "metadata": {
                    "page": page,
                    "page_size": size,
                    "returned": len(cell_lines),
                    "total_matching": total,
                    "has_more": has_more,
                    "next_page": page + 1 if has_more else None,
                    "truncated": page > 1 or has_more,
                    "filters_applied": {
                        key: value
                        for key, value in (
                            ("tissue", tissue),
                            ("cancer_type", cancer_type),
                        )
                        if value
                    },
                    "note": (
                        "'total' counts the models matching the filters, not "
                        "the rows returned; advance 'page' while has_more is "
                        "true. tissue and cancer_type match the resource name "
                        "exactly and case-sensitively (e.g. 'Lung', 'Breast', "
                        "'Non-Small Cell Lung Carcinoma'); a name the registry "
                        "does not use matches nothing rather than erroring."
                    ),
                },
            }
            return result
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DepMap API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"DepMap API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _get_cell_line(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get detailed information for a specific cell line.

        Returns metadata, mutations, and available data types.
        """
        model_id = arguments.get("model_id")
        model_name = arguments.get("model_name")

        if not model_id and not model_name:
            return {
                "status": "error",
                "error": "Either model_id or model_name is required",
            }

        try:
            if model_id:
                url = f"{DEPMAP_BASE_URL}/models/{model_id}"
            else:
                # Search by name first
                search_result = self._search_cell_lines({"query": model_name})
                # A name lookup that could not run is not a name that does not
                # exist. The search returns status "error" when the API is
                # unreachable or answers 500 -- which it does for about one
                # request in seven (see _get) -- and folding that into "not
                # found" told the caller that a real cell line is absent from
                # DepMap.
                if search_result["status"] != "success":
                    return {
                        "status": "error",
                        "error": (
                            f"Could not look up cell line '{model_name}': "
                            f"{search_result.get('error', 'the search failed')}. "
                            "This is not a 'not found'; retry, or pass model_id."
                        ),
                    }
                if not search_result["data"]["cell_lines"]:
                    return {
                        "status": "success",
                        "data": None,
                        "message": (
                            f"Cell line '{model_name}' not found. Punctuation "
                            "counts in this search: K562 is listed as K-562."
                        ),
                    }
                try:
                    model, _ = the_one_named(
                        model_name,
                        search_result["data"]["cell_lines"],
                        (
                            lambda m: [m["model_name"]],
                            lambda m: m.get("model_names") or [],
                        ),
                        id_of=lambda m: m["model_id"],
                        describe=lambda m: f"{m['model_name']} ({m['model_id']})",
                        what="cell lines",
                        pass_instead="Pass the full name or the model_id of one of them.",
                    )
                except NotOneRecord as error:
                    return {"status": "error", "error": str(error)}
                model_id = model["model_id"]
                url = f"{DEPMAP_BASE_URL}/models/{model_id}"

            # tissue/cancer_type/sample_site/tissue_status/age_at_sampling/
            # gender/ethnicity/msi_status are not attributes on the model
            # resource itself -- they live on related sample/patient/
            # model_msi_status resources (confirmed live via the API's own
            # /models/{id} response, which has none of these fields).
            # `include` pulls all of them in with this one request instead
            # of a separate round-trip per relationship.
            params = {
                "include": "sample,sample.tissue,sample.cancer_type,sample.patient,model_msi_status"
            }
            response = self._get(url, params)

            if response.status_code == 404:
                return {
                    "status": "success",
                    "data": None,
                    "message": f"Cell line not found: {model_id or model_name}",
                }

            response.raise_for_status()
            data = response.json()

            # The API answers HTTP 200 with `{"data": null}` for a model id it
            # does not hold -- a DepMap ACH- id passed to this Sanger lookup,
            # or a well-formed SIDM id that does not exist. `data.get("data",
            # {})` cannot help: the key is present with the value null, so the
            # default never applies and the next `.get` raised, surfacing as
            # "Unexpected error: 'NoneType' object has no attribute 'get'" --
            # indistinguishable from this host's frequent stalls, and no help
            # to a caller who simply used the wrong identifier namespace.
            item = data.get("data")
            if not item:
                return {
                    "status": "success",
                    "data": None,
                    "message": (
                        f"Cell line not found: {model_id or model_name}. Cell "
                        "Model Passports identifies models by Sanger SIDM "
                        "accession (e.g. SIDM00846); a DepMap ACH- id is a "
                        "different namespace and will not resolve here."
                    ),
                }
            attrs = item.get("attributes", {})
            # `id` comes back as a string for most included types (e.g.
            # sample, patient) but as an int for lookup-table types like
            # tissue/cancer_type (confirmed live) -- normalize to str so
            # the two sides of the (type, id) key always match.
            included_by_key = {
                (inc.get("type"), str(inc.get("id"))): inc
                for inc in data.get("included", [])
                if isinstance(inc, dict)
            }

            def _resolve(node: Dict[str, Any], rel_name: str) -> Dict[str, Any]:
                """Follow a to-one relationship from a JSON:API resource
                object to its included resource object (or {} if absent)."""
                rel = (node.get("relationships") or {}).get(rel_name, {}).get("data")
                if isinstance(rel, list):
                    rel = rel[0] if rel else None
                if not isinstance(rel, dict):
                    return {}
                return included_by_key.get((rel.get("type"), str(rel.get("id"))), {})

            sample = _resolve(item, "sample")
            sample_attrs = sample.get("attributes", {})
            tissue_attrs = _resolve(sample, "tissue").get("attributes", {})
            cancer_type_attrs = _resolve(sample, "cancer_type").get("attributes", {})
            patient_attrs = _resolve(sample, "patient").get("attributes", {})
            msi_attrs = _resolve(item, "model_msi_status").get("attributes", {})
            names = attrs.get("names")

            return {
                "status": "success",
                "data": {
                    "model_id": item.get("id"),
                    "model_name": names[0] if names else None,
                    "tissue": tissue_attrs.get("name"),
                    "cancer_type": cancer_type_attrs.get("name"),
                    "tissue_status": sample_attrs.get("tissue_status"),
                    "sample_site": sample_attrs.get("sample_site"),
                    "gender": patient_attrs.get("gender"),
                    "ethnicity": patient_attrs.get("ethnicity"),
                    "age_at_sampling": sample_attrs.get("age_at_sampling"),
                    "growth_properties": attrs.get("growth_properties"),
                    "msi_status": msi_attrs.get("msi_status"),
                    "ploidy": attrs.get("ploidy"),
                    "mutational_burden": attrs.get("mutations_per_mb"),
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DepMap API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"DepMap API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _search_cell_lines(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search cell lines by name or identifier.
        """
        query = arguments.get("query")

        if not query:
            return {"status": "error", "error": "query parameter is required"}

        try:
            # The Cell Model Passports API silently ignores filter[model]
            # on /models (confirmed live: any query, including nonsense
            # strings, returned the same unfiltered first page). The real
            # name-search endpoint is /search/models?q=... . Confirmed live
            # this endpoint's own result order is NOT exact-match-first
            # (e.g. q=HCC38 returns "HCC38-BL" before the exact "HCC38"
            # match), so re-sort client-side with exact matches first rather
            # than trusting upstream order.
            url = f"{DEPMAP_BASE_URL}/search/models"
            params = {"q": query, "page[size]": _SEARCH_RESULT_CAP}

            response = self._get(url, params)
            response.raise_for_status()
            data = response.json()

            # /search/models items carry the same attribute set as /models
            # list items, so a search hit already holds the model's type,
            # growth properties, mutational burden, ploidy and data_available
            # (which assays exist for the line) -- the same row DepMap_get_cell_lines
            # returns. Reuse that mapping instead of dropping it all and
            # emitting only id/name, then tag each hit with exact_match.
            query_upper = query.upper()
            cell_lines = []
            for row in self._parse_model_list(data):
                name = row.get("model_name")
                if not name:
                    continue
                row["exact_match"] = name.upper() == query_upper
                cell_lines.append(row)
            cell_lines.sort(key=lambda c: (not c["exact_match"], c["model_name"]))

            # /search/models caps at 20 hits whatever page[size] says, reports
            # that 20 as its `meta.count`, and sends no paging links -- so the
            # answer was a cut list presented as the whole match set. Measured
            # live 2026-12-29: q=NCI with page[size]=200 still returns 20 rows
            # and count 20, yet q=NCI-H1975 finds SIDM00759, which is not among
            # those 20. There is no way to ask this endpoint for more, so say
            # that the list is cut rather than letting the caller read 20 as a
            # total.
            capped = len(cell_lines) >= _SEARCH_RESULT_CAP
            return {
                "status": "success",
                "data": {
                    "query": query,
                    "cell_lines": cell_lines,
                    "count": len(cell_lines),
                },
                "metadata": {
                    "returned": len(cell_lines),
                    "upstream_result_cap": _SEARCH_RESULT_CAP,
                    "truncated": capped,
                    "count_is_a_total": not capped,
                    "note": (
                        (
                            f"The search endpoint returns at most "
                            f"{_SEARCH_RESULT_CAP} hits and does not page, so "
                            "'count' is the number returned and not the number "
                            "of matching cell lines. Narrow the query (a fuller "
                            "name) to see the rest, or use "
                            "DepMap_get_cell_lines with tissue/cancer_type, "
                            "which does page."
                        )
                        if capped
                        else None
                    ),
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DepMap API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"DepMap API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _fetch_crispr_ko(self, gene_id: str) -> Dict[str, Any]:
        """All CRISPR knockout records of one gene, with their models.

        ``/genes/{id}/datasets/crispr_ko`` holds one record per screen of a
        model (cell line or organoid). The model name, tissue and cancer type
        come in the same response through ``include``. One page of 2000
        covers every gene today (KRAS has 1,269 records); the loop reads
        further pages if a gene ever has more, and ``reported`` lets the
        caller see a short read.
        """
        url = f"{DEPMAP_BASE_URL}/genes/{gene_id}/datasets/crispr_ko"
        params: Dict[str, Any] = {
            "page[size]": _CRISPR_PAGE_SIZE,
            "page[number]": 1,
            "include": "model,model.sample.tissue,model.sample.cancer_type",
            "fields[model]": "names,model_type,sample",
            "fields[sample]": "tissue,cancer_type",
            "fields[tissue]": "name",
            "fields[cancer_type]": "name",
        }
        records: List[Dict[str, Any]] = []
        included: Dict[tuple, Dict[str, Any]] = {}
        reported: Optional[int] = None
        while True:
            response = self._get(url, params)
            response.raise_for_status()
            payload = response.json()
            page = payload.get("data") or []
            records.extend(page)
            for inc in payload.get("included") or []:
                included[(inc.get("type"), str(inc.get("id")))] = inc
            count = (payload.get("meta") or {}).get("count")
            if isinstance(count, int):
                reported = count
            if reported is not None:
                complete = len(records) >= reported
            else:
                complete = len(page) < _CRISPR_PAGE_SIZE
            if not page or complete or params["page[number]"] >= _CRISPR_MAX_PAGES:
                break
            params["page[number]"] += 1
        return {"records": records, "included": included, "reported": reported}

    @staticmethod
    def _crispr_rows(fetched: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Flatten CRISPR knockout records into rows, most dependent first."""
        included = fetched["included"]

        def _linked(node: Dict[str, Any], rel_name: str) -> Dict[str, Any]:
            rel = ((node.get("relationships") or {}).get(rel_name) or {}).get("data")
            if not isinstance(rel, dict):
                return {}
            return included.get((rel.get("type"), str(rel.get("id"))), {})

        rows = []
        for record in fetched["records"]:
            attrs = record.get("attributes") or {}
            model_ref = ((record.get("relationships") or {}).get("model") or {}).get(
                "data"
            ) or {}
            model = _linked(record, "model")
            sample = _linked(model, "sample")
            names = (model.get("attributes") or {}).get("names") or []
            bf_scaled = attrs.get("bf_scaled")
            rows.append(
                {
                    "model_id": model_ref.get("id"),
                    "model_name": names[0] if names else None,
                    "model_names": names,
                    "model_type": (model.get("attributes") or {}).get("model_type"),
                    "tissue": (_linked(sample, "tissue").get("attributes") or {}).get(
                        "name"
                    ),
                    "cancer_type": (
                        _linked(sample, "cancer_type").get("attributes") or {}
                    ).get("name"),
                    "source": attrs.get("source"),
                    "bf_scaled": bf_scaled,
                    "bf": attrs.get("bf"),
                    "fc_clean_qn": attrs.get("fc_clean_qn"),
                    "qc_pass": attrs.get("qc_pass"),
                    "loss_of_fitness": (bf_scaled < 0)
                    if isinstance(bf_scaled, (int, float))
                    else None,
                }
            )
        rows.sort(
            key=lambda r: (
                r["bf_scaled"] is None,
                r["bf_scaled"] if r["bf_scaled"] is not None else 0,
                str(r["model_id"]),
                str(r["source"]),
            )
        )
        return rows

    @staticmethod
    def _crispr_summary(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Counts over every screen of the gene, before any model filter."""

        def _count(part: List[Dict[str, Any]]) -> Dict[str, Any]:
            scored = [r for r in part if r["loss_of_fitness"] is not None]
            hits = sum(1 for r in scored if r["loss_of_fitness"])
            return {
                "screens": len(part),
                "loss_of_fitness_screens": hits,
                "loss_of_fitness_fraction": round(hits / len(scored), 3)
                if scored
                else None,
            }

        summary = _count(rows)
        summary["models"] = len({r["model_id"] for r in rows})
        summary["by_source"] = {
            source: _count([r for r in rows if r["source"] == source])
            for source in sorted({str(r["source"]) for r in rows})
        }
        return summary

    def _get_gene_dependencies(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get the CRISPR knockout fitness scores of a gene, one row per screen.

        The scores come from /genes/{id}/datasets/crispr_ko: Sanger (Project
        Score) and Broad screens processed by the Sanger pipeline. bf_scaled
        is the scaled Bayes factor of the screen; below 0 the knockout causes
        a significant loss of fitness in that model. This is not the Chronos
        gene effect of depmap.org, and -0.5 is not its threshold.
        """
        gene_symbol = arguments.get("gene_symbol")
        model_filter = str(arguments.get("model_id") or "").strip()

        if not gene_symbol:
            return {"status": "error", "error": "gene_symbol parameter is required"}

        try:
            limit = arguments.get("limit")
            limit = 50 if limit is None else int(limit)
            offset = int(arguments.get("offset") or 0)
        except (TypeError, ValueError):
            return {"status": "error", "error": "limit and offset must be integers"}
        if not 1 <= limit <= 500:
            return {"status": "error", "error": "limit must be between 1 and 500"}
        if offset < 0:
            return {"status": "error", "error": "offset must be 0 or more"}

        try:
            # Use DepMap_search_genes internally for reliable matching
            search_result = self._search_genes({"query": gene_symbol})

            if search_result.get("status") != "success":
                return search_result

            genes = search_result.get("data", {}).get("genes", [])
            exact_matches = [g for g in genes if g.get("exact_match")]
            matched_gene = exact_matches[0] if exact_matches else None

            if matched_gene is None and genes:
                # No exact match — report candidates
                return {
                    "status": "success",
                    "data": {
                        "gene_symbol": gene_symbol,
                        "exact_match": None,
                        "candidates": genes[:5],
                        "warning": (
                            f"No exact match for '{gene_symbol}'. "
                            f"Similar: {[g['symbol'] for g in genes[:5]]}. "
                            "Use DepMap_search_genes for disambiguation."
                        ),
                    },
                }

            if matched_gene is None:
                return {
                    "status": "success",
                    "data": {
                        "gene_symbol": gene_symbol,
                        "exact_match": None,
                        "message": (
                            f"No gene symbol in the DepMap catalogue starts "
                            f"with '{gene_symbol}'. Check that it is the "
                            "current HGNC symbol."
                        ),
                    },
                }

            fetched = self._fetch_crispr_ko(matched_gene["gene_id"])
            rows = self._crispr_rows(fetched)
            symbol = matched_gene.get("symbol") or gene_symbol
            data: Dict[str, Any] = {
                "gene_symbol": gene_symbol,
                "matched_gene": matched_gene,
                "summary": self._crispr_summary(rows),
            }

            reported = fetched["reported"]
            if reported is not None and reported != len(rows):
                data["warning"] = (
                    f"The API reported {reported} CRISPR knockout records for "
                    f"{symbol} and returned {len(rows)}. The summary and the "
                    "scores cover only the returned records."
                )

            matched = rows
            if model_filter:
                wanted = model_filter.lower()
                matched = [
                    r
                    for r in rows
                    if str(r["model_id"]).lower() == wanted
                    or wanted in [str(n).lower() for n in r["model_names"]]
                ]
                if rows and not matched:
                    return self._no_screen_for_model(model_filter, symbol, rows)
                by_id = {r["model_id"]: r["model_name"] for r in matched}
                if len(by_id) > 1:
                    return {
                        "status": "error",
                        "error": (
                            f"The model name '{model_filter}' belongs to more than "
                            "one screened model: "
                            + ", ".join(f"{n} ({i})" for i, n in sorted(by_id.items()))
                            + ". Pass the model_id of the one you mean."
                        ),
                    }

            page = matched[offset : offset + limit]
            has_more = offset + len(page) < len(matched)
            if not rows:
                note = (
                    f"{symbol} is in the gene catalog and has no CRISPR knockout "
                    "record. A gene that the screening libraries do not target "
                    "has none. This is not a measurement, so it does not show "
                    "that the gene is non-essential."
                )
            else:
                note = (
                    "One row per screen of a model, most dependent first. "
                    "bf_scaled is the scaled Bayes factor: below 0 the knockout "
                    "causes a significant loss of fitness in that model "
                    "(loss_of_fitness true), 0 or above it does not. fc_clean_qn "
                    "is the corrected log fold change of the guides: more "
                    "negative is stronger depletion. These are Sanger-pipeline "
                    "scores, not the Chronos gene effect of depmap.org, so the "
                    "-0.5 Chronos threshold does not apply. A model screened by "
                    "both Sanger and Broad has two rows."
                )
            if matched and model_filter:
                model_id, model_name = matched[0]["model_id"], matched[0]["model_name"]
                if model_filter.lower() not in (
                    str(model_id).lower(),
                    str(model_name).lower(),
                ):
                    # e.g. 'MM1' is one of the other names of MONO-MAC-1.
                    note = (
                        f"model_id '{model_filter}' matched {model_name} "
                        f"({model_id}) by one of its other names. Check that it "
                        "is the cell line you mean. " + note
                    )
            data.update(
                {
                    "model_filter": model_filter or None,
                    "scores": [
                        {k: v for k, v in r.items() if k != "model_names"} for r in page
                    ],
                    "count": len(page),
                    "total_scores": len(matched),
                    "offset": offset,
                    "limit": limit,
                    "returned": len(page),
                    "has_more": has_more,
                    "next_offset": offset + len(page) if has_more else None,
                    "note": note,
                }
            )
            return {"status": "success", "data": data}
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DepMap API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"DepMap API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}

    def _no_screen_for_model(
        self, model_filter: str, symbol: str, rows: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Explain a model filter that matches none of the gene's screens.

        An unknown model and a real model without a screen would both give an
        empty list. A model id is looked up, so the two get different answers.
        """
        hint = "DepMap_search_cell_lines finds the model_id of a cell line."
        screens = len(rows)
        if re.fullmatch(r"SIDM\d+", model_filter, flags=re.IGNORECASE):
            model_id = model_filter.upper()
            response = self._get(
                f"{DEPMAP_BASE_URL}/models/{model_id}",
                {"fields[model]": "names,crispr_ko_available"},
            )
            # An unknown model id answers HTTP 200 with {"data": null}.
            model = None
            if response.status_code != 404:
                response.raise_for_status()
                model = response.json().get("data")
            if not isinstance(model, dict):
                return {
                    "status": "error",
                    "error": f"DepMap has no model with the id {model_id}. {hint}",
                }
            attrs = model.get("attributes") or {}
            names = attrs.get("names") or []
            return {
                "status": "success",
                "data": {
                    "gene_symbol": symbol,
                    "model_filter": model_id,
                    "scores": [],
                    "count": 0,
                    "total_scores": 0,
                    "returned": 0,
                    "has_more": False,
                    "next_offset": None,
                    "note": (
                        f"Model {model_id}"
                        + (f" ({names[0]})" if names else "")
                        + f" has no CRISPR knockout record for {symbol}. "
                        f"crispr_ko_available for this model is "
                        f"{attrs.get('crispr_ko_available')}. {screens} screens "
                        f"of other models have a score for {symbol}."
                    ),
                },
            }
        # A name that matches only without punctuation ('HCT116' for
        # 'HCT-116') is named, not used: two models can share that key
        # ('TT' and 'T-T' are different cell lines).
        key = _model_key(model_filter)
        similar = sorted(
            {
                (str(name), str(r["model_id"]))
                for r in rows
                for name in r["model_names"]
                if _model_key(name) == key
            }
        )
        suggestion = ""
        if similar:
            suggestion = (
                " Screened models with a similar name: "
                + ", ".join(f"'{name}' ({model_id})" for name, model_id in similar)
                + ". Check that it is the same cell line, then pass its model_id."
            )
        return {
            "status": "error",
            "error": (
                f"No CRISPR knockout record of {symbol} is for a model named "
                f"'{model_filter}'. The model was not screened, or this is not "
                f"a DepMap model name.{suggestion} {hint}"
            ),
        }

    def _search_genes(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Search for genes in DepMap by symbol.

        Returns the genes whose symbol is, or starts with, the query.
        """
        query = arguments.get("query")

        if not query:
            return {"status": "error", "error": "query parameter is required"}

        try:
            # One request with the API's own case-insensitive prefix filter on
            # `symbol`. The catalogue used to be binary-searched, page by page,
            # because filter[gene] does not work ("GeneSchema has no attribute
            # gene"); the attribute is called symbol. That took ~7 requests of
            # up to 1000 full records, and with the API's random stalls (see
            # _get) most searches failed.
            escaped = re.sub(r"([\\%_])", r"\\\1", str(query).strip())
            params = {
                "filter": json.dumps(
                    [{"name": "symbol", "op": "ilike", "val": f"{escaped}%"}]
                ),
                "fields[gene]": _GENE_FIELDS,
                "sort": "symbol",
                "page[size]": 1000,
                "page[number]": 1,
            }
            query_upper = str(query).strip().upper()
            page_items = []
            while True:
                response = self._get(f"{DEPMAP_BASE_URL}/genes", params)
                response.raise_for_status()
                payload = response.json()
                items = payload.get("data") or []
                page_items.extend(items)
                total = (payload.get("meta") or {}).get("count") or 0
                if not items or len(page_items) >= total:
                    break
                params["page[number]"] += 1

            genes = []
            for item in page_items:
                attrs = item.get("attributes", {})
                symbol = attrs.get("symbol", "")
                # Check for exact or prefix match
                if symbol.upper() == query_upper or symbol.upper().startswith(
                    query_upper
                ):
                    genes.append(
                        {
                            "gene_id": item.get("id"),
                            "symbol": symbol,
                            "name": attrs.get("name"),
                            "hgnc_id": attrs.get("hgnc_id"),
                            "ensembl_id": attrs.get("ensembl_gene_id"),
                            "exact_match": (symbol.upper() == query_upper),
                            # The tool's description says it returns "gene IDs
                            # and annotations" and returned the ids alone.
                            # hgnc_status is the one that can mislead: a
                            # withdrawn or merged symbol resolves silently,
                            # and the caller has no way to see that the
                            # symbol they searched is no longer the current
                            # one. location is the cytogenetic locus, and
                            # method_of_action is what a target-validation
                            # question asks after essentiality.
                            "hgnc_status": attrs.get("hgnc_status"),
                            "location": attrs.get("location"),
                            "method_of_action": attrs.get("method_of_action"),
                            "hgnc_merge_comment": attrs.get("hgnc_merge_comment"),
                        }
                    )

            # Sort: exact matches first
            genes.sort(
                key=lambda g: (
                    not g["exact_match"],
                    g.get("symbol", ""),
                )
            )

            if not genes:
                return {
                    "status": "success",
                    "data": {
                        "query": query,
                        "genes": [],
                        "count": 0,
                        "note": (
                            f"No gene symbol in the DepMap catalogue "
                            f"starts with '{query}'. Check that it is the "
                            "current HGNC symbol; ids are not searched."
                        ),
                    },
                }

            total_matches = len(genes)
            limit = max(1, min(int(arguments.get("limit", 20)), 500))
            offset = max(0, int(arguments.get("offset", 0)))
            page_genes = genes[offset : offset + limit]
            has_more = offset + len(page_genes) < total_matches

            return {
                "status": "success",
                "data": {
                    "query": query,
                    "genes": page_genes,
                    "count": len(page_genes),
                    "total_genes": total_matches,
                    "offset": offset,
                    "limit": limit,
                    "returned": len(page_genes),
                    "has_more": has_more,
                    "next_offset": offset + len(page_genes) if has_more else None,
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DepMap API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {
                "status": "error",
                "error": f"DepMap API request failed: {str(e)}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error: {str(e)}",
            }

    def _get_drug_response(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """
        Get drug sensitivity data for cell lines.

        Returns IC50/AUC values for drug-cell line combinations.
        """
        drug_name = arguments.get("drug_name")
        model_id = arguments.get("model_id")

        if not drug_name and not model_id:
            return {
                "status": "error",
                "error": "Either drug_name or model_id is required",
            }

        try:
            # Query drugs endpoint
            url = f"{DEPMAP_BASE_URL}/drugs"
            params = {"page[size]": 20}

            if drug_name:
                params["filter[drug]"] = f"drug_name:{drug_name}"

            response = self._get(url, params)
            response.raise_for_status()
            data = response.json()

            drugs = []
            for item in data.get("data", []):
                attrs = item.get("attributes", {})
                drugs.append(
                    {
                        "drug_id": item.get("id"),
                        "drug_name": attrs.get("drug_name"),
                        "synonyms": attrs.get("synonyms"),
                        "targets": attrs.get("targets"),
                        "target_pathway": attrs.get("target_pathway"),
                    }
                )

            return {
                "status": "success",
                "data": {
                    "query": drug_name or model_id,
                    "drugs": drugs,
                    "count": len(drugs),
                    "note": "Drug sensitivity data (IC50, AUC) available through DepMap portal.",
                },
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"DepMap API timeout after {self.timeout}s",
            }
        except requests.exceptions.RequestException as e:
            return {"status": "error", "error": f"DepMap API request failed: {str(e)}"}
        except Exception as e:
            return {"status": "error", "error": f"Unexpected error: {str(e)}"}
