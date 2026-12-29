"""
ImmPort immunology database search tool for ToolUniverse.

Provides search for ImmPort studies (vaccine trials, flow cytometry, ELISPOT,
RNA-seq, clinical immunology data) using the public Elasticsearch-based API.

API: https://www.immport.org/data/query/api/search/study
No authentication required for study search.
"""

import requests
from typing import Any

from .base_tool import BaseTool
from .species_forms import SCIENTIFIC, species_params
from .tool_registry import register_tool


IMMPORT_SEARCH_URL = "https://www.immport.org/data/query/api/search/study"

# ImmPort's search API filters on disease, assay and research focus itself --
# the query parameters are camelCase, while the Elasticsearch aggregations that
# list the allowed values are snake_case. Measured live on 2026-12-29 for
# term=influenza: no filter 507 studies, researchFocus="Vaccine Response" 227,
# conditionOrDisease=influenza 345, assayMethod=ELISPOT 46, and the filters
# combine (conditionOrDisease=influenza + assayMethod=ELISPOT -> 30).
#
# These three used to be applied here instead, over the first `limit * 3` raw
# hits, which left `total_matches` describing the unfiltered keyword search:
# assay_method="ELISPOT" answered "total_matches": 507 beside 3 studies when
# ImmPort's own answer is 46.
#
# Mapping: tool argument -> (query parameter, aggregation name).
_SERVICE_FILTERS = {
    "condition_or_disease": ("conditionOrDisease", "condition_or_disease"),
    "assay_method": ("assayMethod", "assay_method"),
    "research_focus": ("researchFocus", "research_focus"),
}


def _drop_all_null(record: dict) -> dict:
    """A list ImmPort filled with nothing but nulls, read as an empty list.

    ImmPort's search index writes a multi-valued field it has no value for as
    a one-element list holding null, not as an absent field: ``race``,
    ``gender`` and ``ethnicity`` all come back as ``[None]`` on studies that
    record no demographics (measured on SDY1, SDY2 and SDY3). The schema
    declares these as lists of strings, so the null reached the caller as a
    member of a distribution it is not a member of.

    Only a list whose every element is null is emptied. A list that mixes real
    values with nulls is left alone, because two such lists can be positional
    -- ``arm_names`` against ``arm_accessions`` -- and dropping an element from
    one of them would shift it against the other.
    """
    out = {}
    for key, value in record.items():
        if isinstance(value, list) and value and all(v is None for v in value):
            out[key] = []
        else:
            out[key] = value
    return out


@register_tool("ImmPortTool")
class ImmPortTool(BaseTool):
    """
    Tool for searching ImmPort, the NIAID-funded immunology database with
    900+ open studies covering vaccine trials, flow cytometry, ELISPOT,
    RNA-seq, and clinical immunology data.

    No authentication required for study search.
    """

    def __init__(self, tool_config: dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "search_studies")

    @species_params(species=SCIENTIFIC)
    def run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            if self.operation == "search_studies":
                return self._search_studies(arguments)
            return {
                "status": "error",
                "error": f"Unknown operation: {self.operation}",
            }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"ImmPort API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {
                "status": "error",
                "error": "Failed to connect to ImmPort API",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def _resolve_filter_values(
        self, base_params: dict[str, Any], requested: dict[str, str]
    ):
        """Turn each substring filter into the ImmPort values it matches.

        ImmPort's filter parameters match a facet value exactly (case
        ignored): ``conditionOrDisease=Influ`` answers 0 where
        ``conditionOrDisease=influenza`` answers 345. The documented behaviour
        of these arguments is a substring match, so the substring is resolved
        against the facet list the search response carries -- which is complete
        for this query (``sum_other_doc_count`` is 0 on every one of the three)
        -- and every matching value is sent. Repeating the parameter is an OR:
        influenza + "swine influenza" answers 360 against 345 and 26.

        Returns ``(resolved, None)``, or ``({}, answer)`` when a filter value
        matches nothing in ImmPort's vocabulary, so "no such assay" is not
        reported as "no studies".
        """
        if not requested:
            return {}, None

        resp = requests.get(
            IMMPORT_SEARCH_URL,
            params={**base_params, "pageSize": 0, "fromRecord": 0},
            headers={"Accept": "application/json"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        aggregations = resp.json().get("aggregations") or {}

        resolved: dict[str, list[str]] = {}
        for name, value in requested.items():
            param, agg_name = _SERVICE_FILTERS[name]
            buckets = (aggregations.get(agg_name) or {}).get("buckets") or []
            known = [b.get("key") for b in buckets if b.get("key")]
            matches = [key for key in known if value.lower() in key.lower()]
            if not matches:
                return {}, {
                    "status": "error",
                    "error": (
                        f"{name}={value!r} matches none of the "
                        f"{len(known)} values ImmPort records for studies "
                        f"matching this query."
                    ),
                    "parameter": name,
                    "available_values": sorted(known),
                }
            resolved[param] = matches
        return resolved, None

    def _search_studies(self, arguments: dict[str, Any]) -> dict[str, Any]:
        """Search ImmPort studies by keyword with optional filters."""
        query = arguments.get("query") or arguments.get("term", "")
        if not query:
            return {"status": "error", "error": "query parameter is required"}

        # ImmPort's search API parses Lucene-style operators, so an embedded
        # hyphen ("PD-1", "COVID-19", "CTLA-4") is read as a NOT operator and
        # rejected with HTTP 400. Treat the input as plain keywords by turning
        # hyphens into spaces (e.g. "PD-1" -> "PD 1").
        query = query.replace("-", " ")

        species = arguments.get("species")
        limit = max(1, min(int(arguments.get("limit") or 10), 100))
        from_record = max(0, int(arguments.get("from_record") or 0))

        base_params: dict[str, Any] = {"term": query}
        if species:
            base_params["species"] = species

        requested = {
            name: str(arguments.get(name)).strip()
            for name in _SERVICE_FILTERS
            if arguments.get(name)
        }
        resolved, unmatched = self._resolve_filter_values(base_params, requested)
        if unmatched is not None:
            return unmatched

        params = dict(base_params)
        params.update({"pageSize": limit, "fromRecord": from_record})
        for param, values in resolved.items():
            params[param] = values

        resp = requests.get(
            IMMPORT_SEARCH_URL,
            params=params,
            headers={"Accept": "application/json"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        data = resp.json()

        hits_data = data.get("hits", {})
        total = hits_data.get("total", {}).get("value", 0)
        raw_hits = hits_data.get("hits", [])
        next_from_record = from_record + len(raw_hits)
        if next_from_record >= total or not raw_hits:
            next_from_record = None

        filtered = [hit.get("_source", {}) for hit in raw_hits]

        studies = [
            {
                "study_accession": src.get("study_accession"),
                "title": src.get("brief_title"),
                "brief_description": src.get("brief_description"),
                "condition_or_disease": src.get("condition_or_disease"),
                "research_focus": src.get("research_focus"),
                "species": src.get("species"),
                "assay_methods": src.get("assay_method"),
                "assay_method_counts": src.get("assay_method_count"),
                "biosample_types": src.get("biosample_type"),
                "actual_enrollment": src.get("actual_enrollment"),
                "age_range": src.get("age_range"),
                # The unit for age_range. "40.0-40.0" is unreadable without it;
                # ImmPort sends "Years" (or "Months"/"Days" for paediatric
                # cohorts) and the wrapper dropped it, leaving a bare number.
                "age_unit": src.get("age_unit"),
                "gender_included": src.get("gender_included"),
                # The demographics of the enrolled subjects. gender_included is
                # a one-word summary ("Female"); these are the actual subject
                # sex, race and ethnicity distributions, which for clinical
                # immunology/vaccine studies are substantive study metadata.
                "gender": src.get("gender"),
                "race": src.get("race"),
                "ethnicity": src.get("ethnicity"),
                # The study arms -- the cohorts/treatment groups the study is
                # organised into ("Donors", "Vaccinated", "Placebo"). For a
                # vaccine trial this is the structure of the study, and the
                # accessions are the join key to ImmPort's arm-level data.
                "arm_names": src.get("arm_name"),
                "arm_accessions": src.get("arm_accession"),
                # Whether the study is a controlled study, and the link out to
                # its ClinicalTrials.gov registration -- the join key to the
                # trial registry beside the clinical_trial Y/N flag.
                "controlled_study": src.get("controlled_study"),
                "clinicaltrials_links": src.get("clinicaltrials_link"),
                # What kinds of data the study holds beyond assays: whether it
                # has lab tests and assessments. The analyte list names which
                # markers were measured, with per-marker counts ("CD8 (15)").
                "has_lab_test": src.get("has_lab_test"),
                "has_assessment": src.get("has_assessment"),
                "analyte_preferred_counts": src.get("analyte_preferred_count"),
                "pubmed_ids": src.get("pubmed_id"),
                "doi": src.get("doi"),
                "program_name": src.get("program_name"),
                # The funding behind the study -- grant name and the external
                # grant id (e.g. an NIH award number), the provenance of a
                # NIAID-funded resource.
                "contract_grant_names": src.get("contract_grant_name"),
                "contract_grant_external_ids": src.get("contract_grant_external_id"),
                "study_pi": src.get("study_pi"),
                "clinical_trial": src.get("clinical_trial"),
                "latest_data_release_date": src.get("latest_data_release_date"),
            }
            for src in filtered
        ]
        studies = [_drop_all_null(study) for study in studies]

        return {
            "status": "success",
            "data": studies,
            "metadata": {
                "total_matches": total,
                "returned": len(studies),
                "raw_returned": len(raw_hits),
                "from_record": from_record,
                "has_more": next_from_record is not None,
                "next_from_record": next_from_record,
                "query": query,
                "filters_applied": {
                    k: v for k, v in {**requested, "species": species}.items() if v
                },
                # What each substring filter resolved to in ImmPort's own
                # vocabulary, and which query parameter carried it. Everything
                # here was applied by the service, so total_matches counts the
                # filtered set rather than the keyword search behind it.
                "filters_sent_to_service": resolved,
                "filter_scope": "service_side",
                "source": "ImmPort (www.immport.org)",
            },
        }
