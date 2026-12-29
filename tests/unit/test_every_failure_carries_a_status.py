"""A failure says so in ``status``, however the tool built it.

``docs/guide/coding_api.rst`` tells callers to check ``status == "error"``.
Many tools return ``{"error": ...}`` or ``{"success": False, "error": ...}``,
and a few search tools ``[{"error": ...}]``. A caller read all three as results.
"""

import asyncio

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.swissdock_tool import SwissDockTool
from tooluniverse.utils import with_failure_status

pytestmark = pytest.mark.unit

WITHOUT_STATUS = [
    {"error": "no key"},
    {"success": False, "error": "no such molecule"},
    {"ok": False, "error": {"code": 500, "message": "down"}},
    {"status": None, "error": "down", "query": "x"},
]
RESULTS = [
    {"results": [1]},
    {"error": None, "data": [1]},
    {"error": "", "data": [1]},
    {"error": 0.05, "estimate": 1.2},  # a standard error, not a failure
    {"success": True, "error": "one of three sources was down", "data": [1]},
    {"status": "success", "data": {"error": "x"}},
    {"status": "loading", "error": "retry shortly"},
    [],
    [{"term": "MEDICATION ERROR", "error": "x", "count": 3}],
    [{"error": "first failed"}, {"accession": "SRR1", "files": []}],
    "text",
    None,
]


@pytest.mark.parametrize("answer", WITHOUT_STATUS)
def test_a_failure_gets_its_status_and_keeps_its_fields(answer):
    assert with_failure_status(answer) == {**answer, "status": "error"}


def test_a_failure_in_a_list_is_no_hit():
    row = {"title": "Error", "error": "PMC API request failed", "retryable": True}
    assert with_failure_status([row]) == {
        "status": "error",
        "error": "PMC API request failed",
        "data": [row],
    }


@pytest.mark.parametrize("answer", RESULTS)
def test_results_are_left_as_they_are(answer):
    assert with_failure_status(answer) is answer


class _Tool:
    def __init__(self, answer):
        self.answer = answer

    def run(self, arguments):
        return self.answer


@pytest.fixture(scope="module")
def engine():
    tu = ToolUniverse()
    tu.load_tools(include_tools=["visualize_protein_structure_3d"])
    yield tu
    tu.close()


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("answer", [{"error": "no key"}, [{"error": "down"}]])
def test_each_way_of_calling_a_tool_applies_it(
    engine, monkeypatch, answer, asynchronous
):
    monkeypatch.setattr(engine, "_get_tool_instance", lambda *a, **k: _Tool(answer))
    call = {"name": "visualize_protein_structure_3d", "arguments": {"pdb_id": "1CRN"}}
    if asynchronous:
        result = asyncio.run(engine.run_one_function_async(call))
    else:
        result = engine.run_one_function(call)
    assert result["status"] == "error"
    assert result["error"] in ("no key", "down")


def test_the_structure_viewer_without_a_structure(engine):
    pytest.importorskip("py3Dmol")
    result = engine.run_one_function(
        {"name": "visualize_protein_structure_3d", "arguments": {}}, validate=False
    )
    assert result["status"] == "error"
    assert "pdb_id" in result["error"]


@pytest.mark.parametrize("operation", ["check_job_status", "retrieve_results"])
def test_swissdock_being_down_is_not_a_failed_job(monkeypatch, operation):
    """It answered success with job_status ERROR, so a running job was given up."""

    def refuse(*args, **kwargs):
        raise ConnectionError("refused")

    monkeypatch.setattr("tooluniverse.swissdock_tool.requests.get", refuse)
    tool = SwissDockTool({"name": "x", "fields": {"operation": operation}})
    result = asyncio.run(tool.run({"session_id": "123"}))
    assert result["status"] == "error"
    assert "may be running" in result["error"]
    assert "data" not in result


def test_a_missing_database_is_not_an_empty_result(monkeypatch):
    from tooluniverse.euhealth import tools_runtime

    monkeypatch.setattr(tools_runtime, "_maybe_force_keyword", lambda m: "missing_db")
    result = tools_runtime.euhealthinfo_search_cancer()
    assert result["status"] == "error"
    assert "euhealth.db missing" in result["error"]
