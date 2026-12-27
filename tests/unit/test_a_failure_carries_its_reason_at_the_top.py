"""`result["error"]` is the documented place to read a failure, and 140 sites
put the reason somewhere else.

`docs/guide/coding_api.rst` opens with "A tool call returns a **value**, never
an exception, and that value is where you find out whether it worked. A failure
carries ``status`` and ``error``", and its worked example reads
``result["error"]`` directly.

Measured on 2026-11-28 across `src/tooluniverse/*.py`: 114 returns in 9 modules
built the failure as ``{"status": "error", "data": {"error": ...}}``, 25 more in
9 modules wrapped an already-built error object as ``{"status": "error",
"data": <that>}``, and one returned ``{"status": "error"}`` with no reason at
all. For every one of them the documented read raised ``KeyError`` and
``result.get("error")`` returned ``None`` -- a failure that, to anything
following the documentation, had no reason.

BiGG was the whole family at once: `bigg.ucsd.edu`'s TLS certificate has
expired, so all 29 of its tools fail, and the explanation sat under ``data``.

The nested copy is kept deliberately -- some thirty tests pin
``result["data"]["error"]`` and `cli.py` learned to read it as a workaround, so
removing it would be a second break made to fix the first.

Negative controls (2026-11-28): reverting any one module to the nested-only
shape fails `test_no_module_reports_a_failure_without_a_top_level_reason`;
removing the reason hoist in `hoist_error` fails the three payload tests;
restoring `{"status": "error"}` in compound_disease_tool fails
`test_a_section_that_raised_says_which_source_and_why`.
"""

import ast
import pathlib

import pytest

from tooluniverse.utils import error_payload, hoist_error

pytestmark = pytest.mark.unit

SRC = pathlib.Path(__file__).resolve().parents[2] / "src" / "tooluniverse"


def _failures_without_a_reason(path):
    """Every ``{"status": "error", ...}`` literal with no top-level ``error``."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError):
        return []
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Dict):
            continue
        keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
        if None in keys or "status" not in keys or "error" in keys:
            continue
        status = node.values[keys.index("status")]
        if isinstance(status, ast.Constant) and status.value == "error":
            found.append(node.lineno)
    return found


def test_no_module_reports_a_failure_without_a_top_level_reason():
    """The gate. A new one has to put the reason where the docs say it is."""
    offenders = {}
    for path in sorted(SRC.glob("*.py")):
        lines = _failures_without_a_reason(path)
        if lines:
            offenders[path.name] = lines
    assert not offenders, (
        "these return {'status': 'error'} with no top-level 'error', so "
        "result['error'] raises KeyError for the caller the documentation "
        f"addresses: {offenders}. Use tooluniverse.utils.error_payload (build "
        "the failure) or hoist_error (a payload you already built)."
    )


def test_error_payload_puts_the_reason_where_the_docs_say():
    """A built failure names its reason at the top, and keeps the old copy."""
    payload = error_payload("BiGG is unreachable", operation="list_models")
    assert payload["status"] == "error"
    assert payload["error"] == "BiGG is unreachable"
    # The legacy location is kept on purpose: tests and cli.py read it.
    assert payload["data"] == {
        "error": "BiGG is unreachable",
        "operation": "list_models",
    }


def test_hoist_error_copies_the_reason_up_without_rebuilding_the_payload():
    built = {"success": False, "error": "RDKit is not installed", "error_type": "x"}
    payload = hoist_error(built, url="https://example.org/q")
    assert payload["error"] == "RDKit is not installed"
    assert payload["data"] is built, "the payload must reach the caller unchanged"
    assert payload["url"] == "https://example.org/q"


def test_hoist_error_reads_a_message_string_and_the_other_spellings():
    """dbfetch hands it a string; other payloads spell the key differently."""
    assert hoist_error("Dbfetch API error: ERROR 11")["error"] == (
        "Dbfetch API error: ERROR 11"
    )
    assert hoist_error({"message": "no such entry"})["error"] == "no such entry"
    assert hoist_error({"detail": "bad request"})["error"] == "bad request"


def test_a_payload_with_no_reason_says_so_rather_than_nothing():
    """An empty `error` would report a failure as having no cause."""
    for empty in ({}, {"error": ""}, {"error": None}, None, 7, []):
        payload = hoist_error(empty)
        assert payload["status"] == "error"
        assert payload["error"] == "the tool reported a failure with no message"


def test_a_section_that_raised_says_which_source_and_why():
    """compound_disease returned a bare {'status': 'error'} for a raising source."""
    from tooluniverse import compound_disease_tool as mod

    source = pathlib.Path(mod.__file__).read_text(encoding="utf-8")
    assert '"error": f"{source_name}: {reason}"' in source
    assert 'return {"status": "error"}' not in source


@pytest.mark.parametrize(
    "module",
    [
        "bigg_models_tool",
        "chipatlas_tool",
        "simbad_tool",
        "rfam_tool",
        "hpa_tool",
        "fourdn_tool",
        "uniprot_tool",
        "pypi_package_inspector_tool",
        "uspto_tool",
        "dbfetch_tool",
        "molecule_2d_tool",
        "molecule_3d_tool",
        "package_discovery_tool",
        "protein_structure_3d_tool",
        "pubmed_tool",
        "python_executor_tool",
        "compound_disease_tool",
    ],
)
def test_each_measured_module_is_clean(module):
    """Named one by one, so a regression says which module brought it back."""
    assert _failures_without_a_reason(SRC / f"{module}.py") == []
