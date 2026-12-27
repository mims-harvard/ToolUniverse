"""Clinical Tables code-lookup tools must carry the readable meaning of a code.

Two tools name a code's meaning as their purpose yet, before this change,
returned only the opaque code:

  HealthConditions_search  the "ICD-10-CM/ICD-9 crosswalk" answered
                           icd10cm_codes="J45.909" and term_icd9_code="493.90"
                           with no name, though the same endpoint carries
                           icd10cm=[{code, name}] ("Unspecified asthma,
                           uncomplicated") and term_icd9_text. A bare code
                           cannot be read without a second lookup.
  HCPCS_search             returned only display="Inj daptomycin (xellia)",
                           an abbreviation, while long_desc holds the official
                           full descriptor and obsolete says whether the code
                           is still valid for billing.

Measured live against clinicaltables.nlm.nih.gov on 2026-12-13; the mocked
payloads below are the shape the API answered.
"""

import json
from pathlib import Path
from unittest.mock import patch

import jsonschema
import pytest

from tooluniverse.clinical_tables_tool import ClinicalTablesTool

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).parents[2]


def _config(name):
    path = _ROOT / "src/tooluniverse/data/clinical_tables_tools.json"
    return next(item for item in json.loads(path.read_text()) if item["name"] == name)


def _run(name, api_response):
    tool = ClinicalTablesTool(_config(name))
    with patch.object(tool, "_make_request", return_value=api_response) as request:
        result = tool.run({"terms": "x", "max_results": 2})
    return result, request.call_args.args[1]


def test_conditions_crosswalk_carries_the_readable_icd_targets():
    api_response = [
        1,
        ["366"],
        {
            "icd10cm": [
                [{"code": "J45.909", "name": "Unspecified asthma, uncomplicated"}]
            ],
            "icd10cm_codes": ["J45.909"],
            "term_icd9_code": ["493.90"],
            "term_icd9_text": [
                "Asthma, unspecified type, without mention of status asthmaticus"
            ],
        },
        [["Asthma", "Asthma"]],
    ]
    result, params = _run("HealthConditions_search", api_response)

    # The wrapper must have asked the endpoint for the readable targets.
    ef = set(params["ef"].split(","))
    assert "icd10cm" in ef
    assert "term_icd9_text" in ef

    assert result["status"] == "success"
    row = result["data"]["results"][0]
    # The structured crosswalk target (code + name), not only the bare code.
    assert row["icd10cm"] == [
        {"code": "J45.909", "name": "Unspecified asthma, uncomplicated"}
    ]
    assert row["icd10cm_codes"] == "J45.909"
    assert (
        row["term_icd9_text"]
        == "Asthma, unspecified type, without mention of status asthmaticus"
    )
    jsonschema.validate(
        result["data"], _config("HealthConditions_search")["return_schema"]
    )


def test_hcpcs_carries_full_descriptor_and_obsolete_flag():
    api_response = [
        1,
        ["J0873"],
        {
            "long_desc": [
                "Injection, daptomycin (xellia), not therapeutically equivalent to j0878 or j0872, 1 mg"
            ],
            "obsolete": ["false"],
        },
        [["J0873", "Inj daptomycin (xellia)"]],
    ]
    result, params = _run("HCPCS_search", api_response)

    ef = set(params.get("ef", "").split(","))
    assert "long_desc" in ef
    assert "obsolete" in ef

    assert result["status"] == "success"
    row = result["data"]["results"][0]
    assert row["display"] == "Inj daptomycin (xellia)"
    assert (
        row["long_desc"]
        == "Injection, daptomycin (xellia), not therapeutically equivalent to j0878 or j0872, 1 mg"
    )
    assert row["obsolete"] == "false"
    jsonschema.validate(result["data"], _config("HCPCS_search")["return_schema"])
