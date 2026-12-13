"""Mcule_get_compound returned a hand-picked subset of a detail record.

`Mcule_get_compound` is the detail tool of the Mcule family -- its own
description calls it "full chemical data" to fetch after a lookup. Measured
live on MCULE-3199019536 (aspirin) on 2026-12-13, before the fix, it returned
9 top-level keys and 10 of the 26 computed property descriptors the same
`/compound/{id}/` response already carried.

The dropped fields are the substance of a compound-PURCHASING platform:

* `properties.undef_stereocenters` / `known_stereocenters` /
  `unknown_stereocenters` (and the `*_ct_bonds` analogues) -- the tool kept the
  `stereocenters` total and `stereo_type`, but not whether those centres are
  defined, which is what tells a single purchasable stereoisomer from a
  stereo-mixture. aspirin: undef_stereocenters 0.
* `properties.r3_violations` -- the Rule-of-3 fragment filter, companion to the
  `r5_violations` the tool already returned (aspirin: 2).
* `properties.refractivity` and the atom-composition counts.
* top-level `mol` -- the MDL molfile, the only 2D-coordinate structure here.
* top-level `components` -- the component records that mark a mixture/salt.

The fix passes the full property dict through and adds `mol` and `components`.
Guarded as a measured list because no count rule decides a narrow selection --
these entries are each the substance the description promises.
"""

import json
import pathlib

import pytest

pytestmark = pytest.mark.unit

REPO = pathlib.Path(__file__).resolve().parents[2]
SRC = REPO / "src" / "tooluniverse"
DATA = SRC / "data"


def _source():
    return (SRC / "mcule_tool.py").read_text()


def _schema():
    cfg = json.loads((DATA / "mcule_tools.json").read_text())
    tool = [t for t in cfg if t["name"] == "Mcule_get_compound"][0]
    return json.dumps(tool["return_schema"]), tool["description"]


def test_get_compound_passes_the_full_property_set_through():
    source = _source()
    # The old read hand-picked ten properties with properties.get(...). The fix
    # passes the whole dict through, so the tool cannot silently narrow it again.
    assert '"properties": dict(properties)' in source, (
        "Mcule_get_compound must pass the full Mcule property set through, not "
        "a hand-picked subset"
    )


def test_get_compound_returns_the_structure_and_components():
    source = _source()
    assert '"mol": data.get("mol")' in source, (
        "the MDL molfile (2D structure) is part of the full chemical record"
    )
    assert '"components": data.get("components"' in source, (
        "the component records mark a mixture/salt and were dropped"
    )


def test_get_compound_schema_declares_the_widened_fields():
    schema, description = _schema()
    for key in (
        '"undef_stereocenters"',
        '"known_stereocenters"',
        '"r3_violations"',
        '"refractivity"',
        '"mol"',
        '"components"',
    ):
        assert key in schema, (
            f"Mcule_get_compound return_schema must declare {key} now that the "
            "tool returns it"
        )
    # The description was trimmed to the ten properties it used to return; it
    # now has to name the stereocentre breakdown it promises.
    assert "stereocenter" in description.lower()
