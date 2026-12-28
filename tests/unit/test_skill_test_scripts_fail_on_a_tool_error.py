"""A skill's own test script must not pass when a tool returns an error.

A ToolUniverse tool reports an error as a value, so a script that judges an
answer with ``result is not None`` or ``result != {}`` prints PASS for a call
that failed. Eleven calls in these scripts were passing a renamed parameter a
value of the wrong kind -- HPA ensembl_id="BRCA1", PharmGKB
annotation_id="CYP2C19" -- and every one of them was reported as a pass.

Every script that calls a tool therefore installs ``fail_on_tool_error``, which
turns an error answer into an exception, on every client it uses, and ends with
a failing exit code when something failed. Looking for an error in one place and
not in another is what let the calls above through, so that is not enough.

What is checked, on the syntax tree, so that a comment does not count:

* the guard is called on the client after each ``load_tools()``;
* the guard works: each script's own copy is run against a stand-in engine;
* a failing exit is there.

What is not checked: whether an ``except`` between the call and the exit loses
the exception, whether the exit is reached, and whether a script asserts the
right values. A script that only runs the skill's python_implementation.py and
reads the report calls no tool itself and is not covered: the pipeline has to
put what it was told in the report, and the script has to look at the values.
"""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / "skills"

GUARD = "fail_on_tool_error"
# These run at module level without catching anything: the exception ends them.
ENDS_ON_THE_EXCEPTION = {
    "tooluniverse-gwas-snp-interpretation/test_gwas_snp_tools_simple.py",
    "tooluniverse-metabolomics/test_detailed.py",
}


def _calls(tree):
    """(name written before the brackets, call) for every call, in file order."""
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    calls.sort(key=lambda call: (call.lineno, call.col_offset))
    return [(ast.unparse(call.func), call) for call in calls]


def _wrappers(tree):
    """Tools imported from tooluniverse.tools, by the name they have here."""
    return {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (node.module or "").startswith("tooluniverse.tools")
        for alias in node.names
    } - {"get_shared_client"}


def _calls_a_client(tree):
    return any(
        ".tools." in f".{name}"
        or name.endswith(("tu.run", ".run_one_function"))
        and call.args
        and isinstance(call.args[0], ast.Dict)
        for name, call in _calls(tree)
    )


def _calls_a_wrapper(tree):
    wrappers = _wrappers(tree)
    return any(name in wrappers for name, _ in _calls(tree))


class _Engine:
    """Stands in for ToolUniverse; the tool "bad" fails the way tools do."""

    def run_one_function(self, call, *args, **kwargs):
        if call["name"] == "bad":
            return {"status": "error", "error": "'BRCA1' is not an Ensembl id"}
        return {"status": "success", "data": [1]}


def _guard_problem(tree):
    """Run the script's own guard. None if it lets answers pass, not errors."""
    copies = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == GUARD
    ]
    if len(copies) != 1:
        return f"{len(copies)} definitions of {GUARD}"
    namespace = {}
    exec(  # noqa: S102
        compile(ast.Module(body=copies, type_ignores=[]), GUARD, "exec"), namespace
    )
    engine = _Engine()
    if namespace[GUARD](engine) is not engine:
        return "the guard does not return the client"
    if engine.run_one_function({"name": "good"}) != {"status": "success", "data": [1]}:
        return "the guard changes a good answer"
    try:
        engine.run_one_function({"name": "bad"})
    except AssertionError as raised:
        if "bad" in str(raised) and "Ensembl" in str(raised):
            return None
        return "the guard hides which tool failed, or why"
    return "the guard lets an error answer pass"


def _problem(path):
    """What is missing in the script, or None."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    guarded = [
        ast.unparse(call.args[0])
        for name, call in _calls(tree)
        if name == GUARD and call.args
    ]
    if _calls_a_wrapper(tree) and "get_shared_client()" not in guarded:
        return "guard not installed on get_shared_client()"
    if _calls_a_client(tree):
        waiting = None
        for name, call in _calls(tree):
            if name.endswith(".load_tools"):
                if waiting:
                    break
                waiting = name.removesuffix(".load_tools")
            elif name == GUARD and call.args:
                if ast.unparse(call.args[0]) == waiting:
                    waiting = None
        if waiting:
            return f"guard not installed after {waiting}.load_tools()"
        if not guarded:
            return "guard not installed"
    if problem := _guard_problem(tree):
        return problem
    name = path.relative_to(SKILLS).as_posix()
    if name in ENDS_ON_THE_EXCEPTION:
        if any(isinstance(node, ast.ExceptHandler) for node in ast.walk(tree)):
            return "catches exceptions and has no failing exit"
    elif not any(
        name in ("sys.exit", "exit", "SystemExit") for name, _ in _calls(tree)
    ):
        return "no failing exit"
    return None


def _scripts():
    found = []
    for path in sorted(SKILLS.glob("*/test*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        if _calls_a_client(tree) or _calls_a_wrapper(tree):
            found.append(path)
    return found


def test_there_are_scripts_to_check():
    assert len(_scripts()) > 20


def test_every_tool_calling_script_treats_an_error_as_a_failure():
    problems = {
        path.relative_to(SKILLS).as_posix(): problem
        for path in _scripts()
        if (problem := _problem(path))
    }
    assert not problems, (
        "a failed tool call can pass in these skill test scripts. Call "
        "fail_on_tool_error(tu) after every load_tools(), and exit non-zero "
        f"when a check failed: {problems}"
    )


WORKING_GUARD = """
def fail_on_tool_error(tu):
    inner = tu.run_one_function

    def checked(call, *args, **kwargs):
        result = inner(call, *args, **kwargs)
        if result.get("status") == "error":
            raise AssertionError(f"{call['name']}: {result['error']}")
        return result

    tu.run_one_function = checked
    return tu

"""
GOOD = "tu.load_tools()\nfail_on_tool_error(tu)\ntu.tools.X()\nsys.exit(1)"


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        (WORKING_GUARD + GOOD, None),
        (
            WORKING_GUARD + GOOD.replace("fail_on", "# fail_on"),
            "guard not installed after tu.load_tools()",
        ),
        (
            WORKING_GUARD + "tu.load_tools()\n" + GOOD,
            "guard not installed after tu.load_tools()",
        ),
        # the guard on one client says nothing about the other
        (
            WORKING_GUARD + GOOD.replace("error(tu)", "error(other)"),
            "guard not installed after tu.load_tools()",
        ),
        # looking for an error itself is not enough
        (
            "tu.load_tools()\nr = tu.tools.X()\nif r.get('error'): sys.exit(1)",
            "guard not installed after tu.load_tools()",
        ),
        ("def fail_on_tool_error(tu):\n    return tu\n" + GOOD, "lets an error"),
        (
            WORKING_GUARD.replace("raise AssertionError", "print") + GOOD,
            "lets an error",
        ),
        (
            WORKING_GUARD.replace("tu.run_one_function = checked", "pass") + GOOD,
            "lets an error",
        ),
        (GOOD, "0 definitions"),
        (WORKING_GUARD + GOOD.replace("sys.exit(1)", "# sys.exit(1)"), "no failing"),
        (
            "from tooluniverse.tools import (\n    X,\n)\nX(a=1)\nsys.exit(1)",
            "get_shared_client",
        ),
        (
            WORKING_GUARD + "from tooluniverse.tools import X, get_shared_client\n"
            "# fail_on_tool_error(get_shared_client())\nX(a=1)\nsys.exit(1)",
            "get_shared_client",
        ),
        (
            WORKING_GUARD + "from tooluniverse.tools import X, get_shared_client\n"
            "fail_on_tool_error(get_shared_client())\nX(a=1)\nsys.exit(1)",
            None,
        ),
    ],
)
def test_the_check_sees_what_is_missing(tmp_path, monkeypatch, text, problem):
    monkeypatch.setitem(globals(), "SKILLS", tmp_path)
    path = tmp_path / "test_skill.py"
    path.write_text(text, encoding="utf-8")
    found = _problem(path)
    assert found is None if problem is None else problem in found
