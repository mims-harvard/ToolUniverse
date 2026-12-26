"""An AI tool whose model gives no answer says so, with the reason.

The model clients log an error and return None, and the tool passed that on as
``{"success": True, "result": None}``. Callers took it for an answer.
"""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from tooluniverse.agentic_tool import AgenticTool

pytestmark = pytest.mark.unit


class _Model(BaseHTTPRequestHandler):
    """Speaks OpenAI's protocol; the name of the model decides what it does."""

    def do_POST(self):
        size = int(self.headers["Content-Length"])
        model = json.loads(self.rfile.read(size))["model"]
        text = {"works": "42", "silent": None}.get(model)
        status, body = 200, {"choices": [{"message": {"content": text}}]}
        if model == "gone":
            status, body = 404, {"error": {"message": "no such model"}}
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
