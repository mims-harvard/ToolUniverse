"""The FAERS essential-report extraction must keep the drug's role and the
whole seriousness criteria set.

`FDADrugAdverseEventDetailTool._extract_essential_fields` is the default shape
returned by the six FAERS report-detail tools (extract_essential=True). Two
fields of the FAERS report that it dropped:

1. `drug.drugcharacterization` -- '1' suspect, '2' concomitant, '3'
   interacting. Measured live 2026-12-12 it is present on every drug row
   (305/305 across 50 warfarin reports). It is the single most important
   qualifier of a drug in a FAERS report: without it a report naming several
   drugs gives no way to tell which one was suspected of causing the reaction.
   No sibling field or tool carries it per report.

2. The seriousness criteria `seriousnessother` and
   `seriousnesscongenitalanomali`. FAERS has six seriousness criteria and
   `serious:1` can be driven by any one of them; 12 of those 50 reports set
   `seriousnessother` and nothing else. The extractor returned only four of
   the six, so a report flagged serious could show no reason it was serious.

Pure extraction test -- no network.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.openfda_adv_tool import (  # noqa: E402
    FDADrugAdverseEventDetailTool,
)

pytestmark = pytest.mark.unit


# A FAERS report shaped like the live payload: one suspect and one concomitant
# drug, and a report that is serious ONLY via `seriousnessother`.
REPORT = {
    "safetyreportid": "100000001",
    "serious": "1",
    "seriousnessother": "1",
    "seriousnesscongenitalanomali": "1",
    "occurcountry": "US",
    "patient": {
        "patientsex": "1",
        "drug": [
            {
                "medicinalproduct": "WARFARIN",
                "drugcharacterization": "1",
                "drugindication": "ATRIAL FIBRILLATION",
            },
            {
                "medicinalproduct": "ASPIRIN",
                "drugcharacterization": "2",
            },
        ],
        "reaction": [{"reactionmeddrapt": "HAEMORRHAGE", "reactionoutcome": "5"}],
    },
}


@pytest.fixture
def tool():
    return FDADrugAdverseEventDetailTool(
        {"name": "test", "fields": {"extract_essential": True}}
    )


def test_essential_keeps_drug_characterization(tool):
    essential = tool._extract_essential_fields(REPORT)
    drugs = essential["patient"]["drug"]
    roles = {d["medicinalproduct"]: d.get("drugcharacterization") for d in drugs}
    assert roles == {"WARFARIN": "1", "ASPIRIN": "2"}, (
        "drugcharacterization dropped -- the suspect/concomitant/interacting "
        "role, the core qualifier of a FAERS drug row"
    )


def test_essential_keeps_all_seriousness_criteria(tool):
    essential = tool._extract_essential_fields(REPORT)
    # This report is serious only via 'other' and 'congenital anomaly'; those
    # criteria must survive or the report shows no reason it is serious.
    assert essential.get("seriousnessother") == "1"
    assert essential.get("seriousnesscongenitalanomali") == "1"
