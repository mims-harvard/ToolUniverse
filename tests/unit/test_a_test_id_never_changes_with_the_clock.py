"""A value built from the clock must not reach a test id.

``gzip.compress`` writes the current time into the gzip header, so the bytes it
returns differ from one second to the next. When such bytes are a
``parametrize`` argument, they land in the test's id: two processes that import
the module a second apart then disagree about which tests exist, and
pytest-xdist refuses to run the job at all --

    Different tests were collected between gw1 and gw2

with one error, no failing test, and nothing in the output naming the cause.
That happened on main (``test_mgnify_reads_v2.py``), and it turned other
people's pull requests red.

Measured there: two processes 1.2 s apart produced different bytes for the same
table, and ``gzip.compress(..., mtime=0)`` produced identical bytes twice.

So this file refuses a module-level constant, or a value inside a
``parametrize`` decorator, built from the clock or from randomness. Inside a
function body these calls are fine -- a fixture or a helper runs after
collection, and what it returns never reaches an id.
"""

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parents[1]

# (module, attribute) pairs whose answer is different on every call.
_FROM_THE_CLOCK = {
    ("gzip", "compress"),  # unless mtime is pinned, see below
    ("time", "time"),
    ("time", "time_ns"),
    ("time", "monotonic"),
    ("uuid", "uuid1"),
    ("uuid", "uuid4"),
    ("random", "random"),
    ("random", "randint"),
    ("random", "choice"),
    ("random", "sample"),
    ("datetime", "now"),
    ("datetime", "today"),
    ("datetime", "utcnow"),
}


def _unstable_calls(node):
    """Every call in ``node`` whose value changes between two processes."""
    for inner in ast.walk(node):
        if not isinstance(inner, ast.Call):
            continue
        func = inner.func
        if not isinstance(func, ast.Attribute):
            continue
        base = func.value
        if isinstance(base, ast.Name):
            module = base.id
        elif isinstance(base, ast.Attribute):
            module = base.attr
        else:
            continue
        if (module, func.attr) not in _FROM_THE_CLOCK:
            continue
        # gzip.compress with mtime pinned is a function of the data alone.
        if func.attr == "compress" and any(
            keyword.arg == "mtime" for keyword in inner.keywords
        ):
            continue
        yield inner, f"{module}.{func.attr}"


def _is_parametrize(decorator):
    for inner in ast.walk(decorator):
        if isinstance(inner, ast.Attribute) and inner.attr == "parametrize":
            return True
    return False


def test_no_module_level_constant_or_parametrize_value_is_built_from_the_clock():
    offenders = []
    for path in sorted(TESTS.rglob("test_*.py")):
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))
        except SyntaxError:
            continue
        for statement in tree.body:
            if isinstance(statement, (ast.Assign, ast.AnnAssign)):
                for _, name in _unstable_calls(statement):
                    offenders.append(
                        f"{path.relative_to(TESTS.parent)}:{statement.lineno} "
                        f"a module-level constant is built with {name}"
                    )
            if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for decorator in statement.decorator_list:
                    if not _is_parametrize(decorator):
                        continue
                    for _, name in _unstable_calls(decorator):
                        offenders.append(
                            f"{path.relative_to(TESTS.parent)}:{decorator.lineno} "
                            f"a parametrize value is built with {name}"
                        )

    assert not offenders, (
        "These values change between two processes, so the test ids built from "
        "them do too, and pytest-xdist refuses the whole job with 'Different "
        "tests were collected between gw1 and gw2' -- no failing test, no "
        "cause in the output. Build the value inside a fixture or a helper "
        "instead, or pin it (gzip.compress(..., mtime=0)):\n  " + "\n  ".join(offenders)
    )
