"""A skill's own test script must not pass when a tool returns an error.

A ToolUniverse tool reports an error as a value, so a script that judges an
answer with ``result is not None`` or ``result != {}`` prints PASS for a call
that failed. Eleven calls in these scripts were passing a renamed parameter a
value of the wrong kind -- HPA ensembl_id="BRCA1", PharmGKB
annotation_id="CYP2C19" -- and every one of them was reported as a pass.

A script satisfies this either by installing the ``fail_on_tool_error`` guard,
which turns an error answer into an exception, or by checking for an error
itself.
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / "skills"

CALLS_A_TOOL = re.compile(r"tu\.tools\.|tu\.run\(|run_one_function\(")
# The guard counts only where it is installed, not where it is defined: its own
# body reads result.get("error"), which would otherwise satisfy the check for
# every script that merely carries a copy of it.
GUARD_INSTALLED = re.compile(r"^\s*fail_on_tool_error\(", re.M)
CHECKS_AN_ERROR = re.compile(
    r"""status.{0,4}==.{0,4}["'](?:success|error)["']"""
    r"""|["']error["']\s+in\s"""
    r"""|\.get\(\s*["']error["']"""
)


def _apart_from_the_guard(text):
    """The script without the guard's own definition."""
    start = text.find("def fail_on_tool_error(")
    if start == -1:
        return text
    end = text.find("\n    return tu\n", start)
    return text[:start] + (text[end:] if end != -1 else "")


def _blind(path):
    text = path.read_text(encoding="utf-8")
    if GUARD_INSTALLED.search(text):
        return False
    return not CHECKS_AN_ERROR.search(_apart_from_the_guard(text))


def _scripts():
    return sorted(
        path
        for path in SKILLS.glob("*/test*.py")
        if CALLS_A_TOOL.search(path.read_text(encoding="utf-8"))
    )


def test_there_are_scripts_to_check():
    assert len(_scripts()) > 15


def test_every_tool_calling_script_treats_an_error_as_a_failure():
    blind = [str(path.relative_to(REPO_ROOT)) for path in _scripts() if _blind(path)]
    assert not blind, (
        "these skill test scripts judge a tool answer without ever looking for "
        "an error, so a failed call is reported as a pass. Install the "
        "fail_on_tool_error guard after tu.load_tools(), or check the answer's "
        "status: " + ", ".join(blind)
    )


def test_the_guard_turns_an_error_answer_into_a_failure():
    """The guard itself, run against a stand-in engine."""
    import importlib.util

    path = SKILLS / "tooluniverse-metabolomics" / "test_detailed.py"
    source = path.read_text(encoding="utf-8").split("tu = ToolUniverse()")[0]
    namespace = {}
    exec(compile(source, str(path), "exec"), namespace)  # noqa: S102
    guard = namespace["fail_on_tool_error"]

    class Engine:
        def run_one_function(self, call, *args, **kwargs):
            if call["name"] == "bad":
                return {"status": "error", "error": "'BRCA1' is not an Ensembl id"}
            return {"status": "success", "data": [1]}

    engine = guard(Engine())
    assert engine.run_one_function({"name": "good"})["data"] == [1]
    with pytest.raises(AssertionError) as raised:
        engine.run_one_function({"name": "bad"})
    assert "bad returned an error" in str(raised.value)
    assert "Ensembl" in str(raised.value)
