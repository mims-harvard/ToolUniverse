"""EMA medicine search must be pageable, complete, and honest about a near miss.

Three things measured against the live EMA catalog on 2026-12-29
(2,778 records, timestamp 2026-12-29T18:02:09Z):

1. ``orphan_only=true`` matched 254 medicines and returned 50 -- the maximum
   ``limit`` -- with no offset argument and nothing in the answer saying the
   list was cut. The other 204 EU orphan medicines could not be reached at all.

2. The per-record summary stopped after ``medicine_status`` and four of the
   nine regulatory flags. Every record in the catalog carries
   ``marketing_authorisation_developer_applicant_holder``; 89 carry a refusal
   date, 352 a withdrawal/expiry/revocation/lapse date, 1 a suspension date --
   and ``medicine_status`` does not always show it: Menveo (EMEA/H/C/001095)
   reads "Authorised" while carrying the refusal date 17/12/2009. None of
   those fields, nor the Commission decision date, opinion status, revision
   number, or the exceptional-circumstances / accelerated-assessment /
   advanced-therapy / PRIME flags, reached the caller.

3. ``EMA_get_medicine_details`` with ``medicine_name="insulin"`` answered with
   "Kyinsu" -- the first of 104 records whose name or substance contains
   "insulin" -- with no sign the match was approximate.

The catalog download is stubbed here: these are offline assertions about what
the tool does with a catalog, not about EMA's availability.
"""

from unittest.mock import patch

import pytest

from tooluniverse.ema_medicines_tool import EMAMedicinesTool

_SEARCH_CONFIG = {
    "name": "EMA_search_medicines",
    "type": "EMAMedicinesTool",
    "parameter": {"properties": {"operation": {"const": "search"}}, "required": []},
}
_DETAILS_CONFIG = {
    "name": "EMA_get_medicine_details",
    "type": "EMAMedicinesTool",
    "parameter": {
        "properties": {"operation": {"const": "get_details"}},
        "required": [],
    },
}

# One record shaped like the live catalog, with every field the real rows have.
_MENVEO = {
    "name_of_medicine": "Menveo",
    "ema_product_number": "EMEA/H/C/001095",
    "category": "Human",
    "medicine_status": "Authorised",
    "opinion_status": "",
    "latest_procedure_affecting_product_information": "EMEA/H/C/001095/II/0100",
    "international_non_proprietary_name_common_name": "meningococcal vaccine",
    "active_substance": "meningococcal group A, C, W-135 and Y conjugate vaccine",
    "therapeutic_area_mesh": "Immunization",
    "species_veterinary": "",
    "patient_safety": "No",
    "atc_code_human": "J07AH08",
    "atcvet_code_veterinary": "",
    "pharmacotherapeutic_group_human": "Bacterial vaccines",
    "pharmacotherapeutic_group_veterinary": "",
    "therapeutic_indication": "Active immunisation against Neisseria meningitidis.",
    "accelerated_assessment": "No",
    "additional_monitoring": "No",
    "advanced_therapy": "No",
    "biosimilar": "No",
    "conditional_approval": "No",
    "exceptional_circumstances": "No",
    "generic": "No",
    "orphan_medicine": "No",
    "prime_priority_medicine": "No",
    "marketing_authorisation_developer_applicant_holder": "GSK Vaccines S.r.l.",
    "european_commission_decision_date": "15/03/2010",
    "start_of_rolling_review_date": "",
    "start_of_evaluation_date": "",
    "opinion_adopted_date": "17/12/2009",
    "withdrawal_of_application_date": "",
    "marketing_authorisation_date": "15/03/2010",
    "refusal_of_marketing_authorisation_date": "17/12/2009",
    "withdrawal_expiry_revocation_lapse_of_marketing_authorisation_date": "",
    "suspension_of_marketing_authorisation_date": "",
    "revision_number": "34",
    "first_published_date": "26/03/2010",
    "last_updated_date": "01/12/2026",
    "medicine_url": "https://www.ema.europa.eu/en/medicines/human/EPAR/menveo",
}


def _orphan(index):
    row = dict(_MENVEO)
    row["name_of_medicine"] = f"Orphanimab {index:03d}"
    row["ema_product_number"] = f"EMEA/H/C/{index:06d}"
    row["orphan_medicine"] = "Yes"
    return row


_CATALOG = [_MENVEO] + [_orphan(i) for i in range(1, 121)]
_META = {"total_records": len(_CATALOG), "timestamp": "2026-12-29T18:02:09Z"}


def _run(config, arguments):
    with patch(
        "tooluniverse.ema_medicines_tool._load_ema_catalog",
        return_value=(_CATALOG, _META),
    ):
        return EMAMedicinesTool(dict(config)).run(arguments)


def test_a_search_wider_than_one_page_can_be_paged_through():
    first = _run(_SEARCH_CONFIG, {"orphan_only": True, "limit": 50})
    assert first["metadata"]["total_matches"] == 120
    assert first["metadata"]["returned"] == 50
    assert first["metadata"]["has_more"] is True
    assert first["metadata"]["next_offset"] == 50

    seen = {row["ema_product_number"] for row in first["data"]}
    offset = first["metadata"]["next_offset"]
    while offset is not None:
        page = _run(
            _SEARCH_CONFIG, {"orphan_only": True, "limit": 50, "offset": offset}
        )
        assert page["status"] == "success"
        seen.update(row["ema_product_number"] for row in page["data"])
        offset = page["metadata"]["next_offset"]
    assert len(seen) == 120, "every matching orphan medicine must be reachable"


def test_an_offset_past_the_last_match_says_so_rather_than_looking_like_no_match():
    page = _run(_SEARCH_CONFIG, {"orphan_only": True, "limit": 10, "offset": 500})
    assert page["status"] == "success"
    assert page["data"] == []
    assert page["metadata"]["total_matches"] == 120
    assert page["metadata"]["offset_past_last_match"] is True


@pytest.mark.parametrize(
    "field, expected",
    [
        ("marketing_authorisation_holder", "GSK Vaccines S.r.l."),
        ("refusal_of_marketing_authorisation_date", "17/12/2009"),
        ("european_commission_decision_date", "15/03/2010"),
        ("opinion_status", ""),
        ("exceptional_circumstances", "No"),
        ("accelerated_assessment", "No"),
        ("advanced_therapy", "No"),
        ("prime_priority_medicine", "No"),
        ("revision_number", "34"),
    ],
)
def test_search_results_keep_the_regulatory_fields_the_catalog_holds(field, expected):
    result = _run(_SEARCH_CONFIG, {"query": "Menveo", "limit": 1})
    row = result["data"][0]
    assert row["name_of_medicine"] == "Menveo"
    assert field in row, f"{field} is in the downloaded record and was dropped"
    assert row[field] == expected


def test_an_authorised_status_does_not_hide_a_refusal_date():
    """Menveo reads "Authorised" and carries a refusal date; both must show."""
    row = _run(_SEARCH_CONFIG, {"query": "Menveo", "limit": 1})["data"][0]
    assert row["medicine_status"] == "Authorised"
    assert row["refusal_of_marketing_authorisation_date"] == "17/12/2009"


def test_details_says_when_it_answered_with_the_first_of_many_near_matches():
    result = _run(_DETAILS_CONFIG, {"medicine_name": "Orphanimab"})
    assert result["status"] == "success"
    metadata = result["metadata"]
    assert metadata["matched_by"] == "substring_fallback"
    assert metadata["is_exact_match"] is False
    assert metadata["resolved_medicine"] == result["data"]["name_of_medicine"]
    assert len(metadata["other_matching_medicines"]) >= 1
    assert "Orphanimab" in metadata["note"]


def test_details_reports_an_exact_name_as_exact():
    result = _run(_DETAILS_CONFIG, {"medicine_name": "Menveo"})
    assert result["metadata"]["matched_by"] == "exact_medicine_name"
    assert result["metadata"]["is_exact_match"] is True
    assert result["metadata"]["resolved_ema_product_number"] == "EMEA/H/C/001095"
