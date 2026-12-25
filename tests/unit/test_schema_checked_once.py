"""A tool's parameter schema is checked against its metaschema once, not per call."""

import jsonschema
import pytest
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from tooluniverse import base_tool
from tooluniverse.base_tool import BaseTool

pytestmark = pytest.mark.unit


def make(schema):
    tool = BaseTool.__new__(BaseTool)
    tool.tool_config = {"name": "T", "parameter": schema}
    return tool


def schema(kind="integer"):
    return {
        "type": "object",
        "properties": {"count": {"type": kind}},
        "required": ["count"],
    }


@pytest.fixture
def checks(monkeypatch):
    monkeypatch.setattr(base_tool, "_CHECKED_SCHEMAS", set())
    seen = []
    real = Draft202012Validator.check_schema

    def counted(cls, value, *args, **kwargs):
        seen.append(value)
        return real(value, *args, **kwargs)

    monkeypatch.setattr(Draft202012Validator, "check_schema", classmethod(counted))
    return seen


def test_repeated_calls_check_the_schema_once_and_the_arguments_every_time(checks):
    tool = make(schema())
    for _ in range(3):
        assert tool.validate_parameters({"count": 1}) is None
        assert "Expected integer, got str" in str(
            tool.validate_parameters({"count": "x"})
        )
    assert len(checks) == 1


def test_a_schema_edited_in_place_is_checked_again_and_takes_effect(checks):
    tool = make(schema())
    assert tool.validate_parameters({"count": 1}) is None
    tool.tool_config["parameter"]["properties"]["count"]["type"] = "string"
    assert tool.validate_parameters({"count": 1}) is not None
    assert len(checks) == 2


def test_an_invalid_schema_is_reported_on_every_call(checks):
    tool = make(schema(kind="no-such-type"))
    for _ in range(2):
        with pytest.raises(SchemaError):
            base_tool._validate_arguments({"count": 1}, tool.tool_config["parameter"])
    assert len(checks) == 2


def test_a_schema_with_values_that_are_not_json_still_validates(checks):
    odd = {**schema(), "x-note": object()}
    for _ in range(2):
        assert make(odd).validate_parameters({"count": 1}) is None
    assert len(checks) == 2


def test_the_memory_of_checked_schemas_is_bounded(checks, monkeypatch):
    monkeypatch.setattr(base_tool, "_CHECKED_SCHEMAS_LIMIT", 5)
    for n in range(20):
        base_tool._validate_arguments({"count": 1}, {**schema(), "title": str(n)})
        assert len(base_tool._CHECKED_SCHEMAS) <= 5


def test_a_replaced_jsonschema_validate_still_gets_every_call(checks, monkeypatch):
    # The hosted service bounds the work on a hostile argument this way.
    calls = []

    def bounded(arguments, wanted):
        calls.append(arguments)
        raise jsonschema.ValidationError("refused by the host")

    monkeypatch.setattr(jsonschema, "validate", bounded)
    tool = make(schema())
    for _ in range(2):
        assert "refused by the host" in str(tool.validate_parameters({"count": 1}))
    assert calls == [{"count": 1}, {"count": 1}]
    assert checks == []
