"""Tools with the same model and key share one paid test message.

The test message alone decides whether a model is used, so a passing fault while a
question is answered never drops a model. The ``openai`` module is replaced by a
fake that counts requests; nothing leaves the machine.
"""

import sys
import threading
from types import SimpleNamespace

import pytest

from tooluniverse import agentic_tool, credential_context
from tooluniverse.agentic_tool import AgenticTool

pytestmark = pytest.mark.unit


class _ApiError(Exception):
    def __init__(self, status_code, message="refused"):
        super().__init__(message)
        self.status_code = status_code


class RateLimitError(_ApiError):
    pass


class APIConnectionError(Exception):
    pass


def _chunk(text):
    delta = SimpleNamespace(content=text)
    return SimpleNamespace(choices=[SimpleNamespace(delta=delta)])


class _FakeOpenAI:
    """Answers by model name and key; ``log`` holds (kind, model, key)."""

    log = []
    faults = []  # raised one by one by the next questions
    room = None  # a semaphore: questions answered at the same time

    def __init__(self, **kwargs):
        self.key = kwargs["api_key"]
        completions = SimpleNamespace(create=self._create, parse=self._create)
        self.chat = SimpleNamespace(completions=completions)

    def _create(self, model, messages, stream=False, **_):
        kind = "test" if messages[0]["content"] == "ping" else "question"
        self.log.append((kind, model, self.key))
        if self.key == "wrong":
            raise _ApiError(401, "bad key")
        if model == "gone":
            raise _ApiError(404, "no such model")
        if model == "crowded" and not self.room.acquire(blocking=False):
            raise RateLimitError(429, "slow down")
        try:
            if model == "crowded" and kind == "question":
                threading.Event().wait(0.05)
            fault = self.faults.pop(0) if kind == "question" and self.faults else None
            if stream:
                return self._stream(model, fault)
            if fault:
                raise fault
        finally:
            if model == "crowded":
                self.room.release()
        message = SimpleNamespace(content=f"answer of {model}")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    @staticmethod
    def _stream(model, fault):
        yield _chunk("answer ")
        if fault:
            raise fault
        yield _chunk(f"of {model}")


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
    monkeypatch.setattr(_FakeOpenAI, "faults", [])
    monkeypatch.setattr(_FakeOpenAI, "room", threading.Semaphore(4))
    if hasattr(agentic_tool, "_answered_tests"):
        monkeypatch.setattr(agentic_tool, "_answered_tests", {})
    monkeypatch.setitem(
        sys.modules,
        "openai",
        SimpleNamespace(
            OpenAI=_FakeOpenAI,
            RateLimitError=RateLimitError,
            APIConnectionError=APIConnectionError,
        ),
    )
    return _FakeOpenAI.log


def _tool(model="good", fallback=False, **configs):
    if fallback:
        configs.update(fallback_api_type="OPENAI", fallback_model_id="spare")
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


def _tests(sent):
    return [entry for entry in sent if entry[0] == "test"]


def _burst(tool, count=12):
    """Ask ``count`` first questions at once; limit is 4 at the same time."""
    results, start = [], threading.Barrier(count)

    def ask():
        start.wait()
        results.append(tool.run({"q": "hi"}))

    threads = [threading.Thread(target=ask) for _ in range(count)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return results


# ------------------------------------------------------ one test for many tools


def test_tools_with_the_same_model_and_key_share_one_test(sent):
    for _ in range(4):
        assert _tool().run({"q": "hi"})["result"] == "answer of good"
    assert len(_tests(sent)) == 1
    assert len(sent) == 5


def test_another_model_key_or_endpoint_is_tested_again(sent, monkeypatch):
    _tool()
    _tool("better")
    monkeypatch.setenv("OPENAI_API_KEY", "right-too")
    _tool()
    monkeypatch.setenv("OPENAI_BASE_URL", "http://elsewhere.invalid/v1")
    _tool()
    assert len(_tests(sent)) == 4


def test_a_success_counts_only_for_a_while(sent, monkeypatch):
    _tool()
    clock = agentic_tool.time.monotonic
    later = agentic_tool._TEST_COUNTS_FOR_SECONDS + 1
    monkeypatch.setattr(agentic_tool.time, "monotonic", lambda: clock() + later)
    _tool()
    assert len(_tests(sent)) == 2
    assert len(agentic_tool._answered_tests) == 1  # the old entry is gone


def test_a_failed_test_is_not_remembered(sent, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "wrong")
    for _ in range(2):
        result = _tool().run({"q": "hi"})
        assert result["error_type"] == "ToolUnavailable"
        assert "bad key" in result["error"]
    assert len(_tests(sent)) == 2 == len(sent)


def test_one_callers_key_never_decides_for_another(sent):
    def ask(key):
        with credential_context({"OPENAI_API_KEY": key}):
            return _tool().run({"q": "hi"})["success"]

    assert [ask(k) for k in ("right", "wrong", "right", "wrong")] == [
        True,
        False,
        True,
        False,
    ]
    assert [key for _, _, key in _tests(sent)] == ["right", "wrong", "wrong"]


def test_no_key_is_kept_readable(sent):
    _tool()
    assert "right" not in repr(agentic_tool._answered_tests)
    assert b"right" not in b"".join(agentic_tool._answered_tests)


# ------------------------------------- a passing fault does not drop the model


@pytest.mark.parametrize("fallback", [False, True])
def test_a_dropped_connection_does_not_drop_the_model(sent, fallback):
    tool = _tool(fallback=fallback)
    _FakeOpenAI.faults.append(APIConnectionError("connection reset"))
    for _ in range(2):
        assert tool.run({"q": "hi"})["result"] == "answer of good"
    assert "spare" not in [model for _, model, _ in sent]


@pytest.mark.parametrize("fallback", [False, True])
def test_many_first_questions_over_a_rate_limit_are_all_answered(sent, fallback):
    tool = _tool("crowded", fallback=fallback, max_retries=8, retry_delay=0.05)
    results = _burst(tool)
    assert [r.get("result") for r in results] == ["answer of crowded"] * 12
    assert tool.run({"q": "later"})["result"] == "answer of crowded"


def test_each_answer_names_the_model_that_gave_it(sent):
    # Another caller's fault while the first answer is under way
    results = _burst(_tool("crowded", fallback=True, max_retries=8, retry_delay=0.05))
    for result in results:
        named = result["metadata"]["model_info"]["model_id"]
        assert result["result"] == f"answer of {named}"


def test_a_cut_off_streamed_answer_is_asked_for_again(sent):
    tool = _tool()
    _FakeOpenAI.faults.append(APIConnectionError("connection reset"))
    result = tool.run({"q": "hi"}, stream_callback=lambda chunk: None)
    assert result["success"] is True
    assert result["result"].endswith("answer of good")


def test_a_tool_uses_only_the_keys_it_was_made_with(sent, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "of-the-server")
    tool = _tool("gone", fallback=True)
    for user in ("user-a", "user-b"):
        with credential_context({"OPENAI_API_KEY": user}):
            assert tool.run({"q": "hi"})["result"] == "answer of spare"
    assert {key for _, _, key in sent} == {"of-the-server"}
