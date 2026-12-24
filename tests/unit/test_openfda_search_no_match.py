"""An openFDA search that matches nothing is an answer, not an API error."""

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
NO_MATCH = {
    "status": "error",
    "error": "API error (HTTP 404): No matches found!",
    "url": "https://api.fda.gov/drug/shortages.json",
    "status_code": 404,
    "detail": '{ "error": { "code": "NOT_FOUND", "message": "No matches found!" } }',
}


def _run(name, upstream):
    tool = OpenFDASearchTool(CONFIGS[name])
    with patch.object(BaseRESTTool, "run", return_value=dict(upstream)):
        return tool.run({"search": "generic_name:cisplatin"})


def test_no_match_is_an_empty_success():
    result = _run("OpenFDA_search_drug_shortages", NO_MATCH)
    assert result["status"] == "success"
    assert result["data"]["results"] == []
    assert result["data"]["meta"]["results"]["total"] == 0
    assert "no record" in result["metadata"]["note"]


def test_the_hint_of_the_label_search_is_kept():
    result = _run("OpenFDA_search_drug_labels", NO_MATCH)
    assert "retry with the name as free text" in result["metadata"]["note"]


@pytest.mark.parametrize(
    "upstream",
    [
        {**NO_MATCH, "detail": "<html>Not Found</html>"},
        {**NO_MATCH, "status_code": 500},
        {"status": "success", "data": {"results": [1]}},
    ],
)
def test_anything_else_is_passed_on(upstream):
    assert _run("OpenFDA_search_drug_shortages", upstream) == upstream


def test_every_raw_openfda_search_uses_it():
    assert not [n for n, t in CONFIGS.items() if t["type"] == "BaseRESTTool"]
