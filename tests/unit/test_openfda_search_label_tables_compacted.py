"""The raw label search gets the same table compaction the FDA_get_* tools do.

Defect this covers
------------------
#1260 wrote ``_html_table_to_text`` / ``_compact_label_tables`` for exactly this
and wired it into ``FDADrugLabelTool.run`` only. ``OpenFDA_search_drug_labels``
is an ``OpenFDASearchTool``, which extends ``BaseRESTTool`` rather than
``FDATool``, so the 153 ``FDA_get_*`` tools got the compaction and the raw label
search did not. Measured live 2026-12-28,
``{"search": "openfda.brand_name:ozempic", "limit": 1}`` answered 405,258
characters for ONE label, 221,462 of them five ``*_table`` fields of raw SPL
HTML repeating what the prose sections already say. With the compaction wired
in the same call answers 250,327 characters: 38.2% smaller, 70.0% of the table
bytes gone.

Twelve tools share ``OpenFDASearchTool``, one per openFDA endpoint, and only
drug/label.json serves SPL tables. ``test_a_non_label_endpoint_is_untouched``
is the half of this that keeps the other eleven answering byte-for-byte what
they answered before.

Everything mocks the HTTP layer; no network. The upstream answer is served
through ``BaseRESTTool.run``, the seam the neighbouring
``test_openfda_search_no_match`` uses.
"""

import copy
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.base_rest_tool import BaseRESTTool
from tooluniverse.openfda_tool import OpenFDASearchTool

pytestmark = pytest.mark.unit

CONFIGS = {
    tool["name"]: tool
    for tool in json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src/tooluniverse/data/openfda_tools.json"
        ).read_text()
    )
}

# An SPL table of the shape openFDA actually serves: a caption, a header row
# with a rowspan, and numbers that must survive the rendering.
TABLE_HTML = (
    "<table><caption>Table 1. Change in HbA1c</caption>"
    '<tr><th rowspan="2">Population</th><th>Placebo</th><th>OZEMPIC 1 mg</th>'
    "</tr><tr><td>ITT (N)</td><td>129</td><td>130</td></tr>"
    "<tr><td>Change at week 30</td><td>-0.1</td><td>-1.6</td></tr></table>"
)


def _label_answer():
    return {
        "status": "success",
        "url": "https://api.fda.gov/drug/label.json",
        "data": {
            "meta": {"results": {"skip": 0, "limit": 1, "total": 1}},
            "results": [
                {
                    "id": "abc",
                    "openfda": {"brand_name": ["OZEMPIC"]},
                    "clinical_studies": ["See Table 1."],
                    "clinical_studies_table": [TABLE_HTML],
                    "adverse_reactions_table": [TABLE_HTML],
                }
            ],
        },
        "metadata": {"returned": 1},
    }


def _run(tool_name, upstream):
    tool = OpenFDASearchTool(CONFIGS[tool_name])
    with patch.object(BaseRESTTool, "run", return_value=copy.deepcopy(upstream)):
        return tool.run({"search": "openfda.brand_name:ozempic", "limit": 1})


def test_label_tables_come_back_as_text_not_raw_html():
    row = _run("OpenFDA_search_drug_labels", _label_answer())["data"]["results"][0]

    for field in ("clinical_studies_table", "adverse_reactions_table"):
        rendered = row[field][0]
        assert "<table" not in rendered and "<td>" not in rendered, (
            f"{field} is still raw SPL HTML; the compaction #1260 wrote for "
            "exactly this is not reached from OpenFDASearchTool.run"
        )
        assert "|" in rendered, f"{field} should be pipe-delimited text"
        assert len(rendered) < len(TABLE_HTML)


def test_no_number_and_no_text_is_lost_in_the_rendering():
    row = _run("OpenFDA_search_drug_labels", _label_answer())["data"]["results"][0]
    rendered = row["clinical_studies_table"][0]

    for token in (
        "Table 1. Change in HbA1c",
        "Population",
        "Placebo",
        "OZEMPIC 1 mg",
        "ITT (N)",
        "129",
        "130",
        "-0.1",
        "-1.6",
    ):
        assert token in rendered, f"{token!r} was dropped by the rendering"
    # The prose section beside the table is untouched.
    assert row["clinical_studies"] == ["See Table 1."]
    assert row["openfda"] == {"brand_name": ["OZEMPIC"]}


def test_a_non_label_endpoint_is_untouched():
    """Eleven of the twelve tools on this class serve other endpoints."""
    upstream = {
        "status": "success",
        "url": "https://api.fda.gov/device/510k.json",
        "data": {
            "meta": {"results": {"skip": 0, "limit": 1, "total": 1}},
            # A device record that happens to carry a `*_table` key must not be
            # reshaped: the gate is the endpoint the config names.
            "results": [{"k_number": "K123456", "device_name_table": [TABLE_HTML]}],
        },
    }
    result = _run("OpenFDA_search_device_510k", upstream)

    assert result == upstream


def test_the_declaration_no_longer_calls_the_tables_html():
    """A declaration that still promises HTML is itself a defect."""
    items = CONFIGS["OpenFDA_search_drug_labels"]["return_schema"]["oneOf"][0][
        "properties"
    ]["results"]["items"]["properties"]
    for field in ("active_ingredient_table", "purpose_table"):
        description = items[field]["description"]
        assert "HTML table markup" not in description, (
            f"{field} is returned as text and declared as HTML"
        )
        assert "pipe-delimited" in description
