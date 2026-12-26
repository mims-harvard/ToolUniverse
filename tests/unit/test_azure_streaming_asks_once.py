"""A streamed answer from Azure is read from the stream, not asked for a second time.

The Azure client called a helper that only the OpenAI-compatible client had. Every
streamed answer failed at its first chunk and was requested again without streaming.
"""

import logging
from types import SimpleNamespace

from tooluniverse.llm_clients import AzureOpenAIClient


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
