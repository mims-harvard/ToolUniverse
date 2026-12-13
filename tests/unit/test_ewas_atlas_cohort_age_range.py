"""EWAS Atlas study/publication cohorts carry the full reported age.

EWAS Atlas answers each cohort with ``meanAge``, ``sdAge``, ``minAge`` and
``maxAge``. The wrapper surfaced only mean and SD, so the reported age *range*
was dropped. Measured live (2026-12): across 23 studies, 110 cohorts carry a
populated min/max age, and study ES00047 ("aging") carries minAge 52.0,
maxAge 78.0 with meanAge null -- so dropping the range left that cohort with no
age reported at all.

Guard: a cohort whose only age signal is the min/max range must surface it.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.ewas_atlas_tool import EWASAtlasTool

pytestmark = pytest.mark.unit

CONFIGS = {
    t["name"]: t
    for t in json.loads(
        (
            Path(__file__).parents[2] / "src/tooluniverse/data/ewas_atlas_tools.json"
        ).read_text()
    )
}


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


# An "aging" cohort as EWAS Atlas returns it: the age range is populated and
# the mean is null, exactly the ES00047 shape measured live.
_STUDY = {
    "code": 0,
    "msg": "success",
    "data": {
        "studyId": "ES00047",
        "reportedTrait": "aging",
        "assocaitionList": [],
        "cohortList": [
            {
                "stage": "Initial",
                "fullName": "United Kingdom Ovarian Cancer Population Study",
                "sampleSize": 540,
                "tissue": "whole blood",
                "platform": "450k",
                "meanAge": None,
                "sdAge": None,
                "minAge": 52.0,
                "maxAge": 78.0,
                "malePercentage": 0.0,
            }
        ],
    },
}


def test_get_study_surfaces_cohort_age_range():
    """A study cohort whose only age signal is the min/max range surfaces it."""
    with patch(
        "tooluniverse.ewas_atlas_tool.requests.get", return_value=_response(_STUDY)
    ):
        result = EWASAtlasTool(CONFIGS["EWASAtlas_get_study"]).run(
            {"study_id": "ES00047"}
        )
    assert result["status"] == "success"
    cohort = result["data"]["cohorts"][0]
    assert cohort["min_age"] == 52.0
    assert cohort["max_age"] == 78.0


def test_get_publication_surfaces_cohort_age_range():
    """A publication study cohort surfaces its reported min/max age range."""
    pub = {
        "code": 0,
        "msg": "success",
        "data": {
            "pmid": 12345678,
            "title": "An aging EWAS",
            "doi": "10.0/x",
            "publicationDate": "2020-01-01",
            "studyList": [_STUDY["data"]],
        },
    }
    with patch(
        "tooluniverse.ewas_atlas_tool.requests.get", return_value=_response(pub)
    ):
        result = EWASAtlasTool(CONFIGS["EWASAtlas_get_publication"]).run(
            {"pmid": "12345678"}
        )
    assert result["status"] == "success"
    cohort = result["data"]["studies"][0]["cohorts"][0]
    assert cohort["min_age"] == 52.0
    assert cohort["max_age"] == 78.0
