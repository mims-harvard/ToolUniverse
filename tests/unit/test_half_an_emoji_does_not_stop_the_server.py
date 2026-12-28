"""An answer with half of a surrogate pair reaches the client, and the server goes on.

Services sometimes cut a text inside an emoji. json.loads keeps the half that is left, but
it has no UTF-8 form: writing the reply raised an error and the stdio server ended.
"""

import asyncio
import json
import os
import sys
import textwrap

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from tooluniverse.smcp import _sendable, _truncate_response

pytestmark = pytest.mark.unit

SERVER = """
    from tooluniverse import ToolUniverse
    from tooluniverse.base_tool import BaseTool
    from tooluniverse.smcp import SMCP

    half = "cut \\ud83e"

    class Halves(BaseTool):
        def run(self, arguments=None, **kwargs):
            kind = arguments["kind"]
            if kind == "error":
                raise ValueError(half)
            return {
                "dict": {"data": half, "whole": "\\U0001f9ec \\u00e9"},
                "json": '{"data": "' + half + '"}',
                "text": half,
                "long": {"data": [half + "x" * 100] * 3000},
            }[kind]

    tu = ToolUniverse()
    tu.register_custom_tool(
        Halves,
        "Halves",
        {
            "name": "halves",
            "type": "Halves",
            "description": "Answers with half an emoji.",
            "parameter": {
                "type": "object",
                "properties": {"kind": {"type": "string"}},
                "required": ["kind"],
            },
        },
    )
    SMCP(
        name="probe",
        tooluniverse_config=tu,
        search_enabled=False,
        persist_oversized_results=False,
    ).run(transport="stdio", show_banner=False)
"""


def test_the_stdio_server_survives_every_kind_of_answer(tmp_path):
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(p for p in sys.path if p)}
    transport = StdioTransport(
        sys.executable, ["-c", textwrap.dedent(SERVER)], env=env, cwd=str(tmp_path)
    )

    async def ask():
        async with Client(transport, timeout=60) as client:
            answers = {}
            for kind in ("dict", "json", "text", "long", "error", "dict"):
                reply = await client.call_tool_mcp("halves", {"kind": kind})
                answers[kind] = reply.content[0].text
            return answers

    answers = asyncio.run(asyncio.wait_for(ask(), 100))

    assert json.loads(answers["dict"]) == {
        "data": "cut \ud83e",
        "whole": "\U0001f9ec \u00e9",
    }
    assert "\U0001f9ec \u00e9" in answers["dict"]  # whole characters stay as they are
    assert json.loads(answers["json"]) == {"data": "cut \ud83e"}
    assert json.loads(answers["text"]) == {"result": "cut \ud83e"}
    assert "cut \\ud83e" in answers["long"]
    assert "cut \\ud83e" in answers["error"]


def test_the_full_answer_is_still_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    monkeypatch.setattr("tempfile.tempdir", None)
    value = {"data": ["cut \ud83e"] * 10}
    shown = _truncate_response(value, json.dumps(value, ensure_ascii=False), 400)
    with open(json.loads(shown)["_full_result_file"], encoding="utf-8") as saved:
        assert json.load(saved) == value


def test_other_text_is_not_touched():
    for text in ("plain", "\u00e9 \u4e2d \U0001f9ec", '{"a": "\\ud83e"}'):
        assert _sendable(text) == text
