"""A call whose value is right but written in another JSON type is carried out.

``gene_id: 7157`` for a text parameter and ``genes: "EGFR"`` for a list were
refused, with the tool's whole schema as the message.
"""

import pytest

from tooluniverse import ToolUniverse

pytestmark = pytest.mark.unit

TEXT = {"type": "string"}
OPTIONAL_TEXT = {"type": ["string", "null"]}
TEXTS = {"type": "array", "items": {"type": "string"}}
OPTIONAL_TEXTS = {"type": ["array", "null"], "items": {"type": "string"}}
NUMBERS = {"type": "array", "items": {"type": "number"}}


@pytest.mark.parametrize(
    "schema,given,expected",
    [
        (TEXT, 7157, "7157"),
        (OPTIONAL_TEXT, 7157, "7157"),
        ({"anyOf": [TEXT, TEXTS]}, 7157, "7157"),
        (TEXTS, [7157, "672"], ["7157", "672"]),
        (TEXTS, "EGFR", ["EGFR"]),
        (OPTIONAL_TEXTS, "EGFR", ["EGFR"]),
        (TEXTS, '["EGFR", "KRAS"]', ["EGFR", "KRAS"]),
        (NUMBERS, "[1, 2.5]", [1, 2.5]),
        # A number stays one wherever the tool takes numbers.
        ({"type": ["string", "integer"]}, 7157, 7157),
        ({"oneOf": [TEXT, {"type": "integer"}]}, 7157, 7157),
        ({"type": "integer"}, 5, 5),
        (TEXT, True, True),
        # Text stays text where the tool takes both.
        ({"type": ["string", "array"], "items": TEXT}, "EGFR", "EGFR"),
        ({"anyOf": [TEXT, TEXTS]}, "EGFR", "EGFR"),
        ({"oneOf": [TEXTS, TEXT]}, "EGFR", "EGFR"),
        ({"oneOf": [TEXT, TEXTS]}, '["EGFR"]', '["EGFR"]'),
        # Several entries in one text: for the caller to separate.
        (TEXTS, "EGFR, KRAS", "EGFR, KRAS"),
        (TEXTS, "EGFR KRAS", "EGFR KRAS"),
        (TEXTS, "rs7412 rs429358", "rs7412 rs429358"),
        (TEXTS, "EGFR\tKRAS", "EGFR\tKRAS"),
        (TEXTS, "EGFR/KRAS", "EGFR/KRAS"),
        (TEXTS, '"EGFR, KRAS"', '"EGFR, KRAS"'),
        (NUMBERS, "EGFR", "EGFR"),
        # One entry, though it has a space, a slash or quotes.
        (TEXTS, "breast cancer", ["breast cancer"]),
        (TEXTS, "10.1038/nature12373", ["10.1038/nature12373"]),
        (TEXTS, '"EGFR"', ["EGFR"]),
        # Nothing was given.
        (OPTIONAL_TEXTS, "null", "null"),
        (OPTIONAL_TEXTS, "None", "None"),
        # JSON writers turn 7157 into 7157.0; no id is written that way.
        (TEXT, 7157.0, "7157"),
        (TEXT, 0.05, "0.05"),
    ],
)
def test_value_forms(schema, given, expected):
    coerced = ToolUniverse()._coerce_value_to_type(given, schema)
    assert coerced == expected
    assert type(coerced) is type(expected)
