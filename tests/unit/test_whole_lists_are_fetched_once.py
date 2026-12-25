"""ClinGen dosage and FinnGen phenotypes: services that only send the whole list."""

from unittest.mock import MagicMock

import pytest

from tooluniverse import response_cache
from tooluniverse.clingen_dosage_tool import ClinGenDosageTool
from tooluniverse.finngen_tool import FinnGenTool

pytestmark = pytest.mark.unit

FILLER = "x" * response_cache.MIN_CHARS  # makes the list one that is kept
CURATIONS = {
    "rows": [
        {"symbol": "A", "grch38": "chr1:10-20", "filler": FILLER},
        {"symbol": "B", "grch38": "chr2:10-20"},
    ]
}
PHENOTYPES = [
    {"phenocode": "A1", "phenostring": FILLER, "category": "c", "num_cases": 5},
    {"phenocode": "B1", "phenostring": "b", "category": "c", "num_cases": 9},
]


@pytest.fixture(autouse=True)
def _nothing_kept():
    response_cache.clear()
    yield
    response_cache.clear()


def _clingen(operation, **arguments):
    tool = ClinGenDosageTool({"name": "x", "fields": {"operation": operation}})
    result = tool.run(arguments)
    return result["status"], [r["symbol"] for r in result.get("data", [])]


def _finngen(**arguments):
    tool = FinnGenTool({"name": "x", "fields": {"endpoint_type": "list_phenotypes"}})
    result = tool.run(arguments)
    return result["status"], [r["phenocode"] for r in result.get("data", [])]


def test_clingen_list_serves_both_searches(monkeypatch):
    get = MagicMock()
    get.return_value.json.return_value = CURATIONS
    monkeypatch.setattr("tooluniverse.clingen_dosage_tool.requests.get", get)
    region = {"chromosome": "2", "start": 1, "end": 15}
    for _ in range(2):
        assert _clingen("dosage_by_gene", gene="a") == ("success", ["A"])
        assert _clingen("dosage_region_search", **region) == ("success", ["B"])
    assert get.call_count == 1


def test_finngen_list_serves_every_search(monkeypatch):
    get = MagicMock()
    get.return_value.json.return_value = PHENOTYPES
    monkeypatch.setattr("tooluniverse.finngen_tool.requests.get", get)
    assert _finngen() == ("success", ["B1", "A1"])
    assert _finngen(query="a1") == ("success", ["A1"])
    assert get.call_count == 1


@pytest.mark.parametrize("answer", [{"message": FILLER}, ValueError("not JSON")])
def test_an_answer_that_is_not_the_list_is_not_kept(monkeypatch, answer):
    get = MagicMock()
    get.return_value.json.side_effect = [answer, CURATIONS]
    monkeypatch.setattr("tooluniverse.clingen_dosage_tool.requests.get", get)
    assert _clingen("dosage_by_gene", gene="a")[0] == "error"
    assert _clingen("dosage_by_gene", gene="a") == ("success", ["A"])
