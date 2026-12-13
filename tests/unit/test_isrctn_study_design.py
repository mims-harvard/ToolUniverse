"""Guard: ISRCTN detailed records carry the interventional study design.

Measured against the live ISRCTN API on 2026-12-13. The detailed record
(ISRCTN_get_trial, and ISRCTN_search_trials_fielded) returned only the
top-level labels primary_study_design ("Interventional") and
secondary_study_design, and dropped the fields a reader needs to judge a trial
-- whether it is randomised (allocation), blinded (masking), how arms are
assigned (assignment), the control type (control) and the clinical purpose
(purposes). Those live under trialDesign/interventionalTrialDesign and were
parsed by nothing, so "is this an RCT?" could not be answered from the record.

The pre-fix wrapper returns a detailed record with no study_design key, so the
assertions here are RED on origin/main.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.isrctn_tool import ISRCTNGetTrialTool, ISRCTNSearchTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = json.loads((ROOT / "src/tooluniverse/data/isrctn_tools.json").read_text())

# A trial record carrying the interventionalTrialDesign block exactly as the
# live API nests it under trial/trialDesign.
XML = """<root xmlns="http://www.67bricks.com/isrctn" totalCount="1">
  <fullTrial>
    <trial>
      <isrctn>12336055</isrctn>
      <trialDescription><title>CGM trial</title></trialDescription>
      <trialDesign>
        <primaryStudyDesign>Interventional</primaryStudyDesign>
        <secondaryStudyDesign>Randomised parallel trial</secondaryStudyDesign>
        <interventionalTrialDesign>
          <allocation>Randomized controlled trial</allocation>
          <masking>Double-blind</masking>
          <assignment>Parallel</assignment>
          <control>Placebo</control>
          <purposes>
            <purpose>Treatment</purpose>
            <purpose>Prevention</purpose>
          </purposes>
        </interventionalTrialDesign>
      </trialDesign>
    </trial>
  </fullTrial>
</root>"""


def _config(name):
    return next(config for config in CONFIGS if config["name"] == name)


def test_get_trial_parses_interventional_study_design(monkeypatch):
    """ISRCTN_get_trial surfaces allocation/masking/control/purpose."""
    monkeypatch.setattr(ISRCTNGetTrialTool, "_query", lambda _s, _p: XML)
    record = ISRCTNGetTrialTool(_config("ISRCTN_get_trial")).run(
        {"isrctn_id": "ISRCTN12336055"}
    )["data"]

    sd = record["study_design"]
    assert sd["allocation"] == "Randomized controlled trial"
    assert sd["masking"] == "Double-blind"
    assert sd["assignment"] == "Parallel"
    assert sd["control"] == "Placebo"
    assert sd["purposes"] == ["Treatment", "Prevention"]


def test_fielded_search_carries_study_design(monkeypatch):
    """The fielded (detailed) search carries study_design per trial."""
    monkeypatch.setattr(ISRCTNSearchTool, "_query", lambda _s, _p: XML)
    trials = ISRCTNSearchTool(_config("ISRCTN_search_trials_fielded")).run(
        {"q": "condition:diabetes", "limit": 3}
    )["data"]

    assert trials[0]["study_design"]["allocation"] == "Randomized controlled trial"


def test_free_text_search_stays_lean(monkeypatch):
    """The non-detailed free-text search does not add study_design."""
    monkeypatch.setattr(ISRCTNSearchTool, "_query", lambda _s, _p: XML)
    trials = ISRCTNSearchTool(_config("ISRCTN_search_trials")).run(
        {"query": "diabetes", "limit": 3}
    )["data"]

    assert "study_design" not in trials[0]
