"""An AI tool sends no paid test message before its first question.

The first question itself shows whether the key and the model are accepted, and a
refusal still leads to the next model of the fallback chain. The ``openai`` module
is replaced by a fake that counts requests, so nothing leaves the machine.
"""

import sys
import threading
from types import SimpleNamespace

import pytest

from tooluniverse import credential_context
from tooluniverse.agentic_tool import AgenticTool

pytestmark = pytest.mark.unit


class _ApiError(Exception):
    def __init__(self, status_code, message="refused"):
        super().__init__(message)
        self.status_code = status_code


class _RateLimitError(_ApiError):
    pass


class _FakeOpenAI:
    """Answers by model name and key; ``log`` holds (kind, model, key)."""

    log = []

    def __init__(self, **kwargs):
        self.key = kwargs["api_key"]
        completions = SimpleNamespace(create=self._create, parse=self._create)
        self.chat = SimpleNamespace(completions=completions)

    def _create(self, model, messages, stream=False, **_):
        text = messages[0]["content"]
        self.log.append(("test" if text == "ping" else "question", model, self.key))
        if self.key == "wrong":
            raise _ApiError(401, "bad key")
        if model == "gone":
            raise _ApiError(404, "no such model")
        if model == "busy":
            raise _RateLimitError(429, "slow down")
        if model == "busy-once" and len(self.log) == 1:
            raise _RateLimitError(429, "slow down")
        if "TOO LONG" in text:
            raise _ApiError(400, "context length exceeded")
        content = None if model == "silent" else f"answer of {model}"
        if stream:
            delta = SimpleNamespace(content=content)
            return iter([SimpleNamespace(choices=[SimpleNamespace(delta=delta)])])
        message = SimpleNamespace(content=content)
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


@pytest.fixture
def sent(monkeypatch):
    for name in (
        "AZURE_OPENAI_API_KEY",
        "OPENROUTER_API_KEY",
        "GEMINI_API_KEY",
        "OPENAI_BASE_URL",
        "VLLM_SERVER_URL",
        "TOOLUNIVERSE_LLM_DEFAULT_PROVIDER",
        "TOOLUNIVERSE_LLM_MODEL_DEFAULT",
        "TOOLUNIVERSE_LLM_CONFIG_MODE",
        "AGENTIC_TOOL_FALLBACK_CHAIN",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "right")
    monkeypatch.setattr(_FakeOpenAI, "log", [])
    monkeypatch.setitem(
        sys.modules,
        "openai",
        SimpleNamespace(OpenAI=_FakeOpenAI, RateLimitError=_RateLimitError),
    )
    return _FakeOpenAI.log


def _tool(model="good", **configs):
    return AgenticTool(
        {
            "name": "Asker",
            "prompt": "Q: {q}",
            "input_arguments": ["q"],
            "parameter": {
                "type": "object",
                "properties": {"q": {"type": "string"}},
                "required": ["q"],
            },
            "configs": {
                "api_type": "OPENAI",
                "model_id": model,
                "use_global_fallback": False,
                "max_retries": 3,
                "retry_delay": 0,
                **configs,
            },
        }
    )


def _with_fallback(model, **configs):
    return _tool(
        model, fallback_api_type="OPENAI", fallback_model_id="spare", **configs
    )


def test_only_the_questions_are_sent(sent):
    for _ in range(3):
        tool = _tool()
        assert sent == [] or sent[-1][0] == "question"
        assert tool.run({"q": "hi"})["result"] == "answer of good"
    assert [kind for kind, _, _ in sent] == ["question"] * 3


def test_wrong_key_reports_unavailable_and_stays_so(sent, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "wrong")
    tool = _tool()
    for _ in range(2):
        result = tool.run({"q": "hi"})
        assert result["success"] is False
        assert result["error_type"] == "ToolUnavailable"
        assert "not available" in result["error"] and "bad key" in result["error"]
    assert sent == [("question", "good", "wrong")]
    assert tool.is_available() is False


@pytest.mark.parametrize("model", ["gone", "busy"])
def test_refused_model_leads_to_the_fallback(sent, model):
    tool = _with_fallback(model, max_retries=5, retry_delay=60)
    result = tool.run({"q": "hi"})
    assert result["result"] == "answer of spare"
    assert result["metadata"]["model_info"]["model_id"] == "spare"
    # The refused model costs no waiting and no answered (paid) message
    assert [m for _, m, _ in sent] == [model, model, "spare"]
    tool.run({"q": "again"})
    assert sent[3:] == [("question", "spare", "right")]


def test_streaming_moves_on_without_mixing_texts(sent):
    chunks = []
    result = _with_fallback("gone").run({"q": "hi"}, stream_callback=chunks.append)
    assert result["result"] == "answer of spare" == "".join(chunks)


def test_a_refused_question_does_not_condemn_the_model(sent):
    tool = _with_fallback("good")
    assert tool.run({"q": "TOO LONG"})["result"] is None
    assert "spare" not in [m for _, m, _ in sent]
    assert tool.run({"q": "hi"})["result"] == "answer of good"


def test_a_passing_limit_is_retried_on_the_same_model(sent):
    assert _with_fallback("busy-once").run({"q": "hi"})["result"] == (
        "answer of busy-once"
    )


def test_an_empty_answer_is_not_asked_for_again(sent):
    assert _with_fallback("silent").run({"q": "hi"})["result"] is None
    assert sent == [("question", "silent", "right")]


def test_asking_for_availability_gives_a_checked_answer(sent):
    tool = _with_fallback("gone")
    assert tool.is_available() is True
    assert tool.get_model_info()["current_model_id"] == "spare"
    assert [kind for kind, _, _ in sent] == ["test", "test"]
    assert _tool("gone").get_availability_status()["is_available"] is False


def test_one_callers_key_never_decides_for_another(sent):
    def ask(key):
        with credential_context({"OPENAI_API_KEY": key}):
            return _tool().run({"q": "hi"})

    assert ask("wrong")["success"] is False
    assert ask("right")["success"] is True
    assert ask("wrong")["success"] is False


def test_a_late_fallback_keeps_the_callers_key(sent, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "of-the-server")
    with credential_context({"OPENAI_API_KEY": "of-the-caller"}):
        tool = _with_fallback("gone")
    assert tool.run({"q": "hi"})["success"] is True  # outside the scope
    assert {key for _, _, key in sent} == {"of-the-caller"}


def test_concurrent_first_questions_all_reach_the_fallback(sent):
    tool = _with_fallback("gone")
    results, start = [], threading.Barrier(8)

    def ask():
        start.wait()
        results.append(tool.run({"q": "hi"})["result"])

    threads = [threading.Thread(target=ask) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results == ["answer of spare"] * 8
