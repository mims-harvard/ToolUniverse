"""MCSA_get_entry: each mechanism must carry its components_summary.

M-CSA attaches a components_summary to every mechanism -- a plain-language
roll-up of the elementary step types ("bimolecular nucleophilic addition,
proton transfer, intermediate formation, ...") distinct from the prose
mechanism_text and from step_count, and the one concise statement of what
the mechanism does. The wrapper dropped it from the detail record of a tool
whose purpose is enzyme catalytic mechanisms.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.mcsa_tool import MCSATool

pytestmark = pytest.mark.unit


def _config():
    with open("src/tooluniverse/data/mcsa_tools.json") as fh:
        return next(t for t in json.load(fh) if t["name"] == "MCSA_get_entry")


def _run():
    # Mirrors the live entry/2 reaction.mechanisms shape.
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = {
        "mcsa_id": 2,
        "enzyme_name": "Beta-lactamase",
        "reaction": {
            "ec": "3.5.2.6",
            "mechanisms": [
                {
                    "mechanism_id": 2,
                    "is_detailed": True,
                    "rating": 3,
                    "mechanism_text": "Ser70 attacks the beta-lactam carbonyl...",
                    "components_summary": (
                        "bimolecular nucleophilic addition, proton transfer, "
                        "intermediate formation"
                    ),
                    "steps": [{}, {}],
                    "references": [],
                }
            ],
        },
    }
    with patch("tooluniverse.mcsa_tool.requests.get", return_value=response):
        return MCSATool(_config()).run({"mcsa_id": 2})


def test_components_summary_reaches_the_caller():
    """The mechanism's components_summary is present and non-empty."""
    mechanisms = _run()["data"]["mechanisms"]
    assert mechanisms[0]["components_summary"] == (
        "bimolecular nucleophilic addition, proton transfer, intermediate formation"
    )


def test_return_schema_declares_components_summary():
    """The mechanisms item schema lists components_summary."""
    schema = json.dumps(_config()["return_schema"])
    assert "components_summary" in schema
    mech_item = _config()["return_schema"]["oneOf"][0]["properties"]["mechanisms"][
        "items"
    ]["properties"]
    assert "components_summary" in mech_item
