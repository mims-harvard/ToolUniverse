"""A bare number needs its unit named where the caller will look.

`WHOEurope_get_measure_data` returns rows like
`{"country": "KGZ", "year": 1981, "value": 4011.0, "display": "4011"}`. Run
live on 2026-12-24, HFAMDB_136 has unit "number of deaths" and HFA_22 has
"deaths per 1000 population" -- and on the row both are a bare number. The unit
is returned, in `metadata.measure.unit`, and that is the ONLY place it appears,
so a caller who reads the description and not the metadata can add a count to a
rate without anything stopping them.

The metadata tool's description already leads with "unit". This one's did not
mention it, which is the gap: the tool that hands over the numbers is the one
that has to say what they count.

Config-only assertions -- no network.
"""

import json
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "who_europe_tools.json"
)


def _config(name):
    for entry in json.loads(CONFIG.read_text("utf-8")):
        if entry["name"] == name:
            return entry
    raise AssertionError(f"{name} is not in who_europe_tools.json")


def test_the_data_tool_says_where_the_unit_is():
    description = _config("WHOEurope_get_measure_data")["description"]
    assert "metadata.measure.unit" in description, (
        "the tool that returns the numbers has to name the field that says "
        "what they count"
    )


def test_it_warns_before_the_mistake_rather_than_after():
    """Naming the field is not enough if nothing says why it matters."""
    description = _config("WHOEurope_get_measure_data")["description"]
    assert "before comparing or summing" in description
    # The two real units that make the hazard concrete, both measured live.
    assert "number of deaths" in description
    assert "per 1000 population" in description


def test_the_metadata_tool_still_leads_with_the_unit():
    """The other half of the pair: don't lose what was already right."""
    description = _config("WHOEurope_get_measure_metadata")["description"]
    assert "unit" in description.split(":", 1)[1][:80], (
        "metadata's description named unit first; it should stay that way"
    )
