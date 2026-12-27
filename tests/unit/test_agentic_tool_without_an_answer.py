"""An AI tool whose model gives no answer says so, with the reason.

The model clients log an error and return None, and the tool passed that on as
``{"success": True, "result": None}``. Callers took it for an answer.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from tooluniverse.agentic_tool import AgenticTool
from tooluniverse.compose_scripts import output_summarizer, tool_graph_composer
from tooluniverse.tool_finder_llm import ToolFinderLLM

pytestmark = pytest.mark.unit


class _Model(BaseHTTPRequestHandler):
    """Speaks OpenAI's protocol; the name of the model decides what it does."""

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        model = json.loads(self.rfile.read(size))["model"]
        message = {"content": {"works": "42", "cut_short": ""}.get(model)}
        if model == "refuses":
            message["refusal"] = "I will not"
        finish = "length" if model == "cut_short" else "stop"
        choice = {"index": 0, "message": message, "finish_reason": finish}
        status, body = 200, {"choices": [choice]}
        if model == "gone":
            status, body = 404, {"error": {"message": "no such model"}}
        if model == "error_page":
            status, body = 404, {"error": {"message": "<p>" * 100_000}}
        if model == "busy_then_silent" and not self.server.was_busy:
            self.server.was_busy = True
            status, body = 429, {"error": {"message": "slow down"}}
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


@pytest.fixture
def ask(monkeypatch):
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
    server.was_busy = False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key")
    monkeypatch.setenv("OPENAI_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")

    def run(model, **settings):
        tool = AgenticTool(
            {
                "name": "asks",
                "type": "AgenticTool",
                "prompt": "Answer {q}",
                "input_arguments": ["q"],
                "parameter": {
                    "type": "object",
                    "properties": {"q": {"type": "string"}},
                    "required": ["q"],
                },
                "configs": {
                    "api_type": "OPENAI",
                    "model_id": model,
                    "validate_api_key": False,
                    "return_json": False,
                    **settings,
                },
            }
        )
        return tool.run({"q": "?"})

    yield run
    server.shutdown()
    server.server_close()


def test_a_failed_question_is_an_error_with_the_reason(ask):
    reply = ask("gone")
    assert reply["success"] is False
    assert reply["error_type"] == "NoModelAnswer"
    assert "gone" in reply["error"] and "no such model" in reply["error"]
    assert "result" not in reply


def test_a_reply_without_text_is_an_error(ask):
    reply = ask("silent")
    assert reply["success"] is False
    assert "its reply had no text" in reply["error"]


def test_an_earlier_failure_is_not_given_as_the_reason(ask):
    ask("gone")
    assert "no such model" not in ask("silent")["error"]


def test_an_answer_is_returned_as_before(ask):
    reply = ask("works")
    assert (reply["success"], reply["result"]) == (True, "42")
    assert ask("works", return_metadata=False) == "42"


def test_without_metadata_the_error_is_still_an_error(ask):
    reply = ask("gone", return_metadata=False)
    assert "no such model" in str(reply)


def test_the_reason_names_a_refusal_and_the_length_limit(ask):
    assert "finish reason: length" in ask("cut_short")["error"]
    assert "I will not" in ask("refuses")["error"]


def test_a_long_error_page_is_shortened(ask):
    assert len(ask("error_page")["error"]) < 1500


def test_an_error_that_a_retry_got_past_is_not_the_reason(ask):
    reply = ask("busy_then_silent", retry_delay=0)
    assert "its reply had no text" in reply["error"]
    assert "slow down" not in reply["error"]


FAILED = {
    "success": False,
    "error": "OPENAI model x gave no answer. Prompt: are the tools highly compatible?",
    "error_type": "NoModelAnswer",
    "metadata": {"prompt_used": "are the tools highly compatible?"},
}


def test_the_tool_finder_passes_the_failure_on(monkeypatch):
    finder = ToolFinderLLM.__new__(ToolFinderLLM)
    finder.tooluniverse = SimpleNamespace(all_tool_dict=dict.fromkeys(range(100)))
    finder.agentic_tool = SimpleNamespace(run=lambda arguments: FAILED)
    monkeypatch.setattr(
        finder, "_get_available_tools", lambda: [{"name": "A", "description": "a"}]
    )
    reply = finder.find_tools_llm("protein")
    assert reply["success"] is False
    assert "gave no answer" in reply["error"]
    assert reply["selected_tools"] == []


def test_a_failed_comparison_makes_no_edge_in_the_tool_graph():
    tools = [{"name": "A", "description": "a"}, {"name": "B", "description": "b"}]
    graph = tool_graph_composer._build_compatibility_graph(
        tools, "quick", 60, lambda name, arguments: FAILED
    )
    assert graph["edges"] == []


@pytest.mark.parametrize("chunk_size", [100_000, 3_000])
def test_a_failed_summary_does_not_replace_the_output(chunk_size):
    reply = output_summarizer.compose(
        {
            "tool_output": "real data " * 1000,
            "chunk_size": chunk_size,
            "max_summary_length": 1000,
        },
        None,
        lambda name, arguments: FAILED,
    )
    assert reply["success"] is False
    assert reply["original_output"] == "real data " * 1000


def test_a_summary_says_which_part_is_missing():
    replies = iter([{"success": True, "result": "one"}, FAILED, {"result": "three"}])
    reply = output_summarizer.compose(
        {
            "tool_output": "real data " * 900,
            "chunk_size": 3_000,
            "max_summary_length": 1000,
        },
        None,
        lambda name, arguments: next(replies),
    )
    assert reply["success"] is True
    assert reply["summary"].startswith("one\n\nthree\n\n[Incomplete: part 2 of 3")


@pytest.mark.parametrize("return_metadata", [True, False])
def test_a_tool_without_any_model_returns_an_error_object(
    ask, monkeypatch, return_metadata
):
    monkeypatch.setenv("AGENTIC_TOOL_FALLBACK_CHAIN", "[]")
    reply = ask("gone", validate_api_key=True, return_metadata=return_metadata)
    assert reply["error_type"] == "ToolUnavailable"
    assert "not available" in reply["error"]
    assert "result" not in reply
