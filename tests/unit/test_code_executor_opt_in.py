"""The Python executors ship disabled by default (opt-in via an env var).

``python_code_executor`` and ``python_script_runner`` run caller-supplied code,
which is the whole sandbox-escape surface behind the repeated RCE reports (e.g.
the sympy string-eval escape in #992). They are marked ``load_by_default: false``
in their JSON config and load only when the operator sets
``TOOLUNIVERSE_ENABLE_CODE_EXECUTOR`` to a truthy value.

Crucially, ``include_tools`` must NOT override the gate: the on-demand
``tu.tools.NAME()`` accessor loads a tool by name via ``include_tools``
internally, so honoring it would let any call silently re-enable the tool.
"""

import pytest

from tooluniverse import ToolUniverse

pytestmark = pytest.mark.unit

EXECUTORS = ("python_code_executor", "python_script_runner")
ENABLE_ENV = "TOOLUNIVERSE_ENABLE_CODE_EXECUTOR"


def _engine():
    # load_workspace=False keeps construction cheap and independent of any
    # workspace profile.yaml that a shared checkout may have seeded.
    return ToolUniverse(load_workspace=False)


def test_executors_are_absent_by_default(monkeypatch):
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    tu = _engine()
    tu.load_tools(categories=["python_executor"])

    for name in EXECUTORS:
        assert name not in tu.all_tool_dict
        assert tu._excluded_opt_in_tools.get(name) == ENABLE_ENV


def test_executors_load_when_opted_in(monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "1")
    tu = _engine()
    tu.load_tools(categories=["python_executor"])

    for name in EXECUTORS:
        assert name in tu.all_tool_dict


def test_include_tools_does_not_bypass_the_gate(monkeypatch):
    """The on-demand tu.tools.NAME() path loads by name -- it must stay blocked."""
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    tu = _engine()
    tu.load_tools(categories=["python_executor"], include_tools=list(EXECUTORS))

    for name in EXECUTORS:
        assert name not in tu.all_tool_dict


def test_falsey_env_value_keeps_executors_disabled(monkeypatch):
    monkeypatch.setenv(ENABLE_ENV, "0")
    tu = _engine()
    tu.load_tools(categories=["python_executor"])

    for name in EXECUTORS:
        assert name not in tu.all_tool_dict


def test_not_found_message_points_at_the_env_var(monkeypatch):
    """A caller of a gated tool gets told how to enable it, not just 'not found'."""
    monkeypatch.delenv(ENABLE_ENV, raising=False)
    tu = _engine()
    tu.load_tools(categories=["python_executor"])

    message, _suggestions = tu._missing_tool_error("python_code_executor")
    assert ENABLE_ENV in message
    assert "disabled by default" in message
