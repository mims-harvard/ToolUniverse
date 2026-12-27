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

Not covered: scripts that only run a skill's own python_implementation.py and
read the report it writes.
"""

import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILLS = REPO_ROOT / "skills"

CALLS_A_TOOL = re.compile(r"\btu\.tools\.|\btu\.run\(|run_one_function\(\s*\{")
IMPORTS_WRAPPERS = re.compile(
    r"^from tooluniverse\.tools(?:\.\w+)? import (\([^)]*\)|.*)", re.M
)
GUARD_INSTALLED = re.compile(r"^\s*fail_on_tool_error\(", re.M)
A_CLIENT = re.compile(r"^\s*(?:\w+\.)?\w+\.load_tools\(", re.M)
SHARED_CLIENT_GUARDED = "fail_on_tool_error(get_shared_client())"
FAILING_EXIT = re.compile(r"\b(?:sys\.)?exit\(|raise SystemExit")
# These run at module level without catching anything: the exception ends them.
ENDS_ON_THE_EXCEPTION = {
    "tooluniverse-gwas-snp-interpretation/test_gwas_snp_tools_simple.py",
    "tooluniverse-metabolomics/test_detailed.py",
}


def _calls_a_wrapper(text):
    names = {
        name
        for imported in IMPORTS_WRAPPERS.findall(text)
        for name in re.findall(r"\w+", imported)
    } - {"get_shared_client"}
    return any(re.search(rf"\b{name}\(", text) for name in names)


def _problem(path):
    """What is missing in the script, or None."""
    text = path.read_text(encoding="utf-8")
    if _calls_a_wrapper(text) and SHARED_CLIENT_GUARDED not in text:
        return "guard not installed on get_shared_client()"
    if CALLS_A_TOOL.search(text):
        guarded = len(GUARD_INSTALLED.findall(text))
        clients = len(A_CLIENT.findall(text))
        if guarded == 0 or guarded < clients:
            return f"guard installed {guarded} times for {clients} clients"
    name = path.relative_to(SKILLS).as_posix()
    if name in ENDS_ON_THE_EXCEPTION:
        if re.search(r"^\s*except\b", text, re.M):
            return "catches exceptions and has no failing exit"
    elif not FAILING_EXIT.search(text):
        return "no failing exit"
    return None


def _scripts():
    return sorted(
        path
        for path in SKILLS.glob("*/test*.py")
        if CALLS_A_TOOL.search(text := path.read_text(encoding="utf-8"))
        or _calls_a_wrapper(text)
    )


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


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("tu.load_tools()\nr = tu.tools.X()\nsys.exit(1)", "installed 0 times"),
        (
            "tu.load_tools()\nfail_on_tool_error(tu)\n"
            "tu.load_tools()\nr = tu.tools.X()\nsys.exit(1)",
            "installed 1 times for 2",
        ),
        # looking for an error itself is not enough
        (
            "tu.load_tools()\nr = tu.tools.X()\nif r.get('error'): sys.exit(1)",
            "installed 0 times",
        ),
        ("tu.load_tools()\nfail_on_tool_error(tu)\ntu.tools.X()", "no failing exit"),
        (
            "from tooluniverse.tools import (\n    X,\n)\nX(a=1)\nsys.exit(1)",
            "get_shared_client",
        ),
        (
            "tu.load_tools()\nfail_on_tool_error(tu)\ntu.tools.X()\nsys.exit(1)",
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
