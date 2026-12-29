"""A search row names a trial's publications; it does not quote them.

Defect this covers
------------------
``ClinicalTrials_search_studies`` promises, verbatim, "Returns NCT IDs, titles,
status, phase, enrollment, and up to five intervention names per study;
intervention_count and interventions_truncated disclose longer lists, which
ClinicalTrials_get_study returns in full." It names neither ``references`` nor
their citations. Every other list in that row is capped and the cap disclosed --
``locations``/``location_count``/``locations_truncated``,
``interventions``/``intervention_count``/``interventions_truncated``,
``primary_outcome_count``, ``secondary_outcome_count``, ``arm_count`` --
and ``references`` was the one list with neither a slice nor a count, so a trial
with twenty publications sent all twenty formatted citation strings verbatim.

Measured live 2026-12-28:

* ``{"condition": "glioblastoma", "page_size": 20}``       43,497 chars,
  ``references[].citation`` 6,056 = 13.9% (18 citations over 5 of 20 studies)
* ``{"condition": "type 2 diabetes", "page_size": 50}``     107,096 chars,
  ``references[].citation`` 20,037 = 18.7% (59 citations over 14 of 50)

``pmid`` and ``type`` stay: they are the handles the row is followed by.
``ClinicalTrials_get_study`` returns ``references`` verbatim beside its own
``reference_count``, so no citation becomes unreachable -- asserted here.

The site coordinates in the same row are deliberately NOT touched:
``_run_get_study`` builds its locations as facility/city/country/status only, so
removing ``latitude``/``longitude`` from the search row would make trial-site
coordinates reachable through no ToolUniverse tool at all. This file asserts
they survive.

Everything mocks the HTTP layer; no network.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.ctg_tool import ClinicalTrialsTool

pytestmark = pytest.mark.unit

CITATION = (
    "Smith J, Doe A, et al. A randomized trial of something in 400 patients "
    "with a condition. N Engl J Med. 2021 Mar 4;384(9):801-812. doi: "
    "10.1056/NEJMoa2000000. Epub 2021 Jan 1."
)
REFERENCES = [
    {"pmid": "33253259", "type": "DERIVED", "citation": CITATION},
    {"pmid": "31120174", "type": "BACKGROUND", "citation": CITATION},
]
LOCATION = {
    "facility": "Some Cancer Center",
    "city": "Boston",
    "state": "Massachusetts",
    "zip": "02115",
    "country": "United States",
    "status": "RECRUITING",
    "geoPoint": {"lat": 42.35843, "lon": -71.05977},
}


def _tool(operation):
    return ClinicalTrialsTool(
        {
            "name": f"ClinicalTrials_{operation}",
            "type": "ClinicalTrialsTool",
            "fields": {"operation": operation},
            "query_schema": {},
            "parameter": {"properties": {}},
        }
    )


def _response(payload):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = payload
    return response


def _protocol(nct_id="NCT03881540", references=REFERENCES):
    return {
        "protocolSection": {
            "identificationModule": {"nctId": nct_id, "briefTitle": "A trial"},
            "statusModule": {"overallStatus": "COMPLETED"},
            "contactsLocationsModule": {"locations": [dict(LOCATION)]},
            "referencesModule": {"references": [dict(r) for r in references]},
        }
    }


def _search(studies):
    with patch("requests.get") as mock_get:
        mock_get.return_value = _response(
            {"totalCount": len(studies), "studies": studies}
        )
        return _tool("search").run({"condition": "type 2 diabetes", "page_size": 50})


def test_a_search_row_drops_the_citation_and_keeps_the_handles():
    row = _search([_protocol()])["data"]["studies"][0]

    assert row["references"] == [
        {"pmid": "33253259", "type": "DERIVED"},
        {"pmid": "31120174", "type": "BACKGROUND"},
    ], "the formatted citation string was 18.7% of a measured 50-study answer"
    assert "citation" not in str(row["references"])


def test_the_count_is_reported_beside_the_references():
    row = _search([_protocol()])["data"]["studies"][0]

    # The convention already in this row: a list beside its full count.
    assert row["reference_count"] == 2 == len(row["references"])
    assert row["location_count"] == 1


def test_the_answer_says_what_is_missing_and_where_it_is():
    data = _search([_protocol()])["data"]
    note = data["references_note"]

    assert "citation" in note
    assert "ClinicalTrials_get_study" in note, (
        "the omission has to name the route to the full references"
    )
    assert "reference_count" in note


def test_a_page_with_no_references_says_nothing_about_them():
    data = _search([_protocol(references=[])])["data"]

    assert data["studies"][0]["references"] == []
    assert data["studies"][0]["reference_count"] == 0
    assert "references_note" not in data


def test_get_study_still_returns_the_citations_in_full():
    """Nothing becomes unreachable: the follow-up route carries them verbatim."""
    with patch("requests.get") as mock_get:
        mock_get.return_value = _response(_protocol())
        data = _tool("get_study").run({"nct_id": "NCT03881540"})["data"]

    assert data["reference_count"] == 2
    assert [r["citation"] for r in data["references"]] == [CITATION, CITATION]


def test_the_site_coordinates_are_left_alone():
    """``_run_get_study`` has no latitude/longitude, so the search row is the
    only place trial-site coordinates are reachable from."""
    row = _search([_protocol()])["data"]["studies"][0]
    site = row["locations"][0]

    assert site["latitude"] == 42.35843
    assert site["longitude"] == -71.05977

    with patch("requests.get") as mock_get:
        mock_get.return_value = _response(_protocol())
        detail = _tool("get_study").run({"nct_id": "NCT03881540"})["data"]
    assert "latitude" not in detail["locations"][0], (
        "if get_study ever grows coordinates, the search row may lose them; "
        "until then it is the only route"
    )
