"""Silent-failure guard: ImmPort_search_studies surfaces the study metadata the
API answers.

Each assertion names a field the raw ImmPort ``_source`` carries and the
wrapper used to drop, with the reason it is the substance of the answer:

* ``age_unit`` -- the unit for ``age_range``. "40.0-40.0" is unreadable without
  it, and the wrapper returned the range while dropping the unit.
* ``gender`` / ``race`` / ``ethnicity`` -- the subject demographics; the wrapper
  kept only the one-word ``gender_included`` summary.
* ``arm_name`` / ``arm_accession`` -- the study arms, the structure of a vaccine
  trial and the join key to arm-level data.
* ``controlled_study`` and ``clinicaltrials_link`` -- whether it is controlled
  and the link to its trial registration.
* ``has_lab_test`` / ``has_assessment`` / ``analyte_preferred_count`` -- what
  data the study holds beyond assays.
* ``contract_grant_name`` / ``contract_grant_external_id`` -- the funding
  provenance of a NIAID-funded resource.

The response is mocked from the shape the live API returns so the guard runs
offline. Each assertion fails on the pre-fix wrapper.
"""

from typing import Any

from tooluniverse.immport_tool import ImmPortTool


class _Response:
    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict[str, Any]:
        return {
            "hits": {
                "total": {"value": 1},
                "hits": [
                    {
                        "_source": {
                            "study_accession": "SDY506",
                            "brief_title": "CD107 CTL assay",
                            "age_range": "40.0-40.0",
                            "age_unit": "Years",
                            "gender_included": "Female",
                            "gender": ["Female"],
                            "race": ["White"],
                            "ethnicity": ["Not Hispanic or Latino"],
                            "arm_name": ["Donors"],
                            "arm_accession": ["ARM2576"],
                            "controlled_study": "N",
                            "clinicaltrials_link": ["https://clinicaltrials.gov/study/NCT00000000"],
                            "has_lab_test": "N",
                            "has_assessment": "N",
                            "analyte_preferred_count": ["CD8 (15)"],
                            "contract_grant_name": ["Crossprotective CTL Against Influenza"],
                            "contract_grant_external_id": ["AI090043"],
                        }
                    }
                ],
            }
        }


def _run(monkeypatch):
    def fake_get(url: str, **kwargs: Any) -> _Response:
        return _Response()

    monkeypatch.setattr("tooluniverse.immport_tool.requests.get", fake_get)
    tool = ImmPortTool({"fields": {"operation": "search_studies"}})
    return tool.run({"query": "influenza", "limit": 1})["data"][0]


def test_age_range_carries_its_unit(monkeypatch):
    study = _run(monkeypatch)
    assert study["age_range"] == "40.0-40.0"
    # The unit that makes the range readable.
    assert study["age_unit"] == "Years"


def test_subject_demographics_are_surfaced(monkeypatch):
    study = _run(monkeypatch)
    assert study["gender"] == ["Female"]
    assert study["race"] == ["White"]
    assert study["ethnicity"] == ["Not Hispanic or Latino"]


def test_study_arms_and_trial_link_are_surfaced(monkeypatch):
    study = _run(monkeypatch)
    # The arms -- the structure of the study, with the join key to arm data.
    assert study["arm_names"] == ["Donors"]
    assert study["arm_accessions"] == ["ARM2576"]
    assert study["controlled_study"] == "N"
    assert study["clinicaltrials_links"] == [
        "https://clinicaltrials.gov/study/NCT00000000"
    ]


def test_data_content_flags_and_funding_are_surfaced(monkeypatch):
    study = _run(monkeypatch)
    assert study["has_lab_test"] == "N"
    assert study["has_assessment"] == "N"
    assert study["analyte_preferred_counts"] == ["CD8 (15)"]
    # Funding provenance of a NIAID-funded resource.
    assert study["contract_grant_names"] == ["Crossprotective CTL Against Influenza"]
    assert study["contract_grant_external_ids"] == ["AI090043"]
