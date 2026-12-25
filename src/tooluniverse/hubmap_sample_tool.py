# hubmap_sample_tool.py
"""
HuBMAP Sample/Donor spatial-context tool for ToolUniverse.

Complements the existing HuBMAPTool (dataset-level search) by exposing the
*biospecimen* layer of the Human BioMolecular Atlas Program: the physical
tissue Samples (anatomical blocks, sections, organs, suspensions) and the
human Donors they come from.

The standout content here is RUI (Registration User Interface) spatial
registration: tissue blocks/sections registered into the HuBMAP Common
Coordinate Framework (CCF) carry a `rui_location` JSON object with the
3-D dimensions, placement target reference organ, and CCF/UBERON
`ccf_annotations` describing exactly which anatomical structures the
specimen overlaps. None of the dataset-level tools surface this, nor the
UMLS-coded donor demographics (age / sex / race / BMI).

APIs (no authentication required for public entities):
- Search API: https://search.api.hubmapconsortium.org/v3/search  (Elasticsearch)

Operations:
- search_samples : find tissue Samples by organ code + sample_category, with
                   RUI spatial-registration flag.
- get_sample     : full Sample record including parsed rui_location (CCF
                   placement, dimensions, UBERON annotations) and donor link.
- search_donors  : find human Donors, with normalized demographics
                   (age / sex / race / BMI from metadata.organ_donor_data).
"""

import json
import requests
from typing import Any

from .base_tool import BaseTool
from .tool_registry import register_tool


HUBMAP_SEARCH_URL = "https://search.api.hubmapconsortium.org/v3/search"

# 2-letter organ codes used by HuBMAP origin_samples.organ, from
# https://ontology.api.hubmapconsortium.org/organs?application_context=HUBMAP
ORGAN_CODE_NAMES = {
    "AD": "Adipose Tissue",
    "BL": "Bladder",
    "BD": "Blood",
    "BV": "Blood Vasculature",
    "BM": "Bone Marrow",
    "BR": "Brain",
    "LE": "Left Eye",
    "RE": "Right Eye",
    "LF": "Left Fallopian Tube",
    "RF": "Right Fallopian Tube",
    "HT": "Heart",
    "ID": "Intervertebral Disc",
    "LK": "Left Kidney",
    "RK": "Right Kidney",
    "LN": "Left Knee",
    "RN": "Right Knee",
    "LI": "Large Intestine",
    "LA": "Larynx",
    "LV": "Liver",
    "LL": "Left Lung",
    "RL": "Right Lung",
    "LY": "Lymph Node",
    "VL": "Lymphatic Vasculature",
    "LB": "Left Main Bronchus",
    "RB": "Right Main Bronchus",
    "ML": "Left Mammary Gland",
    "MR": "Right Mammary Gland",
    "MB": "Manubrium",
    "MH": "Mouth",
    "LO": "Left Ovary",
    "RO": "Right Ovary",
    "PA": "Pancreas",
    "PV": "Pelvis",
    "PL": "Placenta",
    "PR": "Prostate",
    "SK": "Skin",
    "SI": "Small Intestine",
    "SC": "Spinal Cord",
    "SP": "Spleen",
    "ST": "Sternum",
    "TH": "Thymus",
    "LT": "Left Tonsil",
    "RT": "Right Tonsil",
    "TR": "Trachea",
    "LU": "Left Ureter",
    "RU": "Right Ureter",
    "UT": "Uterus",
    "MU": "Muscle",
}

# Everyday words for organs that the list above names differently.
_ORGAN_ALIASES = {
    "fat": ["AD"],
    "adipose": ["AD"],
    "bronchus": ["LB", "RB"],
    "breast": ["ML", "MR"],
    "colon": ["LI"],
    "large bowel": ["LI"],
    "small bowel": ["SI"],
    "vasculature": ["BV", "VL"],
    "blood vessel": ["BV"],
}


def organ_codes(organ: str) -> list[str]:
    """Organ codes for a code, an organ name ("left kidney") or a paired organ
    named without its side ("kidney"). Empty when nothing matches."""
    text = " ".join(str(organ).lower().replace("(", " ").replace(")", " ").split())
    if text.upper() in ORGAN_CODE_NAMES:
        return [text.upper()]
    for word in (text, text[:-1] if text.endswith("s") else text):
        if word in _ORGAN_ALIASES:
            return list(_ORGAN_ALIASES[word])
        words = set(word.split())
        exact = [
            c for c, n in ORGAN_CODE_NAMES.items() if set(n.lower().split()) == words
        ]
        if exact:
            return exact
        sided = [
            c
            for c, n in ORGAN_CODE_NAMES.items()
            if set(n.lower().split()) - {"left", "right"} == words
        ]
        if sided:
            return sided
    return []


@register_tool("HuBMAPSampleTool")
class HuBMAPSampleTool(BaseTool):
    """
    Query the HuBMAP biospecimen layer: tissue Samples (with CCF/RUI spatial
    registration) and human Donors (with UMLS-coded demographics).

    Dispatched by the `operation` field. No authentication required.
    """

    def __init__(self, tool_config: dict[str, Any]):
        super().__init__(tool_config)
        self.timeout = tool_config.get("timeout", 30)
        fields = tool_config.get("fields", {})
        self.operation = fields.get("operation", "search_samples")

    # ------------------------------------------------------------------ #
    # dispatch
    # ------------------------------------------------------------------ #
    def run(self, arguments: dict[str, Any]) -> dict[str, Any]:
        try:
            if self.operation == "search_samples":
                return self._search_samples(arguments)
            elif self.operation == "get_sample":
                return self._get_sample(arguments)
            elif self.operation == "search_donors":
                return self._search_donors(arguments)
            else:
                return {
                    "status": "error",
                    "error": f"Unknown operation: {self.operation}",
                }
        except requests.exceptions.Timeout:
            return {
                "status": "error",
                "error": f"HuBMAP API timed out after {self.timeout}s",
            }
        except requests.exceptions.ConnectionError:
            return {"status": "error", "error": "Failed to connect to HuBMAP API"}
        except Exception as e:  # never raise
            return {"status": "error", "error": str(e)}

    # ------------------------------------------------------------------ #
    # helpers
    # ------------------------------------------------------------------ #
    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        resp = requests.post(
            HUBMAP_SEARCH_URL,
            json=body,
            headers={"Content-Type": "application/json"},
            timeout=self.timeout,
        )
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _paging(arguments: dict[str, Any]) -> tuple[int, int, dict[str, Any] | None]:
        limit = arguments.get("limit", 10)
        offset = arguments.get("offset", 0)
        if (
            isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= 50
        ):
            return (
                0,
                0,
                {
                    "status": "error",
                    "error": "limit must be an integer between 1 and 50",
                    "parameter": "limit",
                },
            )
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            return (
                0,
                0,
                {
                    "status": "error",
                    "error": "offset must be a non-negative integer",
                    "parameter": "offset",
                },
            )
        return limit, offset, None

    @staticmethod
    def _total_value(data: dict[str, Any]) -> int:
        total = data.get("hits", {}).get("total", 0)
        if isinstance(total, dict):
            total = total.get("value", 0)
        try:
            return int(total)
        except (TypeError, ValueError):
            return 0

    @staticmethod
    def _first_organ_code(src: dict[str, Any]) -> str | None:
        """Return the first mapped organ code from origin_samples, or None."""
        for s in src.get("origin_samples", []):
            if s.get("organ"):
                return s["organ"]
        return None

    @staticmethod
    def _parse_rui(rui_raw: Any) -> dict[str, Any] | None:
        """Parse the rui_location JSON (stored as a string) into a compact dict."""
        if not rui_raw:
            return None
        rui = rui_raw
        if isinstance(rui_raw, str):
            try:
                rui = json.loads(rui_raw)
            except (ValueError, TypeError):
                return None
        if not isinstance(rui, dict):
            return None
        placement = rui.get("placement") or {}
        return {
            "registered": True,
            "placement_target": placement.get("target"),
            "x_dimension": rui.get("x_dimension"),
            "y_dimension": rui.get("y_dimension"),
            "z_dimension": rui.get("z_dimension"),
            "dimension_units": rui.get("dimension_units"),
            "ccf_annotations": rui.get("ccf_annotations") or [],
        }

    @staticmethod
    def _donor_demographics(src: dict[str, Any]) -> dict[str, Any]:
        """Normalize metadata.organ_donor_data UMLS rows into age/sex/race/bmi/etc."""
        demo: dict[str, Any] = {}
        metadata = src.get("metadata") or {}
        # A living donor's attributes are under `living_donor_data`, not
        # `organ_donor_data`, so reading only the latter returned an empty
        # demographics dict for every living donor in the index.
        rows = list(metadata.get("organ_donor_data") or [])
        rows += list(metadata.get("living_donor_data") or [])
        for row in rows:
            if not isinstance(row, dict):
                continue
            label = (
                row.get("grouping_concept_preferred_term")
                or row.get("preferred_term")
                or ""
            )
            value = row.get("data_value")
            units = row.get("units")
            if not label:
                continue
            key = label.strip().lower().replace(" ", "_")
            if units and row.get("data_type") == "Numeric":
                demo[key] = f"{value} {units}".strip()
            else:
                demo[key] = value
        return demo

    @staticmethod
    def _donor_demographic_codes(src: dict[str, Any]) -> list[dict[str, Any]]:
        """The same attributes with the codes that define them.

        The flat label->value map loses the coded form -- "Race: White" is
        SNOMEDCT_US 413773004 in the record -- and the provenance tool reports
        the code while this one did not. Returned beside `demographics` rather
        than inside it, so the flat map keeps its shape.
        """
        metadata = src.get("metadata") or {}
        rows = list(metadata.get("organ_donor_data") or [])
        rows += list(metadata.get("living_donor_data") or [])
        out = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            label = (
                row.get("grouping_concept_preferred_term")
                or row.get("preferred_term")
                or ""
            )
            if not label:
                continue
            out.append(
                {
                    "attribute": label.strip(),
                    "value": row.get("data_value"),
                    "units": row.get("units") or None,
                    "data_type": row.get("data_type"),
                    "code": row.get("code"),
                    "concept_id": row.get("concept_id"),
                    "vocabulary": row.get("sab"),
                }
            )
        return out

    # ------------------------------------------------------------------ #
    # operations
    # ------------------------------------------------------------------ #
    def _search_samples(self, arguments: dict[str, Any]) -> dict[str, Any]:
        organ = arguments.get("organ")
        sample_category = arguments.get("sample_category")
        registered_only = arguments.get("registered_only", False)
        limit, offset, paging_error = self._paging(arguments)
        if paging_error:
            return paging_error

        must: list[dict[str, Any]] = [{"match": {"entity_type": "Sample"}}]
        codes: list[str] = []
        if organ:
            codes = organ_codes(organ)
            if not codes:
                known = ", ".join(f"{c} {n}" for c, n in ORGAN_CODE_NAMES.items())
                return {
                    "status": "error",
                    "error": f"HuBMAP has no organ '{organ}'. Codes: {known}.",
                    "parameter": "organ",
                }
            must.append(
                {
                    "bool": {
                        "should": [
                            {"match": {"origin_samples.organ": code}} for code in codes
                        ],
                        "minimum_should_match": 1,
                    }
                }
            )
        if sample_category:
            must.append({"match": {"sample_category": str(sample_category).lower()}})
        if registered_only:
            must.append({"exists": {"field": "rui_location"}})

        body = {
            "size": limit,
            "from": offset,
            "query": {"bool": {"must": must}},
            "_source": [
                "hubmap_id",
                "uuid",
                "entity_type",
                "sample_category",
                "origin_samples",
                "group_name",
                "rui_location",
                "donor",
                "created_timestamp",
            ],
        }
        data = self._post(body)
        hits = data.get("hits", {}).get("hits", [])
        total = self._total_value(data)

        samples = []
        for h in hits:
            src = h.get("_source", {})
            code = self._first_organ_code(src)
            donor = src.get("donor") or {}
            samples.append(
                {
                    "hubmap_id": src.get("hubmap_id"),
                    "uuid": src.get("uuid"),
                    "sample_category": src.get("sample_category"),
                    "organ_code": code,
                    "organ_name": ORGAN_CODE_NAMES.get(code) if code else None,
                    "group_name": src.get("group_name"),
                    "spatially_registered": bool(src.get("rui_location")),
                    "donor_hubmap_id": donor.get("hubmap_id"),
                }
            )

        return {
            "status": "success",
            "data": {
                "total": total,
                "returned": len(samples),
                "samples": samples,
            },
            "metadata": {
                **({"organ_codes_searched": codes} if codes else {}),
                "offset": offset,
                "limit": limit,
                "returned": len(samples),
                "total_results": total,
                "total_results_is_exact": True,
                "has_more": offset + len(samples) < total,
                "next_offset": offset + len(samples)
                if len(samples) and offset + len(samples) < total
                else None,
                "result_set_complete": offset == 0 and len(samples) == total,
            },
        }

    def _get_sample(self, arguments: dict[str, Any]) -> dict[str, Any]:
        hubmap_id = arguments.get("hubmap_id")
        if not hubmap_id:
            return {"status": "error", "error": "hubmap_id is required"}

        body = {
            "size": 1,
            "query": {
                "bool": {
                    "must": [
                        {"match": {"entity_type": "Sample"}},
                        {"term": {"hubmap_id.keyword": hubmap_id}},
                    ]
                }
            },
        }
        data = self._post(body)
        hits = data.get("hits", {}).get("hits", [])
        if not hits:
            return {
                "status": "error",
                "error": f"No HuBMAP Sample found for id '{hubmap_id}'",
            }

        src = hits[0].get("_source", {})
        code = self._first_organ_code(src)
        donor = src.get("donor") or {}

        return {
            "status": "success",
            "data": {
                "hubmap_id": src.get("hubmap_id"),
                "uuid": src.get("uuid"),
                "entity_type": src.get("entity_type"),
                "sample_category": src.get("sample_category"),
                # The specimen's own free-text description, e.g. "Tissue block
                # from right upper lobe, embedded and frozen in OCT." The tool
                # promises the "full record" but dropped it on every call.
                "description": src.get("description"),
                "organ_code": code,
                "organ_name": ORGAN_CODE_NAMES.get(code) if code else None,
                "group_name": src.get("group_name"),
                "data_access_level": src.get("data_access_level"),
                "protocol_url": src.get("protocol_url"),
                "donor_hubmap_id": donor.get("hubmap_id"),
                "rui_location": self._parse_rui(src.get("rui_location")),
                "created_timestamp": src.get("created_timestamp"),
                "donor_demographics": self._donor_demographics(donor),
                "donor_demographics_coded": self._donor_demographic_codes(donor),
                # What was made from this sample. The record lists 67
                # descendant ids and 45 descendant entities for HBM554.HDXT.966
                # and the answer named none of them, so "which datasets exist
                # for this tissue" needed a separate search.
                # This index stores a descendant as {uuid, dataset_type} --
                # 31 of the 45 for HBM658.BXNB.873 have the type -- so the row
                # is whichever of these keys the record actually carries,
                # rather than six keys padded with nulls.
                "descendants": [
                    {
                        key: descendant[key]
                        for key in (
                            "uuid",
                            "hubmap_id",
                            "entity_type",
                            "dataset_type",
                            "status",
                            "sample_category",
                        )
                        if key in descendant
                    }
                    for descendant in (src.get("descendants") or [])
                    if isinstance(descendant, dict)
                ],
                "descendant_count": len(src.get("descendant_ids") or []),
                "immediate_descendant_ids": src.get("immediate_descendant_ids") or [],
                # Upstream provenance, the mirror of `descendants`: the Donor,
                # Organ and parent Block/Section this specimen was derived
                # from. The tool could navigate down the biospecimen hierarchy
                # but not up, so a Section's parent Block was unreachable. Same
                # whichever-key-exists shape as `descendants`.
                "ancestors": [
                    {
                        key: ancestor[key]
                        for key in (
                            "uuid",
                            "hubmap_id",
                            "entity_type",
                            "sample_category",
                            "organ",
                        )
                        if key in ancestor
                    }
                    for ancestor in (src.get("ancestors") or [])
                    if isinstance(ancestor, dict)
                ],
                "ancestor_count": len(src.get("ancestor_ids") or []),
                "immediate_ancestor_ids": src.get("immediate_ancestor_ids") or [],
            },
        }

    def _search_donors(self, arguments: dict[str, Any]) -> dict[str, Any]:
        group_name = arguments.get("group_name")
        query_text = arguments.get("query")
        limit, offset, paging_error = self._paging(arguments)
        if paging_error:
            return paging_error

        must: list[dict[str, Any]] = [{"match": {"entity_type": "Donor"}}]
        if group_name:
            must.append({"match": {"group_name": group_name}})
        if query_text:
            must.append(
                {
                    "multi_match": {
                        "query": query_text,
                        "fields": [
                            "description",
                            "group_name",
                            "metadata.organ_donor_data.data_value",
                            "metadata.organ_donor_data.preferred_term",
                            "metadata.living_donor_data.data_value",
                            "metadata.living_donor_data.preferred_term",
                        ],
                        # Every word must occur, in whichever field.
                        "type": "cross_fields",
                        "operator": "and",
                    }
                }
            )

        body = {
            "size": limit,
            "from": offset,
            "query": {"bool": {"must": must}},
            "_source": [
                "hubmap_id",
                "uuid",
                "entity_type",
                "group_name",
                "metadata",
                "created_timestamp",
            ],
        }
        data = self._post(body)
        hits = data.get("hits", {}).get("hits", [])
        total = self._total_value(data)

        donors = []
        for h in hits:
            src = h.get("_source", {})
            donors.append(
                {
                    "hubmap_id": src.get("hubmap_id"),
                    "uuid": src.get("uuid"),
                    "group_name": src.get("group_name"),
                    "demographics": self._donor_demographics(src),
                    "demographics_coded": self._donor_demographic_codes(src),
                }
            )

        return {
            "status": "success",
            "data": {
                "total": total,
                "returned": len(donors),
                "donors": donors,
            },
            "metadata": {
                "offset": offset,
                "limit": limit,
                "returned": len(donors),
                "total_results": total,
                "total_results_is_exact": True,
                "has_more": offset + len(donors) < total,
                "next_offset": offset + len(donors)
                if len(donors) and offset + len(donors) < total
                else None,
                "result_set_complete": offset == 0 and len(donors) == total,
            },
        }
