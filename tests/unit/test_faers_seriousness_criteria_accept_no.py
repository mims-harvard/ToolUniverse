"""The FAERS seriousness criteria could only be asked one way round.

``seriousnessdeath`` and its four siblings were declared ``enum: ["Yes"]``, so
``"No"`` was refused by schema validation; and where validation did not reach
it, ``_map_value`` dropped the filter instead of applying it, returning every
report to a caller who had asked for the reports where the criterion was NOT
met.

openFDA does hold the other value. Measured 2026-12-27 for
``patient.drug.openfda.generic_name:"VASOPRESSIN"`` (4,443 reports):

    seriousnessdeath:"1"          1,738      count=seriousnessdeath -> 1: 1738
    seriousnessdeath:"2"          1,351                                2: 1351
    _missing_:seriousnessdeath    1,354

so "No" means "the report says the criterion was not met", which is not the
complement of "Yes" -- a third of these reports state neither. The parameter
descriptions now say that, because "No" plus "Yes" not summing to the total is
otherwise read as reports going missing.
"""

import json
from pathlib import Path

import pytest

import tooluniverse
from tooluniverse.openfda_adv_tool import (
    HUMAN_TO_FDA_MAP,
    FDACountAdditiveReactionsTool,
)

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"
FILES = [
    "fda_drug_adverse_event_tools.json",
    "fda_drug_adverse_event_detail_tools.json",
]
CRITERIA = [
    "seriousnessdeath",
    "seriousnesshospitalization",
    "seriousnessdisabling",
    "seriousnesslifethreatening",
    "seriousnessother",
]


def _criterion_parameters():
    for file_name in FILES:
        for tool in json.loads((DATA / file_name).read_text("utf-8")):
            properties = (tool.get("parameter") or {}).get("properties") or {}
            for name, spec in properties.items():
                if name in CRITERIA:
                    yield tool["name"], name, spec


def test_every_criterion_parameter_offers_both_answers():
    found = list(_criterion_parameters())

    assert len(found) >= 7, found
    for tool_name, name, spec in found:
        assert spec["enum"] == ["Yes", "No"], (tool_name, name, spec["enum"])
        assert "1,354 carry neither" in spec["description"], (tool_name, name)


@pytest.mark.parametrize("criterion", CRITERIA)
def test_the_shared_value_map_renders_both(criterion):
    assert HUMAN_TO_FDA_MAP[criterion] == {"Yes": "1", "No": "2"}


def test_no_reaches_the_query_instead_of_removing_the_filter():
    config = next(
        t
        for t in json.loads((DATA / FILES[0]).read_text("utf-8"))
        if t["name"] == "FAERS_count_additive_adverse_reactions"
    )
    tool = FDACountAdditiveReactionsTool(config)

    error, query = tool._build_search_query(
        {"medicinalproducts": ["VASOPRESSIN"], "seriousnessdeath": "No"}
    )

    assert error is None
    assert 'seriousnessdeath:"2"' in query


def test_an_unknown_value_is_still_refused_and_names_both():
    config = next(
        t
        for t in json.loads((DATA / FILES[0]).read_text("utf-8"))
        if t["name"] == "FAERS_count_additive_adverse_reactions"
    )

    error, value = FDACountAdditiveReactionsTool(config)._map_value(
        "seriousnessdeath", "maybe"
    )

    assert value is None
    assert "['Yes', 'No']" in error
