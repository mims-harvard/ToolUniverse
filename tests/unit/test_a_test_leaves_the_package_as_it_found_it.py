"""A test that swaps the generated SDK out must swap it back.

`TestSDKIntegration` in tests/integration/test_coding_api_integration.py
generates a fresh SDK into a temporary directory, evicts every
`tooluniverse.tools*` module from `sys.modules`, and puts that directory on
`sys.path`. All three are reasonable things to do; leaving the first two in
place afterwards is not.

The damage is invisible where it is caused and lands on a different file. A
test module that imported a wrapper at collection time holds the function
object from the real package. Once the eviction has happened, that module's own
`patch("tooluniverse.tools.<wrapper>.get_shared_client")` imports the wrapper
again -- a second module object -- and patches that, so the function the test
calls never sees the mock and the assertion fails on `call_args` being None.

Measured on 2026-12-29: running tests/integration/test_coding_api_integration.py
and then tests/unit/test_dailymed_search_spls_limit_alias.py in one process
failed `test_generated_wrapper_can_forward_limit_without_default_pagesize_masking_it`
on origin/main, in a tree where that file passes on its own. It surfaced from a
shard reshuffle rather than from any change to either file, which is the
argument for a test: nothing about the pair is visible in a diff, and which
tests share a process is decided by a file list and a worker count.

This file does not run the SDK class -- generating an SDK takes minutes. It
holds the class to the contract instead: whatever it takes out of `sys.modules`
it must put back, and the objects must be the same objects.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_SOURCE = (
    Path(__file__).resolve().parents[1]
    / "integration"
    / "test_coding_api_integration.py"
)


def _class_body(name: str) -> ast.ClassDef:
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"), filename=str(_SOURCE))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise AssertionError(f"{name} is gone from {_SOURCE.name}")


def _method(klass: ast.ClassDef, name: str) -> ast.FunctionDef:
    for node in klass.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"{klass.name} has no {name}")


def test_the_sdk_test_keeps_what_it_evicts_and_restores_it():
    klass = _class_body("TestSDKIntegration")
    setup = ast.unparse(_method(klass, "setUp"))
    teardown = ast.unparse(_method(klass, "tearDown"))

    # Taking modules out is the point of the class; taking them out with no
    # reference kept is what cannot be undone.
    assert "sys.modules.pop(" in setup, (
        "setUp deletes tooluniverse.tools modules without keeping them, so "
        "tearDown has nothing to restore"
    )
    assert "sys.modules.update(" in teardown, (
        "tearDown does not restore the modules setUp evicted"
    )
    assert "sys.path.remove" in teardown, (
        "tearDown leaves the temporary SDK directory on sys.path"
    )


def test_a_wrapper_import_and_a_fresh_import_are_the_same_object():
    """The property the restoration exists to preserve.

    If these two ever differ, patching the module by name cannot reach a
    function another module already imported -- which is the failure above,
    stated without reference to how it was caused.
    """
    from tooluniverse.tools.DailyMed_search_spls import DailyMed_search_spls

    module = sys.modules["tooluniverse.tools.DailyMed_search_spls"]
    assert module.DailyMed_search_spls is DailyMed_search_spls
