"""The text a model reads holds the same content in as few tokens as JSON allows.

Each call goes through a real MCP client, because that text is what a model pays for.
"""

import asyncio
import json

import pytest
from fastmcp import Client

from tooluniverse import ToolUniverse, smcp
from tooluniverse.smcp import SMCP

pytestmark = pytest.mark.unit

ANSWER = {
    "status": "success",
    "data": [{"name": "Sjögren, type: 1", "score": 0.1, "ids": [1, 2]}, None],
}
COMPACT = (
    '{"status":"success","data":[{"name":"Sjögren, type: 1","score":0.1,'
    '"ids":[1,2]},null]}'
)


@pytest.fixture(scope="module")
def server():
    tu = ToolUniverse()
    tu.register_custom_tool(
        tool_class=type("StubTool", (), {"__init__": lambda self, config: None}),
        tool_name="StubTool",
        tool_config={
            "name": "stub",
            "type": "StubTool",
            "description": "Answers with what the test asks for.",
            "parameter": {
                "type": "object",
                "properties": {"q": {"type": "string", "description": "Anything"}},
                "required": ["q"],
            },
        },
    )
    made = SMCP(
        tooluniverse_config=tu,
        auto_expose_tools=True,
        search_enabled=True,
        persist_oversized_results=False,
    )
    yield made
    tu.close()


@pytest.fixture
def ask(server, monkeypatch):
    """Call an MCP tool while ToolUniverse answers with ``answer``."""

    def call(tool, answer):
        def run(*_args, **_kwargs):
            if isinstance(answer, Exception):
                raise answer
            return answer

        monkeypatch.setattr(server.tooluniverse, "run_one_function", run)

        async def through_client():
            async with Client(server) as client:
                argument = "query" if tool == "find_tools" else "q"
                return await client.call_tool_mcp(tool, {argument: "x"})

        return asyncio.run(through_client())

    return call


@pytest.mark.parametrize("tool", ["stub", "find_tools"])
@pytest.mark.parametrize(
    "answer, text",
    [
        (ANSWER, COMPACT),
        ([ANSWER], f"[{COMPACT}]"),
        # a tool that writes its own JSON, with a layout and with escapes
        (json.dumps(ANSWER, indent=2), COMPACT),
        (json.dumps(ANSWER, ensure_ascii=False), COMPACT),
    ],
)
def test_json_is_sent_without_layout(ask, tool, answer, text):
    assert ask(tool, answer).content[0].text == text


def test_an_error_is_sent_without_layout(ask):
    text = ask("stub", ValueError("no, sorry: x")).content[0].text
    assert (
        text
        == '{"error":"Error executing stub: no, sorry: x","error_type":"ValueError"}'
    )


def test_text_that_is_not_json_keeps_its_spaces(ask):
    said = "one, two:  three\n  é"
    assert json.loads(ask("stub", said).content[0].text) == {"result": said}


@pytest.mark.parametrize(
    "text, compact",
    [
        # what parsing and writing again would change
        (
            '{"p": 0.10, "x": 1.23456789012345678901}',
            '{"p":0.10,"x":1.23456789012345678901}',
        ),
        ('{"a": 1, "a": 2}', '{"a":1,"a":2}'),
        ("[1E5, NaN, -0]", "[1E5,NaN,-0]"),
        # quotes, backslashes and layout inside a string are content
        (r'{"a": "x\", \"y\\", "b": "\n  "}', r'{"a":"x\", \"y\\","b":"\n  "}'),
        (r'["\\u00e9", "\u00e9", "\ud83e\uddec"]', r'["\\u00e9","é","🧬"]'),
        # half of a pair has no form but the escape
        (r'["\ud83e \u00e9"]', r'["\ud83e \u00e9"]'),
        ("\n{ }\n", "{}"),
        (' "a, b" ', '"a, b"'),
    ],
)
def test_layout_goes_and_content_stays(text, compact):
    assert smcp._compact_json_text(text) == compact
    assert repr(json.loads(compact)) == repr(json.loads(text))


def test_find_tools_sends_its_answer_once(server, ask):
    """Its four siblings do; a second copy in structuredContent doubles the reply."""
    reply = ask("find_tools", ANSWER)
    assert reply.content[0].text == COMPACT
    assert reply.structuredContent is None

    async def listed():
        async with Client(server) as client:
            return {tool.name: tool for tool in await client.list_tools()}

    assert asyncio.run(listed())["find_tools"].outputSchema is None


def test_a_reply_over_the_limit_only_through_spaces_arrives_whole(ask):
    rows = [{"i": i} for i in range(9000)]
    answer = {"status": "success", "data": rows}
    assert len(json.dumps(answer)) > smcp.MAX_RESPONSE_CHARS
    text = ask("stub", answer).content[0].text
    assert len(text) <= smcp.MAX_RESPONSE_CHARS
    assert json.loads(text) == answer


def test_methods_replaced_at_run_time_are_still_called(server, monkeypatch):
    """A hosted service puts its own search, runner and output schemas in these places."""

    async def search(*_args, **_kwargs):
        return '{"mine": "search"}'

    monkeypatch.setattr(server, "_perform_tool_search", search)
    checked = []

    def validate(name, arguments):
        checked.append((name, arguments))
        return None

    monkeypatch.setattr(server.tooluniverse, "_validate_parameters", validate)

    async def through_client():
        for tool in server.local_provider._components.values():
            if hasattr(tool, "output_schema"):
                monkeypatch.setattr(tool, "output_schema", None)
        async with Client(server) as client:
            found = await client.call_tool_mcp("find_tools", {"query": "x"})
            await client.call_tool_mcp("stub", {"q": "x"})
            return found

    found = asyncio.run(through_client())
    assert found.content[0].text == '{"mine": "search"}'
    assert checked == [("stub", {"q": "x"})]
