"""Guard: PDC_get_clinical_data must request the clinical fields its
description promises, not just gender/ethnicity/race.

The endpoint ``paginatedCaseDemographicsPerStudy`` carries the demographics'
vital status and survival timing and a full ``diagnoses`` block on the same
Case node. The wrapper used to select only ``gender``/``ethnicity``/``race``,
so vital status, survival and every diagnosis (tumor grade, AJCC stage, age at
diagnosis, follow-up) were dropped though the tool's description promised
linking proteomics to clinical characteristics. These tests parse the actual
GraphQL document the wrapper sends and assert the clinical selections are
present; they go red on the pre-fix query.
"""

from unittest.mock import patch

import pytest

from tooluniverse.pdc_tool import PDCTool

pytestmark = pytest.mark.unit

# Each field is the substance of a clinical analysis the tool's description
# invites: survival (vital_status / days_to_death), stage (ajcc_pathologic_*),
# and the diagnosis itself.
REQUIRED_DEMOGRAPHIC_FIELDS = (
    "vital_status",
    "days_to_death",
    "days_to_birth",
    "year_of_birth",
    "age_at_index",
    "cause_of_death",
)
REQUIRED_DIAGNOSIS_FIELDS = (
    "diagnoses",
    "primary_diagnosis",
    "tumor_grade",
    "ajcc_pathologic_stage",
    "ajcc_pathologic_t",
    "ajcc_pathologic_n",
    "ajcc_pathologic_m",
    "age_at_diagnosis",
    "days_to_last_follow_up",
)


def _capture_clinical_query():
    captured = {}

    def fake_exec(query, variables=None, timeout=30):
        captured["query"] = query
        return {
            "ok": True,
            "data": {
                "paginatedCaseDemographicsPerStudy": {
                    "total": 1,
                    "caseDemographicsPerStudy": [
                        {
                            "case_id": "c1",
                            "case_submitter_id": "C3L-00791",
                            "disease_type": "Clear Cell Renal Cell Carcinoma",
                            "primary_site": "Kidney",
                            "demographics": [
                                {"gender": "male", "vital_status": "Alive"}
                            ],
                            "diagnoses": [
                                {"ajcc_pathologic_stage": "Stage III"}
                            ],
                        }
                    ],
                }
            },
        }

    with patch("tooluniverse.pdc_tool._execute_graphql", side_effect=fake_exec):
        result = PDCTool({}).run(
            {
                "operation": "get_clinical_data",
                "pdc_study_id": "PDC000127",
                "limit": 1,
            }
        )
    return captured["query"], result


def test_clinical_query_requests_survival_and_vital_status():
    query, _ = _capture_clinical_query()
    for field in REQUIRED_DEMOGRAPHIC_FIELDS:
        assert field in query, f"clinical query dropped demographic field {field!r}"


def test_clinical_query_requests_diagnoses():
    query, _ = _capture_clinical_query()
    for field in REQUIRED_DIAGNOSIS_FIELDS:
        assert field in query, f"clinical query dropped diagnosis field {field!r}"


def test_clinical_cases_carry_demographics_and_diagnoses():
    _, result = _capture_clinical_query()
    case = result["data"]["cases"][0]
    assert case["demographics"][0]["vital_status"] == "Alive"
    assert case["diagnoses"][0]["ajcc_pathologic_stage"] == "Stage III"
