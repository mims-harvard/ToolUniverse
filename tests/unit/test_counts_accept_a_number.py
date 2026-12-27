"""Parameters that are counts refused the number the caller naturally sends.

``HypothesisGenerator`` declared ``number_of_hypotheses`` as a string, so
``{"number_of_hypotheses": 5}`` was rejected by schema validation before the
tool ran -- "5 is not of type 'string'" -- while ``"5"`` worked. The same
declaration sat on two siblings: ``ScientificTextSummarizer.summary_length``
and ``ResultSummarizerAgent.paper_count``.

Both forms are accepted now. The string stays allowed because summary_length
takes phrases such as "200 words" and because existing callers send "3".
"""

import json
from pathlib import Path

import jsonschema
import pytest

import tooluniverse

pytestmark = pytest.mark.unit

DATA = Path(tooluniverse.__file__).parent / "data"
CASES = [
    ("agentic_tools.json", "HypothesisGenerator", "number_of_hypotheses", 5),
    ("agentic_tools.json", "ScientificTextSummarizer", "summary_length", 100),
    ("literature_search_tools.json", "ResultSummarizerAgent", "paper_count", 12),
]


def _parameter(file_name, tool_name):
    tools = json.loads((DATA / file_name).read_text("utf-8"))
    return next(t for t in tools if t["name"] == tool_name)["parameter"]


@pytest.mark.parametrize("file_name, tool_name, param, number", CASES)
def test_a_count_takes_a_number_and_a_string(file_name, tool_name, param, number):
    schema = {
        "type": "object",
        "properties": _parameter(file_name, tool_name)["properties"],
    }

    for value in (number, str(number)):
        jsonschema.validate({param: value}, schema)


@pytest.mark.parametrize("file_name, tool_name, param, number", CASES)
def test_it_is_still_not_a_free_for_all(file_name, tool_name, param, number):
    schema = {
        "type": "object",
        "properties": _parameter(file_name, tool_name)["properties"],
    }

    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate({param: [number]}, schema)
