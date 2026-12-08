"""AESEV as CDISC SDTM text (MILD / MODERATE / SEVERE) must be graded, not rejected.

The SDTM AE domain records severity with the controlled terms MILD, MODERATE
and SEVERE. ``prepare_cohort`` took ``max`` of those strings and then cast the
result to int, so every standard SDTM AE file failed with
``invalid literal for int() with base 10: 'SEVERE'``.
"""

import importlib.util
from pathlib import Path

import pytest

from tooluniverse.clinical_trial_stats_tool import (
    ClinicalTrialAESeverityTestTool,
    prepare_cohort,
)

pytestmark = pytest.mark.unit

_SKILL_SCRIPT = (
    Path(__file__).resolve().parents[2]
    / "skills"
    / "tooluniverse-statistical-modeling"
    / "scripts"
    / "prepare_ae_cohort.py"
)

_DM = """USUBJID,TRTGRP
S1,BCG
S2,Placebo
S3,BCG
S4,Placebo
"""

# S1's worst event is MODERATE, S2 MILD, S3 SEVERE, S4 SEVERE (mixed case,
# padded) -- order by severity, not alphabetically.
_AE_TEXT = """USUBJID,AESEV
S1,MILD
S1,MODERATE
S2,Mild
S3,SEVERE
S3,MILD
S4, severe
"""

_AE_UNKNOWN = """USUBJID,AESEV
S1,MILD
S2,LIFE THREATENING
"""


def _skill_prepare_cohort():
    spec = importlib.util.spec_from_file_location(
        "prepare_ae_cohort_skill_text", _SKILL_SCRIPT
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.prepare_cohort


def _write(tmp_path: Path, ae: str) -> tuple[str, str]:
    dm_path = tmp_path / "DM.csv"
    ae_path = tmp_path / "AE.csv"
    dm_path.write_text(_DM)
    ae_path.write_text(ae)
    return str(dm_path), str(ae_path)


@pytest.mark.parametrize("prepare", [prepare_cohort, _skill_prepare_cohort()])
def test_sdtm_text_severity_is_graded(tmp_path, prepare):
    dm, ae = _write(tmp_path, _AE_TEXT)
    cohort = prepare(dm, ae)
    assert dict(zip(cohort["USUBJID"], cohort["AESEV"])) == {
        "S1": 2,
        "S2": 1,
        "S3": 3,
        "S4": 3,
    }


@pytest.mark.parametrize("prepare", [prepare_cohort, _skill_prepare_cohort()])
def test_unknown_text_severity_is_an_error(tmp_path, prepare):
    dm, ae = _write(tmp_path, _AE_UNKNOWN)
    with pytest.raises(ValueError, match="LIFE THREATENING"):
        prepare(dm, ae)


def test_chi_square_runs_on_sdtm_text_severity(tmp_path):
    pytest.importorskip("scipy")
    dm, ae = _write(tmp_path, _AE_TEXT)
    tool = ClinicalTrialAESeverityTestTool(
        {
            "name": "clinical_trial_ae_severity_test",
            "type": "ClinicalTrialAESeverityTestTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    result = tool.run({"dm_file": dm, "ae_file": ae, "test": "chi-square"})
    assert result["status"] == "success", result
    assert result["data"]["aesev_distribution"] == {1: 1, 2: 1, 3: 2}
    assert result["data"]["contingency_table"] == {
        "BCG": {"1": 0, "2": 1, "3": 1},
        "Placebo": {"1": 1, "2": 0, "3": 1},
    }
