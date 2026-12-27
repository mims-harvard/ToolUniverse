# progenetix_tool.py
"""
Progenetix Beacon v2 API tool for ToolUniverse.

Progenetix is a cancer genomics resource providing genome-wide
copy number variation (CNV) profiles from over 100,000 tumor samples.
It implements the GA4GH Beacon v2 protocol for querying cancer
genomics data by disease type, genomic region, or sample characteristics.

API: https://beacon.progenetix.org/beacon/
No authentication required. Free public access.
"""

import requests
from typing import Dict, Any
from .base_tool import BaseTool
from .tool_registry import register_tool

PROGENETIX_BASE_URL = "https://beacon.progenetix.org/beacon"
PROGENETIX_SERVICES_URL = "https://progenetix.org/services"


@register_tool("ProgenetixTool")
class ProgenetixTool(BaseTool):
    """
    Tool for querying the Progenetix cancer CNV database via GA4GH Beacon v2.

    Progenetix contains genome-wide CNV profiles from 100,000+ tumor samples
    across hundreds of cancer types, classified using NCIt ontology codes.

    No authentication required.
    """

    def __init__(self, tool_config: Dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.endpoint = fields.get("endpoint", "biosamples")

    def run(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the Progenetix Beacon API call."""
        try:
            return self._query(arguments)
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"Progenetix API request timed out after {self.timeout} seconds",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to Progenetix API. Check network connectivity.",
            }
        except requests.exceptions.HTTPError as e:
            return {
                "status": "error",
                "error": f"Progenetix API HTTP error: {e.response.status_code}",
            }
        except Exception as e:
            return {
                "status": "error",
                "error": f"Unexpected error querying Progenetix: {str(e)}",
            }

    def _query(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Route to appropriate Progenetix endpoint."""
        if self.endpoint == "biosamples":
            return self._get_biosamples(arguments)
        elif self.endpoint == "individuals":
            return self._get_individuals(arguments)
        elif self.endpoint == "filtering_terms":
            return self._get_filtering_terms(arguments)
        elif self.endpoint == "cohorts":
            return self._get_cohorts(arguments)
        elif self.endpoint == "cnv_search":
            return self._cnv_search(arguments)
        elif self.endpoint == "interval_frequencies":
            return self._get_interval_frequencies(arguments)
        else:
            return {"status": "error", "error": f"Unknown endpoint: {self.endpoint}"}

    @staticmethod
    def _format_external_references(references):
        """Keep the complete Beacon reference payload fields used in live data.

        Progenetix biosamples commonly use ``description`` and ``reference``
        (URL), while individuals commonly use ``notes``. The former formatter
        only looked for ``label``, silently turning those useful fields into
        null values.
        """
        return [
            {
                "id": reference.get("id"),
                "label": reference.get("label"),
                "description": reference.get("description"),
                "reference": reference.get("reference"),
                "notes": reference.get("notes"),
            }
            for reference in (references or [])
            if isinstance(reference, dict)
        ]

    @staticmethod
    def _biosample_classification(s):
        """The cancer-classification, tissue and provenance fields a Beacon
        biosample carries beyond its histology label.

        Both biosample projections (``_get_biosamples`` and ``_cnv_search``)
        hit the same ``/biosamples`` endpoint and had each kept a different
        hand-picked subset, dropping the ICD-O morphology/topography codes
        (the sample's coded diagnosis), ``sampleOriginDetail`` (the actual
        tissue of origin -- the generic ``sampleOriginType`` ``"specimen from
        organism"`` was kept while the UBERON tissue was not), the
        ``individualId`` that joins a sample to ``search_individuals``, and
        the cohort membership. This returns them once so the two siblings stay
        consistent.
        """
        return {
            "icdo_morphology": (s.get("icdoMorphology") or {}).get("label"),
            "icdo_morphology_id": (s.get("icdoMorphology") or {}).get("id"),
            "icdo_topography": (s.get("icdoTopography") or {}).get("label"),
            "icdo_topography_id": (s.get("icdoTopography") or {}).get("id"),
            "sample_origin_detail": (s.get("sampleOriginDetail") or {}).get("label"),
            "sample_origin_detail_id": (s.get("sampleOriginDetail") or {}).get("id"),
            "individual_id": s.get("individualId"),
            "cohorts": [
                {"id": cohort.get("id"), "label": cohort.get("label")}
                for cohort in (s.get("cohorts") or [])
                if isinstance(cohort, dict)
            ],
        }

    def _get_biosamples(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search biosamples (tumor samples) by NCIt disease code or other filters."""
        filters = arguments.get("filters", "")
        if not filters:
            return {
                "status": "error",
                "error": "filters parameter is required. Use NCIt codes like 'NCIT:C3058' (Glioblastoma) or 'NCIT:C4017' (Breast Cancer).",
            }

        limit = arguments.get("limit", 10)
        params = {"filters": filters, "limit": limit}
        skip = arguments.get("skip", None)
        if skip is not None:
            params["skip"] = skip

        url = f"{PROGENETIX_BASE_URL}/biosamples"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        resp_data = response.json()

        result_sets = resp_data.get("response", {}).get("resultSets", [])
        samples = []
        total_count = 0

        for rs in result_sets:
            total_count += rs.get("resultsCount", 0)
            for s in rs.get("results", []):
                external_references = self._format_external_references(
                    s.get("externalReferences")
                )
                sample = {
                    "id": s.get("id"),
                    "biosample_status": s.get("biosampleStatus", {}).get("label"),
                    "histological_diagnosis": s.get("histologicalDiagnosis", {}).get(
                        "label"
                    ),
                    "histological_diagnosis_id": s.get("histologicalDiagnosis", {}).get(
                        "id"
                    ),
                    "pathological_stage": s.get("pathologicalStage", {}).get("label"),
                    # TNM is three findings, not one: T, N and M are
                    # separate codes and the row kept the first label it
                    # found. A sample staged T2 N1 M0 came back as "T2".
                    "pathological_tnm": s.get("pathologicalTnmFinding", [{}])[0].get(
                        "label"
                    )
                    if s.get("pathologicalTnmFinding")
                    else None,
                    "pathological_tnm_findings": [
                        {"id": finding.get("id"), "label": finding.get("label")}
                        for finding in (s.get("pathologicalTnmFinding") or [])
                        if isinstance(finding, dict)
                    ],
                    "pathological_stage_id": (s.get("pathologicalStage") or {}).get(
                        "id"
                    ),
                    "biosample_status_id": (s.get("biosampleStatus") or {}).get("id"),
                    "sample_origin_type_id": (s.get("sampleOriginType") or {}).get(
                        "id"
                    ),
                    "sample_origin_type": s.get("sampleOriginType", {}).get("label"),
                    **self._biosample_classification(s),
                    "external_references": external_references,
                    "external_references_count": len(external_references),
                }
                samples.append(sample)

        skip = int(skip or 0)
        has_more = skip + len(samples) < total_count

        return {
            "status": "success",
            "data": {
                "filters": filters,
                "total_count": total_count,
                "returned_count": len(samples),
                "skip": skip,
                "limit": int(limit),
                "has_more": has_more,
                "next_skip": skip + len(samples) if has_more else None,
                "biosamples": samples,
            },
            "metadata": {
                "source": "Progenetix Beacon v2",
                "query_filters": filters,
            },
        }

    def _get_individuals(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search individuals (patients) by NCIt disease code or other filters."""
        filters = arguments.get("filters", "")
        if not filters:
            return {
                "status": "error",
                "error": "filters parameter is required. Use NCIt codes like 'NCIT:C9145' (AML) or 'NCIT:C3058' (Glioblastoma).",
            }

        limit = arguments.get("limit", 10)
        skip = arguments.get("skip", 0)
        params = {"filters": filters, "limit": limit, "skip": skip}

        url = f"{PROGENETIX_BASE_URL}/individuals"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        resp_data = response.json()

        result_sets = resp_data.get("response", {}).get("resultSets", [])
        individuals = []
        total_count = 0

        for rs in result_sets:
            total_count += rs.get("resultsCount", 0)
            for ind in rs.get("results", []):
                external_references = self._format_external_references(
                    ind.get("externalReferences")
                )
                # A Beacon individual carries its diagnosis under `diseases`
                # (a list), not `indexDisease`; the old key never existed in
                # the live response, so diagnosis and onset came back null on
                # every patient though the API states them. `vitalStatus` --
                # alive or dead, the clinical outcome -- was dropped outright.
                diseases = ind.get("diseases") or []
                index_disease = diseases[0] if diseases else {}
                disease_code = index_disease.get("diseaseCode") or {}
                disease_stage = index_disease.get("stage") or {}
                individual = {
                    "id": ind.get("id"),
                    "sex": (ind.get("sex") or {}).get("label"),
                    "index_disease": disease_code.get("label"),
                    "index_disease_id": disease_code.get("id"),
                    "onset_age": (index_disease.get("onset") or {}).get("age"),
                    "disease_stage": disease_stage.get("label"),
                    "disease_stage_id": disease_stage.get("id"),
                    "vital_status": (ind.get("vitalStatus") or {}).get("status"),
                    "external_references": external_references,
                    "external_references_count": len(external_references),
                }
                individuals.append(individual)

        skip = int(skip or 0)
        has_more = skip + len(individuals) < total_count

        return {
            "status": "success",
            "data": {
                "filters": filters,
                "total_count": total_count,
                "returned_count": len(individuals),
                "skip": skip,
                "limit": int(limit),
                "has_more": has_more,
                "next_skip": skip + len(individuals) if has_more else None,
                "individuals": individuals,
            },
            "metadata": {
                "source": "Progenetix Beacon v2",
                "query_filters": filters,
            },
        }

    def _get_filtering_terms(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List available filtering terms (ontology codes) in Progenetix."""
        prefixes = arguments.get("prefixes", "NCIT")
        limit = arguments.get("limit", 25)
        offset = arguments.get("offset", 0)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }

        # The endpoint currently returns the full term catalog regardless of
        # limit. Do not send a page-size value that could make local offsets
        # incomplete if upstream starts honoring it later.
        params = {"prefixes": prefixes}

        url = f"{PROGENETIX_BASE_URL}/filtering_terms"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        resp_data = response.json()

        filtering_terms = resp_data.get("response", {}).get("filteringTerms", [])
        # Filter client-side by prefix (API does not reliably honor this param)
        if prefixes:
            prefix_upper = prefixes.upper()
            filtering_terms = [
                ft
                for ft in filtering_terms
                if str(ft.get("id", "")).upper().startswith(prefix_upper + ":")
            ]
        terms = [
            {
                "id": ft.get("id"),
                "label": ft.get("label"),
                "count": ft.get("count"),
                "type": ft.get("type"),
            }
            for ft in filtering_terms[offset : offset + limit]
        ]
        next_offset = offset + len(terms)
        has_more = next_offset < len(filtering_terms)

        return {
            "status": "success",
            "data": {
                "prefixes": prefixes,
                "total_terms": len(filtering_terms),
                "returned": len(terms),
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "result_set_complete": offset == 0
                and len(terms) == len(filtering_terms),
                "terms": terms,
            },
            "metadata": {
                "source": "Progenetix Beacon v2",
                "query_prefixes": prefixes,
            },
        }

    def _get_cohorts(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """List available cohorts in Progenetix."""
        limit = arguments.get("limit", 10)
        offset = arguments.get("offset", 0)
        if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
            return {"status": "error", "error": "limit must be a positive integer"}
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return {
                "status": "error",
                "error": "offset must be a non-negative integer",
            }

        url = f"{PROGENETIX_BASE_URL}/cohorts"
        response = requests.get(url, timeout=self.timeout)
        response.raise_for_status()
        resp_data = response.json()

        collections = resp_data.get("response", {}).get("collections", [])
        cohorts = []
        for c in collections[offset : offset + limit]:
            cohorts.append(
                {
                    "id": c.get("id"),
                    "name": c.get("name"),
                    "cohort_size": c.get("cohortSize"),
                    "cohort_type": c.get("cohortType"),
                    "data_types": [dt.get("id") for dt in c.get("cohortDataTypes", [])],
                    # What the collection IS and when it last changed. A list
                    # of ids, names and sizes cannot be chosen between, and
                    # `reference` is the paper or portal the cohort comes
                    # from.
                    "entity": c.get("entity"),
                    "reference": c.get("reference"),
                    "updated": c.get("updated"),
                    "description": c.get("description"),
                    "cohort_design": c.get("cohortDesign"),
                }
            )

        next_offset = offset + len(cohorts)
        has_more = next_offset < len(collections)
        return {
            "status": "success",
            "data": {
                "total_cohorts": len(collections),
                "returned": len(cohorts),
                "offset": offset,
                "limit": limit,
                "has_more": has_more,
                "next_offset": next_offset if has_more else None,
                "result_set_complete": offset == 0 and len(cohorts) == len(collections),
                "cohorts": cohorts,
            },
            "metadata": {
                "source": "Progenetix Beacon v2",
            },
        }

    def _cnv_search(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Search for biosamples with CNVs in a specific genomic region."""
        filters = arguments.get("filters", "")
        reference_name = arguments.get("reference_name", "")
        start = arguments.get("start")
        end = arguments.get("end")
        variant_type = arguments.get("variant_type", "")

        if not reference_name or start is None or end is None:
            return {
                "status": "error",
                "error": "reference_name, start, and end are required. Example: reference_name='refseq:NC_000007.14', start=55019017, end=55211628",
            }

        limit = arguments.get("limit", 10)
        params = {
            "referenceName": reference_name,
            "start": start,
            "end": end,
            "limit": limit,
        }
        if variant_type:
            params["variantType"] = variant_type
        if filters:
            params["filters"] = filters

        url = f"{PROGENETIX_BASE_URL}/biosamples"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        resp_data = response.json()

        result_sets = resp_data.get("response", {}).get("resultSets", [])
        samples = []
        total_count = 0

        for rs in result_sets:
            total_count += rs.get("resultsCount", 0)
            for s in rs.get("results", []):
                external_references = self._format_external_references(
                    s.get("externalReferences")
                )
                sample = {
                    "id": s.get("id"),
                    "biosample_status": s.get("biosampleStatus", {}).get("label"),
                    "histological_diagnosis": s.get("histologicalDiagnosis", {}).get(
                        "label"
                    ),
                    "histological_diagnosis_id": s.get("histologicalDiagnosis", {}).get(
                        "id"
                    ),
                    "external_references": external_references,
                    "external_references_count": len(external_references),
                    # cohorts, the ICD-O codes, tissue of origin and the
                    # individual join key. A CNV search answers samples from
                    # several collations at once, and which study a sample
                    # came from is how its CNV is read.
                    **self._biosample_classification(s),
                    "pathological_stage": (s.get("pathologicalStage") or {}).get(
                        "label"
                    ),
                    "sample_origin_type": (s.get("sampleOriginType") or {}).get(
                        "label"
                    ),
                }
                samples.append(sample)

        return {
            "status": "success",
            "data": {
                "region": f"{reference_name}:{start}-{end}",
                "variant_type": variant_type or "any",
                "filters": filters or "none",
                "total_count": total_count,
                "returned_count": len(samples),
                "biosamples": samples,
            },
            "metadata": {
                "source": "Progenetix Beacon v2",
                "query_region": f"{reference_name}:{start}-{end}",
            },
        }

    def _get_interval_frequencies(self, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Genome-wide aggregate CNV frequency profile per cancer type.

        Returns, for each genomic interval bin (cytoband), the gain and loss
        frequency aggregated across all samples of a Progenetix collation
        (selected by NCIt code). This is the signature Progenetix output.
        """
        filters = arguments.get("filters", "")
        if not filters:
            return {
                "status": "error",
                "error": "filters parameter is required. Use NCIt codes like 'NCIT:C3058' (Glioblastoma) or 'NCIT:C4017' (Breast Ductal Carcinoma).",
            }

        dataset_ids = arguments.get("dataset_ids", "progenetix")
        params = {"datasetIds": dataset_ids, "filters": filters}

        url = f"{PROGENETIX_SERVICES_URL}/intervalFrequencies/"
        response = requests.get(url, params=params, timeout=self.timeout)
        response.raise_for_status()
        resp_data = response.json()

        results = resp_data.get("response", {}).get("results", []) or []
        if not results:
            return {
                "status": "success",
                "data": {
                    "filters": filters,
                    "sample_count": 0,
                    "interval_count": 0,
                    "intervals": [],
                },
                "metadata": {
                    "source": "Progenetix intervalFrequencies",
                    "query_filters": filters,
                    "note": "No collation found for the supplied filter code.",
                },
            }

        result = results[0]
        raw_intervals = result.get("intervalFrequencies", []) or []

        # Optional cap on the number of interval bins returned.
        max_intervals = arguments.get("max_intervals")
        intervals_slice = raw_intervals
        if max_intervals is not None:
            try:
                intervals_slice = raw_intervals[: max(1, int(max_intervals))]
            except (TypeError, ValueError):
                intervals_slice = raw_intervals

        intervals = [
            {
                "no": iv.get("no"),
                # The interval's own id, which is how a bin is referred to
                # between calls: `no` is its position in this response.
                "id": iv.get("id"),
                "reference_name": iv.get("referenceName"),
                "cytobands": iv.get("cytobands"),
                "start": iv.get("start"),
                "end": iv.get("end"),
                "size": iv.get("size"),
                "gain_frequency": iv.get("gainFrequency"),
                "loss_frequency": iv.get("lossFrequency"),
                "gain_hlfrequency": iv.get("gainHlfrequency"),
                "loss_hlfrequency": iv.get("lossHlfrequency"),
            }
            for iv in intervals_slice
        ]

        return {
            "status": "success",
            "data": {
                "filters": filters,
                "label": result.get("label"),
                "group_id": result.get("groupId"),
                "dataset_id": result.get("datasetId"),
                "sample_count": result.get("sampleCount", 0),
                "interval_count": len(raw_intervals),
                "returned_interval_count": len(intervals),
                "intervals": intervals,
            },
            "metadata": {
                "source": "Progenetix intervalFrequencies",
                "query_filters": filters,
            },
        }
