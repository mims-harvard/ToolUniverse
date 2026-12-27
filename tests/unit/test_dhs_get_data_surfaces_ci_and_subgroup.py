"""DHSProgram_get_data dropped the statistical substance of each estimate.

The tool's description promises survey results "broken down by subgroup (wealth
quintile, region, education)". Each DHS /data row carries, beside the value:

* ``CharacteristicCategory`` - the subgroup *dimension* ('Total', 'Sex',
  'Wealth quintile', 'Region', 'Age in months'). The wrapper kept only
  ``CharacteristicLabel`` ('Male', '<6', 'Highest'), which is ambiguous about
  what it breaks the indicator down by.
* ``DenominatorUnweighted`` - the unweighted sample size (number of cases),
  the N a reader needs to judge reliability. The wrapper kept the weighted
  denominator and dropped the unweighted one.
* ``CILow`` / ``CIHigh`` - the 95% confidence-interval bounds, populated for
  indicators that carry them (e.g. mortality rates). The uncertainty of an
  estimate is its substance; the value alone cannot be interpreted.
* ``Precision`` - the number of decimal places the value is reported to.

All four are now surfaced; nothing else changes. Each value below mirrors a
live ``/rest/dhs/data`` row for under-five mortality in Kenya (value 90, CI
[77, 102]).
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.dhs_program_tool import DHSProgramTool

pytestmark = pytest.mark.unit

# Mirrors a live /data row: the full 28-key record the DHS API answers.
ROW = {
    "DataId": 123,
    "Indicator": "Under-five mortality rate",
    "Value": 90,
    "Precision": 0,
    "DHS_CountryCode": "KE",
    "CountryName": "Kenya",
    "SurveyYear": 1989,
    "SurveyId": "KE1989DHS",
    "IndicatorId": "CM_ECMR_C_U5M",
    "CharacteristicId": 2000,
    "CharacteristicCategory": "Wealth quintile",
    "CharacteristicLabel": "Lowest",
    "ByVariableLabel": "",
    "IsTotal": 0,
    "SDRID": "CMECMRCU5M",
    "SurveyYearLabel": "1989",
    "SurveyType": "DHS",
    "DenominatorWeighted": "5312",
    "DenominatorUnweighted": "5401",
    "CILow": 77,
    "CIHigh": 102,
}

API_BODY = {"Data": [ROW], "RecordCount": 1}


def _run():
    tool = DHSProgramTool(
        {"name": "DHSProgram_get_data", "fields": {"operation": "get_data"}}
    )
    resp = MagicMock()
    resp.json.return_value = API_BODY
    resp.raise_for_status.return_value = None
    with patch("tooluniverse.dhs_program_tool.requests.get", return_value=resp):
        return tool.run({"indicator_id": "CM_ECMR_C_U5M", "country_code": "KE"})


# Each entry: field, expected value, and why it is the substance of the answer.
_SURFACED = [
    ("characteristic_category", "Wealth quintile", "names the subgroup dimension"),
    ("denominator_unweighted", "5401", "unweighted sample size behind the value"),
    ("ci_low", 77, "lower 95% confidence bound"),
    ("ci_high", 102, "upper 95% confidence bound"),
    ("precision", 0, "decimal places the value is reported to"),
]


@pytest.mark.parametrize("field,expected,_why", _SURFACED)
def test_get_data_surfaces_statistical_fields(field, expected, _why):
    out = _run()
    assert out["status"] == "success"
    row = out["data"][0]
    assert field in row, f"{field} missing: {_why}"
    assert row[field] == expected


def test_existing_fields_unchanged():
    row = _run()["data"][0]
    assert row["value"] == 90
    assert row["characteristic"] == "Lowest"
    assert row["denominator_weighted"] == "5312"
