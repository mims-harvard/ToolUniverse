"""ORCID work/employment/funding rows must carry the fields the ORCID public
API answers that identify the institution and the asserting source.

ORCID's ``get_peer_reviews`` already surfaces each record's ``source`` because
"an ORCID record is an assertion by a client, and the assertion's provenance
was dropped" (its own comment). Its sibling handlers -- works, employments and
fundings -- read the same endpoints and dropped exactly that provenance, and
employments dropped the organisation's register id (ROR/GRID/Ringgold), which
is what verifies which institution an affiliation is when the name is ambiguous.

Each assertion below names the field and why it is the substance of the answer.
The fixtures mirror the live ORCID v3.0 response shape.
"""

from unittest.mock import patch

import pytest

from tooluniverse.orcid_tool import ORCIDTool

pytestmark = pytest.mark.unit


def _tool():
    return ORCIDTool({})


def _run(payload, operation, orcid="0000-0002-1825-0097"):
    with patch.object(
        ORCIDTool, "_make_request", return_value={"ok": True, "data": payload}
    ):
        return _tool().run({"operation": operation, "orcid": orcid})


EMPLOYMENT_PAYLOAD = {
    "affiliation-group": [
        {
            "summaries": [
                {
                    "employment-summary": {
                        "put-code": 12345,
                        "department-name": "Economics",
                        "role-title": "Senior Research Associate",
                        "source": {"source-name": {"value": "Laurel L Haak"}},
                        "url": {"value": "https://example.org/profile"},
                        "organization": {
                            "name": "Cornell University",
                            "address": {
                                "city": "Ithaca",
                                "region": "New York",
                                "country": "US",
                            },
                            "disambiguated-organization": {
                                "disambiguated-organization-identifier": (
                                    "https://ror.org/05bnh6r87"
                                ),
                                "disambiguation-source": "ROR",
                            },
                        },
                    }
                }
            ]
        }
    ]
}

WORKS_PAYLOAD = {
    "group": [
        {
            "work-summary": [
                {
                    "put-code": 1,
                    "title": {"title": {"value": "A paper"}},
                    "url": {"value": "https://doi.org/10.1/x"},
                    "source": {"source-name": {"value": "Crossref Metadata Search"}},
                }
            ]
        }
    ]
}

FUNDINGS_PAYLOAD = {
    "group": [
        {
            "funding-summary": [
                {
                    "put-code": 9,
                    "title": {"title": {"value": "A grant"}},
                    "source": {"source-name": {"value": "DimensionsWizard"}},
                    "organization": {
                        "name": "National Science Foundation",
                        "address": {
                            "city": "Alexandria",
                            "region": "Virginia",
                            "country": "US",
                        },
                        "disambiguated-organization": {
                            "disambiguated-organization-identifier": (
                                "https://ror.org/021nxhr62"
                            ),
                            "disambiguation-source": "ROR",
                        },
                    },
                }
            ]
        }
    ]
}


def test_employment_carries_the_register_id_that_identifies_the_institution():
    # The tool is "for verifying academic affiliations / finding current
    # institution"; the name alone cannot be matched to a register, the ROR id
    # can. Only the country of the address had been kept.
    row = _run(EMPLOYMENT_PAYLOAD, "get_employments")["data"][0]
    assert row["organization_identifier"] == "https://ror.org/05bnh6r87"
    assert row["organization_identifier_source"] == "ROR"
    assert row["city"] == "Ithaca"
    assert row["region"] == "New York"
    assert row["country"] == "US"


def test_employment_carries_the_asserting_source():
    # Provenance: an affiliation is a self-curated assertion by a source.
    row = _run(EMPLOYMENT_PAYLOAD, "get_employments")["data"][0]
    assert row["source"] == "Laurel L Haak"
    assert row["put_code"] == 12345


def test_work_carries_url_and_asserting_source():
    # A work asserted by the researcher and one asserted by Crossref carry
    # different trust; the source distinguishes them. The url was dropped while
    # the sibling funding handler kept it.
    row = _run(WORKS_PAYLOAD, "get_works")["data"][0]
    assert row["source"] == "Crossref Metadata Search"
    assert row["url"] == "https://doi.org/10.1/x"


def test_funding_carries_funder_register_id_and_source():
    row = _run(FUNDINGS_PAYLOAD, "get_fundings")["data"][0]
    assert row["organization_identifier"] == "https://ror.org/021nxhr62"
    assert row["organization_identifier_source"] == "ROR"
    assert row["organization_city"] == "Alexandria"
    assert row["organization_region"] == "Virginia"
    assert row["source"] == "DimensionsWizard"
