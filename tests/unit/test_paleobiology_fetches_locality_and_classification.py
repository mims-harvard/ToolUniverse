"""Paleobiology occurrence records must carry where the fossil was found, how
old it is placed, and its taxonomic classification.

PBDB's ``occs/list`` returns only a bare identifier block unless the request
names ``show=`` output blocks. The tool's endpoint named none, so every
occurrence came back as an id, a taxon name and an age range with no locality
(country/state/county, lat/lng), no geological formation, no environment and no
higher classification (phylum..family) -- all of which PBDB returns on the same
call once the blocks are requested. These are the substance of a fossil record.

The endpoint/schema assertions are the measured guard (they fail on the
pre-fix config); the live test confirms the fields actually reach the caller.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.paleobiology_tool import PaleobiologyRESTTool

pytestmark = pytest.mark.unit

_CONFIG = json.loads(
    (
        Path(__file__).resolve().parents[2]
        / "src/tooluniverse/data/paleobiology_tools.json"
    ).read_text()
)[0]


def test_endpoint_requests_locality_strat_env_and_classification_blocks():
    endpoint = _CONFIG["fields"]["endpoint"]
    for block in ("class", "coords", "loc", "strat", "lith", "env"):
        assert block in endpoint.split("show=", 1)[-1], block


def test_schema_declares_the_fetched_compact_fields():
    props = _CONFIG["return_schema"]["properties"]["records"]["items"]["properties"]
    # classification, geography, stratigraphy, environment -- each is only
    # returned because a show block was added, and was undeclared before.
    for field in ("phl", "cll", "fml", "gnl", "cc2", "stp", "cny", "sfm", "env"):
        assert field in props, field
    # lat/lng come back as strings under PBDB's default vocab, not numbers.
    assert "string" in props["lat"]["type"]
    assert "string" in props["lng"]["type"]


@pytest.mark.network
def test_live_occurrence_carries_locality_and_classification():
    tool = PaleobiologyRESTTool(_CONFIG)
    result = tool.run({"taxon": "Tyrannosaurus", "limit": 5})
    assert result["status"] == "success"
    records = result["data"]["records"]
    assert records
    # at least one record carries the location and the classification
    assert any(r.get("cc2") and r.get("lat") for r in records)
    assert any(r.get("phl") and r.get("cll") and r.get("fml") for r in records)
    assert any(r.get("sfm") or r.get("env") for r in records)
