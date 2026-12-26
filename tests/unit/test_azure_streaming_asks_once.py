"""A streamed answer from Azure is read from the stream, not asked for a second time.

The Azure client called a helper that only the OpenAI-compatible client had. Every
streamed answer failed at its first chunk and was requested again without streaming.
"""

import logging
from types import SimpleNamespace

import pytest

from tooluniverse.llm_clients import (
    AzureOpenAIClient,
    GeminiClient,
    OpenAICompatibleClient,
)


class _RateLimitError(Exception):
    pass


def _chunk(text):
    return SimpleNamespace(
        choices=[SimpleNamespace(delta=SimpleNamespace(content=text))]
    )


def test_a_streamed_answer_takes_one_request():
    requests = []

    def create(**kwargs):
        requests.append(kwargs)
        if kwargs.get("stream"):
            # Azure opens a stream with a chunk that has no choices
            return iter([SimpleNamespace(choices=[]), _chunk("Hel"), _chunk("lo")])
        message = SimpleNamespace(content="Hello")
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])

    client = AzureOpenAIClient.__new__(AzureOpenAIClient)
    client.model_name = "gpt-4o"
    client.logger = logging.getLogger("test")
    client._openai = SimpleNamespace(RateLimitError=_RateLimitError)
    completions = SimpleNamespace(create=create)
    client.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    pieces = list(
        client.infer_stream(
            [{"role": "user", "content": "Hi"}], 0.0, 10, False, retry_delay=0
        )
    )

    assert pieces == ["Hel", "lo"]
    assert [r.get("stream") for r in requests] == [True]


@pytest.mark.parametrize("client_class", [AzureOpenAIClient, OpenAICompatibleClient])
@pytest.mark.parametrize("error", [_RateLimitError, ConnectionError])
def test_a_stream_that_breaks_does_not_send_its_text_twice(client_class, error):
    requests = []

    def broken_stream():
        yield _chunk("The answer")
        raise error("connection lost")

    def create(**kwargs):
        requests.append(kwargs)
        return broken_stream()

    client = client_class.__new__(client_class)
    client.model_name = "gpt-4o"
    client.logger = logging.getLogger("test")
    client._openai = SimpleNamespace(RateLimitError=_RateLimitError)
    completions = SimpleNamespace(create=create)
    client.client = SimpleNamespace(chat=SimpleNamespace(completions=completions))

    pieces = []
    with pytest.raises(error):
        for piece in client.infer_stream(
            [{"role": "user", "content": "Hi"}], 0.0, 10, False, retry_delay=0
        ):
            pieces.append(piece)

    # AgenticTool then asks once more without streaming and takes that answer
    assert pieces == ["The answer"]
    assert len(requests) == 1


def test_a_broken_gemini_stream_does_not_send_its_text_twice():
    def broken_stream(**kwargs):
        yield {"text": "The answer"}
        raise ConnectionError("connection lost")

    client = GeminiClient.__new__(GeminiClient)
    client.model_name = "gemini"
    client.logger = logging.getLogger("test")
    client._build_config = lambda *args, **kwargs: None
    models = SimpleNamespace(generate_content_stream=broken_stream)
    client._client = SimpleNamespace(models=models)

    pieces = []
    with pytest.raises(ConnectionError):
        for piece in client.infer_stream(
            [{"role": "user", "content": "Hi"}], 0.0, 10, False, retry_delay=0
        ):
            pieces.append(piece)
    assert pieces == ["The answer"]
