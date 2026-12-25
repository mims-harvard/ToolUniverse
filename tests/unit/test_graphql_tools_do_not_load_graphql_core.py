"""Sending a GraphQL query needs no GraphQL parser, so none is loaded for it.

graphql-core serves only ``validate_query``. Imported at the top of
``graphql_tool`` it was loaded by every tool built on that module, including
the OpenNeuro, Monarch and ClinicalTrials.gov ones that import from it.
"""

import json
import subprocess
import sys

import pytest

from tooluniverse.graphql_tool import validate_query

pytestmark = pytest.mark.unit

SCHEMA = "type Query { gene(id: String!): String }"

_CHILD = """
import importlib, json, sys
for name in ("graphql_tool", "openneuro_tool", "restful_tool", "ctg_tool"):
    importlib.import_module("tooluniverse." + name)
print("RESULT " + json.dumps(sorted(m for m in sys.modules if m.split(".")[0] == "graphql")))
"""


def test_importing_the_graphql_tools_leaves_graphql_core_unloaded():
    result = subprocess.run(
        [sys.executable, "-c", _CHILD], capture_output=True, text=True, timeout=180
    )
    lines = [ln for ln in result.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, result.stderr
    assert json.loads(lines[0][len("RESULT ") :]) == []


def test_validate_query_accepts_a_valid_query():
    assert validate_query('{ gene(id: "BRAF") }', SCHEMA) is True


def test_validate_query_reports_an_unknown_field():
    assert "Cannot query field 'protein'" in validate_query("{ protein }", SCHEMA)


def test_validate_query_reports_a_syntax_error():
    answer = validate_query("{ gene(", SCHEMA)
    assert answer.startswith("An error occurred during validation:")
