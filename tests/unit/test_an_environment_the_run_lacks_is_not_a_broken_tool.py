"""A tool the run was never able to call is not a tool that is broken.

The weekly tool health check (run 52238880971, 2026-12-28) counted two kinds
of missing environment among its 77 failing categories:

* ``python_executor`` -- both tools ship disabled and refuse every call until
  the operator sets TOOLUNIVERSE_ENABLE_CODE_EXECUTOR, which is the shipped
  default since #995. That refusal was reported as 7 test failures, every week.
* ``ebi_sequence`` / ``ebi_alignment`` / ``interproscan`` (10 tools) and
  ``euhealth`` (21 tools) -- the first three need the address of the person
  running the job, which EMBL-EBI requires and which must never be invented;
  the last needs the euhealth collection installed under the user cache.
  Those belong in the baseline the sweep already keeps for exactly this.
"""

import json
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parent.parent.parent
DATA = ROOT / "src" / "tooluniverse" / "data"


def _tools(filename):
    return json.loads((DATA / filename).read_text(encoding="utf-8"))


def test_the_sweep_skips_a_tool_the_operator_has_to_switch_on(monkeypatch):
    """A config carrying `opt_in_env` is not loaded unless that variable is
    set, so running its examples measures the opt-in and not the tool."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import test_new_tools

    monkeypatch.delenv("TOOLUNIVERSE_ENABLE_CODE_EXECUTOR", raising=False)
    configs = [
        (DATA / "python_executor_tools.json", _tools("python_executor_tools.json"))
    ]
    args = MagicMock()
    args.pattern = None
    args.verbose = False
    args.fail_fast = False
    args.timeout = 30
    stats = test_new_tools.run_tests(MagicMock(), configs, args)
    assert stats["skipped_opt_in"] == 2
    assert stats["failed"] == 0
    assert stats["tests"] == 0


def test_the_opt_in_bucket_is_reported_rather_than_called_a_credential():
    """Six reasons shared the skipped count and the sweep labelled every
    unnamed one "need a credential", which an opt-in is not."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import test_all_tools

    labels = dict((key, label) for label, key in test_all_tools._OUTPUT_LABELS)
    assert labels["skipped_opt_in"] == "Skipped opt in:"
    line = test_all_tools._format_result_status(
        {
            "state": "skipped",
            "skipped": 2,
            "skipped_opt_in": 2,
        }
    )
    assert "switches them on" in line
    assert "credential" not in line


@pytest.mark.parametrize(
    "category",
    ["ebi_sequence", "ebi_alignment", "interproscan", "euhealth"],
)
def test_the_environment_only_categories_are_in_the_baseline(category):
    baseline = (ROOT / ".github" / "known_failing_categories.txt").read_text(
        encoding="utf-8"
    )
    bare = [
        line.split("#")[0].strip()
        for line in baseline.splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    assert category in bare
