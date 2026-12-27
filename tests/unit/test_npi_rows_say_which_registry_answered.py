"""A declared field that an envelope change quietly stopped populating.

`NPIProvider_search` queries one of two NPPES tables -- `npi_idv` for people,
`npi_org` for organisations -- and an individual's row and an organisation's
row come back with the same five keys. `is_organization`, declared in
`clinical_tables_tools.json`, is the only thing in a reply that says which one
answered.

#824 moved every ClinicalTablesTool payload under `data`. The code that stamps
the field tested `"results" in result` against the top level, so from that
commit the condition was never true and the field was never written: declared
in the schema, described in the docs, and absent from every reply. The one test
that checked it lives in `tests/tools/`, which runs only on
`workflow_dispatch`, so three releases went by without a word -- it failed with
`KeyError: 'is_organization'`, not with a message about the tool.

This test is offline and therefore runs on every pull request, which is the
part that was missing.

Negative control (2026-11-28): restoring the `"results" in result` condition
fails both parametrised cases.
"""

from unittest.mock import patch

import pytest

from tooluniverse.clinical_tables_tool import ClinicalTablesTool

pytestmark = pytest.mark.unit

CONFIG = {
    "name": "NPIProvider_search",
    "type": "ClinicalTablesTool",
    "parameter": {"type": "object", "properties": {}},
}

# What Clinical Tables answers: [total, codes, extras-by-field, display-rows].
NPPES_REPLY = [
    2,
    ["1336939388", "1316879802"],
    {
        "name.full": ["SMITH, LAILA", "SMITH, DEASA"],
        "NPI": ["1336939388", "1316879802"],
        "provider_type": ["Psychologist", "Counselor"],
        "addr_practice.full": ["4234 CASCADE RD SE", "1 MAIN ST"],
    },
    [[], []],
]


def _rows(organization):
    tool = ClinicalTablesTool(CONFIG)
    with patch.object(
        ClinicalTablesTool, "_make_request", return_value=NPPES_REPLY
    ) as called:
        result = tool.run({"terms": "smith", "organization": organization})
    assert called.called, "the stub must stand in for the real request"
    assert result["status"] == "success", result
    return result["data"]["results"]


@pytest.mark.parametrize("organization", [False, True])
def test_every_row_says_which_registry_answered(organization):
    """Each row carries the flag, with the value the query asked for."""
    rows = _rows(organization)
    assert rows, "the stubbed reply has two rows"
    for row in rows:
        assert "is_organization" in row, (
            "is_organization is declared in clinical_tables_tools.json and is "
            "the only field distinguishing an individual from an organisation"
        )
        assert row["is_organization"] is organization


def test_the_field_is_not_merely_present():
    """Both values must be reachable, or a constant would pass the test above."""
    assert {row["is_organization"] for row in _rows(False)} == {False}
    assert {row["is_organization"] for row in _rows(True)} == {True}
