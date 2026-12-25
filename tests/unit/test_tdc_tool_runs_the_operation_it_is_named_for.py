"""Each TDC tool runs the operation its own name promises.

One class serves both tools and chose its operation from ``arguments["operation"]``,
defaulting to ``load_dataset``. Neither config declared that key and neither set
``fields.operation``, so ``TDC_list_datasets {"problem": "ADME"}`` -- the call its
own schema describes, every declared parameter supplied -- ran *load_dataset* and
answered "Parameter 'name' is required for load_dataset", blaming a parameter it
does not declare for an operation the caller never asked for. Only the shipped
examples worked, because they each passed the undeclared key.

ToolUniverse already injects the key from ``fields.operation`` before a tool runs
(``_apply_operation_default``). These two configs were simply never given one.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.base_tool import resolve_configured_operation

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "tdc_dataset_tools.json"
)
EXPECTED = {
    "TDC_load_dataset": "load_dataset",
    "TDC_list_datasets": "list_datasets",
}


def _configs():
    return {c["name"]: c for c in json.loads(CONFIG.read_text(encoding="utf-8"))}


@pytest.mark.parametrize("name, operation", sorted(EXPECTED.items()))
def test_the_config_fixes_the_operation(name, operation):
    assert resolve_configured_operation(_configs()[name]) == operation


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_no_example_has_to_pass_the_operation(name):
    """An example that supplies the key hides the defect instead of showing it."""
    for example in _configs()[name].get("test_examples") or []:
        assert "operation" not in example


@pytest.mark.parametrize("name, operation", sorted(EXPECTED.items()))
def test_a_call_with_only_its_declared_inputs_runs_that_operation(
    name, operation, monkeypatch
):
    """The dispatch itself, not just the config that feeds it."""
    from tooluniverse import ToolUniverse
    from tooluniverse import tdc_dataset_tool

    monkeypatch.setattr(tdc_dataset_tool, "TDC_AVAILABLE", True)
    ran = []
    monkeypatch.setattr(
        tdc_dataset_tool.TDCDatasetTool,
        "_handle_list_datasets",
        lambda self, problem: (
            ran.append(("list_datasets", problem)) or {"status": "ok"}
        ),
    )
    monkeypatch.setattr(
        tdc_dataset_tool.TDCDatasetTool,
        "_handle_load_dataset",
        lambda self, problem, dataset, rows: (
            ran.append(("load_dataset", problem)) or {"status": "ok"}
        ),
    )

    tu = ToolUniverse()
    tu.load_tools()
    arguments = {"problem": "ADME"}
    if operation == "load_dataset":
        arguments["name"] = "Caco2_Wang"
    tu.run_one_function({"name": name, "arguments": arguments})

    assert ran == [(operation, "ADME")], (
        f"{name} ran {ran} for a call that supplies only what it declares"
    )
