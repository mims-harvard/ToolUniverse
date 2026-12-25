"""Two defects that kept coming back in new tools, each visible in the source.

1. A request without a timeout: one server that stops answering hangs the call,
   and the agent behind it, for ever.
2. A p-value rounded to decimals: ``round(1.2e-45, 6)`` is ``0.0``, so the
   strongest results lose their value. Keep the float, or round to significant
   digits (``float(f"{p:.6g}")``).

The exceptions are the places that still did this when the check was written.
Remove an entry when its place is fixed; do not add one.
"""

import ast
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

SOURCE = Path(__file__).resolve().parents[2] / "src" / "tooluniverse"

# file -> number of requests without a timeout
WITHOUT_TIMEOUT = {
    "openalex_tool.py": 3,
    "openfda_adv_tool.py": 1,
    "restful_tool.py": 1,
}

# (file, name the rounded p-value is stored under)
ROUNDED_P_VALUES = {
    ("epidemiology_tool.py", "breslow_day_p_value"),
    ("epidemiology_tool.py", "mh_p_value"),
    ("epidemiology_tool.py", "p_value"),
    ("meta_analysis_tool.py", "Q_p_value"),
    ("meta_analysis_tool.py", "pooled_p_value"),
    # A permutation p-value is never below 1 / (permutations + 1).
    ("network_proximity_tool.py", "p_value"),
    ("popgen_tool.py", "p_value"),
    ("scientific_calculator_tools.py", "p_slope"),
    ("scientific_calculator_tools.py", "p_value"),
    ("survival_tool.py", "p_value"),
    ("timer_tool.py", "logrank_pval"),
}

VERBS = {"get", "post", "put", "patch", "delete", "head", "request"}
P_VALUE = re.compile(
    r"(^|_)(p_?val(ue)?s?|p_?adj\w*|p_slope|q_?val(ue)?s?|e_?val(ue)?s?|fdr)($|_)",
    re.I,
)


def _modules_containing(text):
    """(file name, syntax tree) of the modules that mention ``text``."""
    for path in sorted(SOURCE.glob("*.py")):
        source = path.read_text(encoding="utf-8")
        if text in source:
            yield path.name, ast.parse(source)


def _requests_without_timeout(tree):
    lines = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
            continue
        owner = node.func.value
        if (
            node.func.attr in VERBS
            and isinstance(owner, ast.Name)
            and owner.id == "requests"
            # ``**kwargs`` may carry the timeout; the caller decides.
            and not any(k.arg in ("timeout", None) for k in node.keywords)
        ):
            lines.append(node.lineno)
    return lines


def _rounded_p_values(tree):
    """(name, line) of every ``name: round(x, <decimals>)`` for a p-value name."""
    found = []

    def rounds(value):
        while isinstance(value, ast.IfExp):
            value = value.body
        return (
            isinstance(value, ast.Call)
            and isinstance(value.func, ast.Name)
            and value.func.id == "round"
            and len(value.args) == 2
        )

    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values):
                if (
                    isinstance(key, ast.Constant)
                    and isinstance(key.value, str)
                    and P_VALUE.search(key.value)
                    and rounds(value)
                ):
                    found.append((key.value, value.lineno))
        elif isinstance(node, ast.Assign) and rounds(node.value):
            for target in node.targets:
                if isinstance(target, ast.Subscript) and isinstance(
                    target.slice, ast.Constant
                ):
                    name = str(target.slice.value)
                elif isinstance(target, ast.Name):
                    name = target.id
                else:
                    continue
                if P_VALUE.search(name):
                    found.append((name, node.lineno))
    return found


def test_every_request_has_a_timeout():
    new = []
    for name, tree in _modules_containing("requests."):
        lines = _requests_without_timeout(tree)
        if len(lines) > WITHOUT_TIMEOUT.get(name, 0):
            new += [f"{name}:{line}" for line in lines]
    assert not new, f"pass timeout= to these requests: {new}"


def test_no_p_value_is_rounded_to_decimals():
    new = [
        f"{module}:{line} {name}"
        for module, tree in _modules_containing("round(")
        for name, line in _rounded_p_values(tree)
        if (module, name) not in ROUNDED_P_VALUES
    ]
    assert not new, f"a small p-value becomes 0.0 here: {new}"


@pytest.mark.parametrize(
    "code, expected",
    [
        ("requests.get(url)", 1),
        ("requests.post(url, json=body)", 1),
        ("requests.get(url, timeout=30)", 0),
        ("requests.get(url, **options)", 0),
        ("headers.get(url)", 0),
    ],
)
def test_the_timeout_check_sees_what_it_should(code, expected):
    assert len(_requests_without_timeout(ast.parse(code))) == expected


@pytest.mark.parametrize(
    "code, expected",
    [
        ("{'p_value': round(p, 6)}", 1),
        ("{'p_value': round(p, 6) if p else None}", 1),
        ("logrank_pval = round(float(r.pvalue), 6)", 1),
        ("row['p_adj'] = round(q, 4)", 1),
        ("{'p_value': float(f'{p:.6g}')}", 0),
        ("{'pooled_effect': round(p, 6)}", 0),
        ("{'stop_value': round(p, 6)}", 0),
    ],
)
def test_the_p_value_check_sees_what_it_should(code, expected):
    assert len(_rounded_p_values(ast.parse(code))) == expected
