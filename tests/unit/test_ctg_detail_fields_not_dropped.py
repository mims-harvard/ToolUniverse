"""Detail tools must ask for the record sections they are named after.

Three `ClinicalTrialsDetailsTool` field selections quietly returned a fragment
of the record and reported success, measured live 2026-12-12:

* ``get_clinical_trial_locations`` selected facility/status/city/state/country
  only. On a recruiting trial that cannot answer the question the tool exists
  for -- whom to call and exactly where. NCT06726148 has 33 sites, 8 carrying
  recruitment ``contacts`` (name, role, phone, email) and every one a ``zip``
  and a ``geoPoint``; none of the three reached the caller.

* ``get_clinical_trial_outcome_measures`` with ``outcome_measures="all"`` asked
  for PrimaryOutcome and SecondaryOutcome only. ``OtherOutcome`` carries the
  pre-registered measures that are neither; NCT06949891 has 1 primary, 0
  secondary and 23 other, so "all" returned 1 of 24 outcome measures with
  nothing saying 23 were dropped.

* ``get_clinical_trial_eligibility_criteria`` returned ``StudyPopulation`` but
  not its companion ``SamplingMethod`` -- half an observational study's
  eligibility record. NCT04558749 is a PROBABILITY_SAMPLE study whose sampling
  method never surfaced.

The field selections live in ``run()`` (what reaches the API) and, for the
sampling method, in ``_simplify_output`` (what the handler emits). Comment
lines are stripped before the source anchors are checked, so the guard fails
against the pre-fix file, where each of these tokens existed only as a
commented-out line.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.ctg_tool import ClinicalTrialsDetailsTool

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "src" / "tooluniverse" / "data" / "clinicaltrials_gov_tools.json"
SOURCE = (REPO / "src" / "tooluniverse" / "ctg_tool.py").read_text()


def _active_source(text):
    """Source with full-line comments removed, so a token that survives only as
    a commented-out line does not vouch for the fix."""
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("#"))


ACTIVE = _active_source(SOURCE)


def _config(name):
    for tool in json.loads(CONFIG.read_text()):
        if tool.get("name") == name:
            return tool
    raise AssertionError(f"{name} is not in {CONFIG}")


def _run_block(query_type):
    """The body of the branch in run() for a given query_type, up to the next
    top-level branch (each branch opens by assigning query_type)."""
    marker = f'query_type = "{query_type}"'
    assert marker in ACTIVE, f"run() no longer has a {query_type} branch"
    tail = ACTIVE.split(marker, 1)[1]
    return tail.split('query_type = "', 1)[0]


# (query_type, field, why it is the substance of the answer)
LOCATION_FIELDS = [
    ("location", '"LocationContactName"', "whom to contact to enrol at a site"),
    ("location", '"LocationContactPhone"', "the site contact's phone"),
    ("location", '"LocationContactEMail"', "the site contact's email"),
    ("location", '"LocationContactRole"', "whether the contact is the PI or coordinator"),
    ("location", '"LocationZip"', "the postal code locating the site"),
    ("location", '"LocationGeoPoint"', "the lat/lon used to map the site"),
]


@pytest.mark.parametrize(
    "query_type, field, why",
    LOCATION_FIELDS,
    ids=[f[1].strip('"') for f in LOCATION_FIELDS],
)
def test_locations_asks_for_contacts_zip_and_geopoint(query_type, field, why):
    block = _run_block(query_type)
    assert field in block, (
        f"get_clinical_trial_locations does not ask the API for {field} -- {why}. "
        "Without it a recruiting trial's sites come back with no way to enrol."
    )


def test_outcome_measures_all_asks_for_other_outcomes():
    block = _run_block("outcome_measures")
    # The default "all" branch is the one that must carry OtherOutcome; the
    # primary-only and secondary-only branches are deliberate narrow requests.
    assert '"OtherOutcome"' in block, (
        'outcome_measures="all" does not ask for OtherOutcome, so a trial whose '
        "measures are all pre-registered 'other' outcomes returns an empty set "
        "and reports success."
    )


def test_eligibility_asks_for_sampling_method():
    block = _run_block("eligibility_criteria")
    assert '"SamplingMethod"' in block, (
        "eligibility returns StudyPopulation but not its companion SamplingMethod"
    )


def test_simplify_output_emits_sampling_method():
    assert 'new_study["sampling_method"]' in ACTIVE, (
        "_simplify_output does not emit sampling_method even if the API returns it"
    )
    tool = ClinicalTrialsDetailsTool(_config("get_clinical_trial_eligibility_criteria"))
    study = {
        "protocolSection": {
            "identificationModule": {"nctId": "NCT04558749"},
            "eligibilityModule": {
                "studyPopulation": "Adults in the regional registry",
                "samplingMethod": "PROBABILITY_SAMPLE",
            },
        }
    }
    out = tool._simplify_output(study, "eligibility_criteria")
    assert out["sampling_method"] == "PROBABILITY_SAMPLE"
    assert out["study_population"] == "Adults in the regional registry"


def test_simplify_output_passes_location_contacts_through():
    """The location field selection is in run(); _simplify_output passes the
    location records through whole, so once the fields are asked for, contacts,
    zip and geoPoint must survive to the caller."""
    tool = ClinicalTrialsDetailsTool(_config("get_clinical_trial_locations"))
    study = {
        "protocolSection": {
            "identificationModule": {"nctId": "NCT06726148"},
            "contactsLocationsModule": {
                "locations": [
                    {
                        "facility": "University of California LA",
                        "status": "RECRUITING",
                        "city": "Los Angeles",
                        "state": "California",
                        "zip": "90095",
                        "country": "United States",
                        "contacts": [
                            {
                                "name": "Monica Rocha",
                                "role": "CONTACT",
                                "phone": "+1 310 794 4376",
                                "email": "mprocha@mednet.ucla.edu",
                            }
                        ],
                        "geoPoint": {"lat": 34.05223, "lon": -118.24368},
                    }
                ]
            },
        }
    }
    loc = tool._simplify_output(study, "location")["locations"][0]
    assert loc["zip"] == "90095"
    assert loc["geoPoint"] == {"lat": 34.05223, "lon": -118.24368}
    assert loc["contacts"][0]["email"] == "mprocha@mednet.ucla.edu"


def test_simplify_output_emits_other_outcomes():
    tool = ClinicalTrialsDetailsTool(_config("get_clinical_trial_outcome_measures"))
    study = {
        "protocolSection": {
            "identificationModule": {"nctId": "NCT06949891"},
            "outcomesModule": {
                "primaryOutcomes": [{"measure": "HbA1c", "timeFrame": "6 months"}],
                "otherOutcomes": [
                    {"measure": "Food intake", "timeFrame": "baseline, 3m, 6m"},
                    {"measure": "Sleep", "timeFrame": "baseline, 6m"},
                ],
            },
        }
    }
    out = tool._simplify_output(study, "outcome_measures")
    assert len(out["other_outcomes"]) == 2
    assert out["other_outcomes"][0]["measure"] == "Food intake"


def test_schemas_declare_the_restored_fields():
    loc = _config("get_clinical_trial_locations")["return_schema"]
    loc_props = loc["items"]["properties"]["locations"]["items"]["properties"]
    for field in ("contacts", "zip", "geoPoint", "state", "status"):
        assert field in loc_props, f"locations schema does not declare {field!r}"

    om = _config("get_clinical_trial_outcome_measures")["return_schema"]
    om_props = om["items"]["properties"]
    for field in ("primary_outcomes", "secondary_outcomes", "other_outcomes"):
        assert field in om_props, f"outcome schema does not declare {field!r}"

    el = _config("get_clinical_trial_eligibility_criteria")["return_schema"]
    el_props = el["items"]["properties"]
    for field in ("study_population", "sampling_method"):
        assert field in el_props, f"eligibility schema does not declare {field!r}"
