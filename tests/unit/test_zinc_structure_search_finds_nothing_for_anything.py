"""An empty CartBlanche structure search is the service failing, not "no match".

``ZINC_search_by_smiles`` returned ``{"status": "success", "data": [], "count": 0}``
for every query, which reads as "ZINC has no such compound" -- the one thing it
does not mean. Measured against https://cartblanche22.docking.org on 2026-12-27:
the job is accepted and completes with ``status: SUCCESS``, and its hit list is
empty for benzene, aspirin, paracetamol, ibuprofen and CartBlanche's own example
structures, at dist 0 to 4, against zinc20, zinc22 and both, with the SMILES sent
as a form field and as an uploaded file. Two of those SMILES are the exact
structures of compounds the same service serves by ID:

    CC(=O)Oc1ccccc1C(=O)O  ->  /substance/ZINC000000000053.json
    c1ccccc1               ->  /substance/ZINC6m0000002gSu.json

and the answer names the submitted query itself as missing
(``"zinc22_missing": [""]``). It also never carries a ``zinc20`` hit list,
whatever ``database`` asks for, so only ZINC22 is searched.

SmallWorld (https://sw.docking.org, linked from CartBlanche's own pages) does
answer: the aspirin query above returns ZINC id 53 from ZINC20-All-25Q2 and from
in-stock-25Q2, which is why the error points there.

Offline: the HTTP session is mocked.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import tooluniverse
from tooluniverse.zinc_tool import ZincTool

pytestmark = pytest.mark.unit

CONFIGS = json.loads(
    (Path(tooluniverse.__file__).parent / "data" / "zinc_tools.json").read_text("utf-8")
)
# What the live service answers for every structure.
EMPTY_SUCCESS = {
    "inUCSF": False,
    "status": "SUCCESS",
    "result": {
        "hostname": "135fd9f52af3",
        "logs": [],
        "zinc22": [],
        "zinc22_missing": [""],
    },
    "submission": None,
}


def _response(body):
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = body
    resp.text = str(body)
    return resp


def _tool():
    config = next(c for c in CONFIGS if c["name"] == "ZINC_search_by_smiles")
    tool = ZincTool(config)
    tool.session = MagicMock()
    tool.session.post.return_value = _response({"task": "7e239a09"})
    tool.session.get.return_value = _response(EMPTY_SUCCESS)
    return tool


def test_a_search_that_finds_nothing_is_an_error():
    result = _tool().run(
        {"operation": "search_by_smiles", "smiles": "CC(=O)Oc1ccccc1C(=O)O", "dist": 4}
    )

    assert result["status"] == "error"
    assert "no hits" in result["error"]
    # It has to say whose failure it is, or the caller reads it as absence.
    assert "every SMILES" in result["error"]
    assert "sw.docking.org" in result["error"]
    assert result["task_id"] == "7e239a09"
    assert result["query_smiles"] == "CC(=O)Oc1ccccc1C(=O)O"


def test_hits_are_still_returned_when_the_service_finds_any():
    tool = _tool()
    hit = {"zinc_id": "ZINC6m0000002gSu", "smiles": "c1ccccc1", "db": "zinc22"}
    tool.session.get.return_value = _response(
        {"status": "SUCCESS", "result": {"zinc22": [hit]}}
    )

    result = tool.run({"operation": "search_by_smiles", "smiles": "c1ccccc1"})

    assert result["status"] == "success"
    assert result["count"] == 1
    assert result["data"][0]["zinc_id"] == "ZINC6m0000002gSu"


def test_the_description_says_what_is_searched_and_what_is_not():
    config = next(c for c in CONFIGS if c["name"] == "ZINC_search_by_smiles")

    description = config["description"]
    assert "measured 2026-12-27" in description
    assert "empty hit list" in description
    # The old text promised ZINC20 as a searched database.
    assert "legacy ZINC20" not in description
    assert "zinc20" in config["parameter"]["properties"]["database"]["description"]
