"""A call that is no call gets an error value, on every way to run or check it."""

import asyncio
import json

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.base_tool import BaseTool
from tooluniverse.utils import (
    evaluate_function_call,
    evaluate_function_call_from_toolbox,
    extract_function_call_json,
)

pytestmark = pytest.mark.unit

CONFIG = {
    "name": "Echo_word",
    "type": "EchoWord",
    "description": "Give the word back.",
    "parameter": {
        "type": "object",
        "properties": {"word": {"type": "string"}},
        "required": ["word"],
    },
}
GOOD = {"name": "Echo_word", "arguments": {"word": "yes"}}
BAD = {
    "name is a list": {"name": ["Echo_word"], "arguments": {}},
    "name is a number": {"name": 5},
    "name is a dictionary": {"name": {}},
    "name is false": {"name": False},
    "no name": {"arguments": {}},
    "empty": {},
}


class EchoWord(BaseTool):
    """Counts its calls."""

    calls = 0

    def run(self, arguments=None, **kwargs):
        """Return the word."""
        EchoWord.calls += 1
        return arguments["word"]


@pytest.fixture
def tu():
    """A ToolUniverse with one tool."""
    universe = ToolUniverse(load_workspace=False)
    universe.register_custom_tool(EchoWord, tool_config=dict(CONFIG))
    yield universe
    universe.close()


def _is_error(result, word="name"):
    return result["status"] == "error" and word in result["error"].lower()


@pytest.mark.parametrize("call", BAD.values(), ids=BAD)
def test_one_malformed_call(tu, call):
    """The four public ways to run one call."""
    assert _is_error(tu.run_one_function(call))
    assert _is_error(tu.run(call))
    assert _is_error(asyncio.run(tu.run_one_function_async(call)))

    async def in_a_loop():
        return await tu.run(call)

    assert _is_error(asyncio.run(in_a_loop()))


@pytest.mark.parametrize("workers", [None, 3])
@pytest.mark.parametrize("call", BAD.values(), ids=BAD)
def test_a_malformed_call_does_not_stop_the_batch(tu, call, workers):
    """Its neighbours still run, and each error stands in its own place."""
    results = tu.run([call, GOOD, call], max_workers=workers)
    assert _is_error(results[0]) and _is_error(results[2])
    assert results[1] == "yes"

    async def in_a_loop():
        return await tu.run([call, GOOD])

    results = asyncio.run(in_a_loop())
    assert _is_error(results[0]) and results[1] == "yes"


def test_a_batch_of_calls_without_a_name(tu):
    """The reported case; also with the batch given as text or as messages."""
    assert all(_is_error(result) for result in tu.run([{}, {}]))
    assert all(_is_error(result) for result in tu.run("[{}, {}]"))
    messages = tu.run([{}, 5], return_message=True)
    assert [message["role"] for message in messages] == ["assistant", "tool", "tool"]


@pytest.mark.parametrize("call", [5, "text", None, [GOOD]])
def test_something_that_is_no_dictionary(tu, call):
    """run() reads text and lists itself, so only run_one_function gets these as they are."""
    assert _is_error(tu.run_one_function(call), "dictionary")
    assert _is_error(asyncio.run(tu.run_one_function_async(call)), "dictionary")
    assert _is_error(tu.run([call, GOOD])[0], "dictionary")
    assert _is_error(tu.run("5"), "dictionary")


def test_checking_a_list_of_calls(tu):
    """check_function_call answers about one call and says so."""
    expected = (False, "A function call must be a dictionary, got list.")
    for calls in ([GOOD], [GOOD, GOOD], [{}, {}], []):
        assert tu.check_function_call(calls) == expected
        assert tu.check_function_call(calls, function_config=CONFIG) == expected
        assert evaluate_function_call(CONFIG, calls) == expected
        assert evaluate_function_call_from_toolbox(tu, calls) == expected
        assert EchoWord(CONFIG).check_function_call(calls) == expected
    assert tu.check_function_call("5")[0] is False
    assert tu.check_function_call(GOOD) == (True, "Function call is valid.")


def test_good_input_is_read_as_before(tu):
    """Calls, batches with a repeated call, and text in pieces."""
    EchoWord.calls = 0
    assert tu.run([GOOD, GOOD]) == ["yes", "yes"]
    assert EchoWord.calls == 1
    text = json.dumps(GOOD)
    assert extract_function_call_json([text[:9], text[9:]], verbose=False) == GOOD
    assert extract_function_call_json([], verbose=False) == []
    assert tu.run([]) == []
