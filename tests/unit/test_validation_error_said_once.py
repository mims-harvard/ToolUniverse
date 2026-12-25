"""A refused call prints the parameter schema once.

`details["validation_error"]` was `str()` of the jsonschema error, which prints
the failing schema and the whole rejected value again, next to
`details["schema"]`. An agent paid for the same text twice on every wrong call.
"""

import json

import pytest

from tooluniverse.base_tool import BaseTool

pytestmark = pytest.mark.unit

MODE_HELP = "Whether to approximate the answer or to compute all of it."
CHOICES = [f"choice_{i}" for i in range(60)]
SCHEMA = {
    "type": "object",
    "properties": {
        "organism": {"type": "string"},
        "mode": {"enum": ["fast", "exact"], "description": MODE_HELP},
        "dataset": {"type": "string", "enum": CHOICES},
        "values": {"type": "array", "items": {"type": "number"}, "maxItems": 3},
        "target": {
            "oneOf": [
                {"type": "string", "description": "A gene symbol. " * 20},
                {"type": "integer", "description": "An NCBI Gene ID. " * 20},
            ]
        },
        "options": {"type": "object", "properties": {"limit": {"maximum": 10}}},
    },
    "required": ["organism"],
}
TOOL = BaseTool({"name": "t", "type": "T", "description": "d", "parameter": SCHEMA})


def refuse(**arguments):
    error = TOOL.validate_parameters(arguments)
    assert error is not None
    return error


@pytest.mark.parametrize(
    "arguments",
    [{}, {"organism": "x", "mode": 5}, {"organism": "x", "target": [1]}],
    ids=["missing", "wrong choice", "no alternative"],
)
def test_the_schema_is_printed_once(arguments):
    error = refuse(**arguments)

    assert error.details["schema"] == SCHEMA
    reply = json.dumps(error.to_dict())
    # Single words: the printed schema broke long descriptions over lines.
    assert reply.count("approximate") == MODE_HELP.count("approximate") == 1
    assert reply.count("symbol") == 20


def test_the_text_names_message_rule_place_and_value():
    missing = refuse(mode="fast").details["validation_error"]
    assert missing == (
        "'organism' is a required property\n\n"
        "Failed validating 'required' in schema\n"
        "On instance: {'mode': 'fast'}"
    )

    nested = refuse(organism="x", options={"limit": 11}).details["validation_error"]
    assert nested == (
        "11 is greater than the maximum of 10\n\n"
        "Failed validating 'maximum' in schema['properties']['options']"
        "['properties']['limit']\n"
        "On instance['options']['limit']"
    )


def test_a_long_rejected_value_is_cut():
    error = refuse(organism="x", values=list(range(20_000)))

    assert len(json.dumps(error.to_dict())) < 4_000
    assert "[0, 1, 2, " in str(error)
    assert "characters) is too long" in str(error)
    assert error.details["path"] == ["values"]

    # A missing argument beside a long one: the message does not quote the value.
    error = refuse(values=list(range(20_000)))
    assert len(json.dumps(error.to_dict())) < 4_000
    assert "{'values': [0, 1, 2, " in error.details["validation_error"]


def test_allowed_values_are_listed_once_in_the_message():
    error = refuse(organism="x", mode="slow")
    assert str(error) == (
        "Parameter validation failed for 'mode': 'slow' is not one of ['fast', 'exact']"
    )
    assert error.details["expected"] == "['fast', 'exact']"

    # Every choice of a long list is still in the message and in the schema.
    error = refuse(organism="x", dataset="slow")
    assert all(repr(choice) in str(error) for choice in CHOICES)
    assert error.details["expected"] == ("see schema['properties']['dataset']['enum']")


def test_the_schema_path_leads_to_the_failed_rule():
    error = refuse(organism="x", target=[1])
    expected = error.details["expected"]
    assert expected == "see schema['properties']['target']['oneOf']"
    rule = eval(expected.removeprefix("see "), {"schema": error.details["schema"]})
    assert len(rule) == 2
