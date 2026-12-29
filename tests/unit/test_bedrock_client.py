import ast
import pathlib
import subprocess
import sys
from types import SimpleNamespace

import pytest

from tooluniverse.agentic_tool import AgenticTool
from tooluniverse.llm_clients import BedrockClient, last_failure


class FakeBedrockRuntime:
    def __init__(self):
        self.calls = []
        self.stream_calls = []

    def converse(self, **kwargs):
        self.calls.append(kwargs)
        return {
            "output": {
                "message": {
                    "content": [
                        {"text": "hello"},
                        {"text": " world"},
                    ]
                }
            }
        }

    def converse_stream(self, **kwargs):
        self.stream_calls.append(kwargs)
        return {
            "stream": [
                {"contentBlockDelta": {"delta": {"text": "hel"}}},
                {"contentBlockDelta": {"delta": {"text": "lo"}}},
            ]
        }


@pytest.fixture
def fake_runtime(monkeypatch):
    runtime = FakeBedrockRuntime()

    class FakeSession:
        region_name = "us-west-2"

        def client(self, service_name, region_name=None):
            assert service_name == "bedrock-runtime"
            assert region_name == "us-east-1"
            return runtime

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    for name in (
        "BEDROCK_REGION",
        "BEDROCK_MAX_TOKENS_BY_MODEL",
        "BEDROCK_DEFAULT_MODEL_LIMITS",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_REGION", "us-east-1")
    return runtime


def test_bedrock_client_uses_converse_api(fake_runtime):
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("anthropic.claude-3-5-sonnet-20240620-v1:0", logger=logger)

    result = client.infer(
        messages=[
            {"role": "system", "content": "You are concise."},
            {"role": "user", "content": "Say hello"},
        ],
        temperature=0,
        max_tokens=32,
        return_json=True,
        max_retries=1,
        retry_delay=0,
    )

    assert result == "hello world"
    call = fake_runtime.calls[0]
    assert call["modelId"] == "anthropic.claude-3-5-sonnet-20240620-v1:0"
    assert call["messages"] == [{"role": "user", "content": [{"text": "Say hello"}]}]
    assert call["system"] == [
        {"text": "You are concise."},
        {"text": "Return only valid JSON."},
    ]
    assert call["inferenceConfig"] == {"temperature": 0, "maxTokens": 32}


def test_bedrock_streaming_uses_converse_stream(fake_runtime):
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("amazon.nova-pro-v1:0", logger=logger)

    chunks = list(
        client.infer_stream(
            messages=[{"role": "user", "content": "Say hello"}],
            temperature=None,
            max_tokens=8,
            return_json=False,
            max_retries=1,
            retry_delay=0,
        )
    )

    assert chunks == ["hel", "lo"]
    assert fake_runtime.stream_calls[0]["inferenceConfig"] == {"maxTokens": 8}


def test_bedrock_client_uses_profile_region(monkeypatch):
    runtime = FakeBedrockRuntime()
    observed = {}

    class FakeSession:
        region_name = "us-west-2"

        def client(self, service_name, region_name=None):
            observed["service_name"] = service_name
            observed["region_name"] = region_name
            return runtime

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    for name in ("BEDROCK_REGION", "AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(name, raising=False)

    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    BedrockClient("amazon.nova-lite-v1:0", logger=logger)

    assert observed == {
        "service_name": "bedrock-runtime",
        "region_name": "us-west-2",
    }


def test_bedrock_region_variables_are_tried_in_order(monkeypatch):
    """BEDROCK_REGION wins, then AWS_REGION, then AWS_DEFAULT_REGION."""
    observed = []

    class FakeSession:
        region_name = "eu-west-1"

        def client(self, service_name, region_name=None):
            observed.append(region_name)
            return FakeBedrockRuntime()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    monkeypatch.delenv("BEDROCK_DEFAULT_MODEL_LIMITS", raising=False)
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)

    monkeypatch.setenv("AWS_DEFAULT_REGION", "ap-south-1")
    BedrockClient("amazon.nova-lite-v1:0", logger=logger)
    monkeypatch.setenv("AWS_REGION", "us-east-2")
    BedrockClient("amazon.nova-lite-v1:0", logger=logger)
    monkeypatch.setenv("BEDROCK_REGION", "us-west-1")
    BedrockClient("amazon.nova-lite-v1:0", logger=logger)

    assert observed == ["ap-south-1", "us-east-2", "us-west-1"]


def test_bedrock_client_without_a_region_says_so(monkeypatch):
    """No region anywhere is a message that names the variables, not a crash."""

    class FakeSession:
        region_name = None

        def client(self, service_name, region_name=None):  # pragma: no cover
            raise AssertionError("a client must not be built without a region")

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    for name in ("BEDROCK_REGION", "AWS_REGION", "AWS_DEFAULT_REGION"):
        monkeypatch.delenv(name, raising=False)

    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    with pytest.raises(ValueError) as excinfo:
        BedrockClient("amazon.nova-lite-v1:0", logger=logger)

    message = str(excinfo.value)
    assert "BEDROCK_REGION" in message
    assert "AWS_REGION" in message


def test_bedrock_client_without_boto3_names_the_extra(monkeypatch):
    """A missing optional dependency names the extra that installs it."""
    monkeypatch.setitem(sys.modules, "boto3", None)
    monkeypatch.setenv("BEDROCK_REGION", "us-east-1")

    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    with pytest.raises(RuntimeError) as excinfo:
        BedrockClient("amazon.nova-lite-v1:0", logger=logger)

    assert "tooluniverse[bedrock]" in str(excinfo.value)


def test_importing_tooluniverse_does_not_import_boto3():
    """boto3 is optional: nothing may import it until a Bedrock client is built.

    The import sits inside ``BedrockClient.__init__`` rather than at module
    scope, so installing ToolUniverse without the extra stays usable. Checked
    on the tree rather than by indentation: a module-level ``try: import
    boto3`` is indented too, and would still run on every import.
    """
    source = (
        pathlib.Path(__file__).resolve().parents[2] / "src/tooluniverse/llm_clients.py"
    )
    if not source.exists():  # running against an installed package
        pytest.skip("needs the source tree")

    tree = ast.parse(source.read_text())
    deferred = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        deferred.extend(
            child for child in ast.walk(node) if isinstance(child, ast.Import)
        )
    at_module_scope = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        and node not in deferred
        and any(alias.name.split(".")[0] == "boto3" for alias in node.names)
    ]
    assert not at_module_scope, (
        "boto3 is imported where importing llm_clients runs it, at line(s) "
        f"{[node.lineno for node in at_module_scope]}"
    )

    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, tooluniverse.llm_clients as m; "
            "m.BaseLLMClient(); "
            "print('boto3' in sys.modules)",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert result.stdout.strip() == "False", result.stdout


def test_bedrock_resolves_default_max_tokens_from_the_model_family(fake_runtime):
    """max_tokens=None -- what AgenticTool always passes -- picks a family default."""
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("anthropic.claude-3-5-sonnet-20240620-v1:0", logger=logger)

    client.infer(
        messages=[{"role": "user", "content": "hi"}],
        temperature=None,
        max_tokens=None,
        return_json=False,
        max_retries=1,
        retry_delay=0,
    )

    assert fake_runtime.calls[0]["inferenceConfig"] == {"maxTokens": 4096}


def test_bedrock_max_tokens_env_override_wins_over_the_family_default(
    fake_runtime, monkeypatch
):
    monkeypatch.setenv("BEDROCK_MAX_TOKENS_BY_MODEL", '{"anthropic.claude": 777}')
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("anthropic.claude-3-5-sonnet-20240620-v1:0", logger=logger)

    client.infer(
        messages=[{"role": "user", "content": "hi"}],
        temperature=None,
        max_tokens=None,
        return_json=False,
        max_retries=1,
        retry_delay=0,
    )

    assert fake_runtime.calls[0]["inferenceConfig"] == {"maxTokens": 777}


@pytest.mark.parametrize(
    "model_id",
    [
        "us.anthropic.claude-3-5-sonnet-20240620-v1:0",
        "eu.anthropic.claude-3-7-sonnet-20250219-v1:0",
        "apac.anthropic.claude-3-5-sonnet-20240620-v1:0",
        "arn:aws:bedrock:us-east-1:123456789012:inference-profile/"
        "us.anthropic.claude-3-5-sonnet-20240620-v1:0",
    ],
)
def test_an_inference_profile_gets_the_same_family_default(fake_runtime, model_id):
    """The forms a caller actually configures reach the family's limit too.

    Most newer Anthropic and Nova models are on-demand only through a
    cross-region inference profile, so ``us.anthropic.claude-...`` and the
    profile ARN are what gets configured in practice. Matched literally,
    neither starts with ``anthropic.claude``, which left the table unused for
    exactly the models that cannot be called any other way.
    """
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient(model_id, logger=logger)

    client.infer(
        messages=[{"role": "user", "content": "hi"}],
        temperature=None,
        max_tokens=None,
        return_json=False,
        max_retries=1,
        retry_delay=0,
    )

    assert fake_runtime.calls[0]["inferenceConfig"] == {"maxTokens": 4096}
    assert fake_runtime.calls[0]["modelId"] == model_id


def test_an_entry_written_for_a_profile_id_wins_over_the_plain_model(
    fake_runtime, monkeypatch
):
    """The caller's own spelling is tried first, so it is never shadowed."""
    monkeypatch.setenv(
        "BEDROCK_MAX_TOKENS_BY_MODEL",
        '{"us.anthropic.claude": 1234, "anthropic.claude": 777}',
    )
    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient(
        "us.anthropic.claude-3-5-sonnet-20240620-v1:0", logger=logger
    )

    client.infer(
        messages=[{"role": "user", "content": "hi"}],
        temperature=None,
        max_tokens=None,
        return_json=False,
        max_retries=1,
        retry_delay=0,
    )

    assert fake_runtime.calls[0]["inferenceConfig"] == {"maxTokens": 1234}


def test_bedrock_failure_is_reported_as_the_reason_for_no_answer(monkeypatch):
    """The cause has to reach the caller.

    ``infer`` answers None on failure and AgenticTool reads ``last_failure``
    for the reason. Without a note, somebody whose account has no access to
    the model is told the reply "had no text".
    """

    class RefusingRuntime:
        def converse(self, **kwargs):
            raise RuntimeError("AccessDeniedException: model access not enabled")

    class FakeSession:
        region_name = "us-east-1"

        def client(self, service_name, region_name=None):
            return RefusingRuntime()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    monkeypatch.setenv("BEDROCK_REGION", "us-east-1")

    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("anthropic.claude-3-5-sonnet-20240620-v1:0", logger=logger)

    last_failure.set(None)
    assert (
        client.infer(
            messages=[{"role": "user", "content": "hi"}],
            temperature=None,
            max_tokens=8,
            return_json=False,
            max_retries=1,
            retry_delay=0,
        )
        is None
    )
    assert "model access not enabled" in (last_failure.get() or "")


def test_bedrock_stop_reason_is_reported_when_the_reply_has_no_text(monkeypatch):
    """A guardrail that filtered the answer is not an empty reply."""

    class FilteringRuntime:
        def converse(self, **kwargs):
            return {
                "output": {"message": {"content": []}},
                "stopReason": "guardrail_intervened",
            }

    class FakeSession:
        region_name = "us-east-1"

        def client(self, service_name, region_name=None):
            return FilteringRuntime()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    monkeypatch.setenv("BEDROCK_REGION", "us-east-1")

    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("anthropic.claude-3-5-sonnet-20240620-v1:0", logger=logger)

    last_failure.set(None)
    assert (
        client.infer(
            messages=[{"role": "user", "content": "hi"}],
            temperature=None,
            max_tokens=8,
            return_json=False,
            max_retries=1,
            retry_delay=0,
        )
        == ""
    )
    assert "guardrail_intervened" in (last_failure.get() or "")


def test_a_bedrock_tool_call_returns_an_error_instead_of_raising(monkeypatch):
    """A tool whose provider refuses answers with an error value.

    ToolUniverse tool calls return errors; they do not raise. The message has
    to carry the Bedrock cause so the caller knows what to fix.
    """

    class RefusingRuntime:
        def converse(self, **kwargs):
            raise RuntimeError("AccessDeniedException: model access not enabled")

        def converse_stream(self, **kwargs):
            raise RuntimeError("AccessDeniedException: model access not enabled")

    class FakeSession:
        region_name = "us-east-1"

        def client(self, service_name, region_name=None):
            return RefusingRuntime()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    monkeypatch.setenv("BEDROCK_REGION", "us-east-1")

    tool = AgenticTool(
        {
            "name": "bedrock_probe",
            "prompt": "Answer: {question}",
            "input_arguments": ["question"],
            "parameter": {
                "type": "object",
                "properties": {"question": {"type": "string"}},
                "required": ["question"],
            },
            "api_type": "BEDROCK",
            "model_id": "anthropic.claude-3-5-sonnet-20240620-v1:0",
            "validate_api_key": False,
            "max_retries": 1,
            "retry_delay": 0,
            "return_metadata": True,
        }
    )

    result = tool.run({"question": "hi"})

    assert result["success"] is False
    assert "model access not enabled" in result["error"]


def test_bedrock_stream_that_breaks_mid_answer_does_not_replay_it(monkeypatch):
    """A retry after text has gone out would send that text twice.

    AgenticTool forwards every chunk to the caller as it arrives, so a stream
    that fails partway through cannot be restarted: the caller has the first
    half already. The three other streaming clients raise instead; so does
    this one.
    """
    attempts = []

    class BreakingRuntime:
        def converse_stream(self, **kwargs):
            attempts.append(kwargs)

            def events():
                yield {"contentBlockDelta": {"delta": {"text": "half an "}}}
                raise RuntimeError("ThrottlingException: slow down")

            return {"stream": events()}

    class FakeSession:
        region_name = "us-east-1"

        def client(self, service_name, region_name=None):
            return BreakingRuntime()

    monkeypatch.setitem(sys.modules, "boto3", SimpleNamespace(Session=FakeSession))
    monkeypatch.setenv("BEDROCK_REGION", "us-east-1")

    logger = SimpleNamespace(warning=lambda *_: None, error=lambda *_: None)
    client = BedrockClient("amazon.nova-pro-v1:0", logger=logger)

    chunks = []
    with pytest.raises(RuntimeError):
        for chunk in client.infer_stream(
            messages=[{"role": "user", "content": "hi"}],
            temperature=None,
            max_tokens=8,
            return_json=False,
            max_retries=5,
            retry_delay=0,
        ):
            chunks.append(chunk)

    assert chunks == ["half an "]
    assert len(attempts) == 1, "the stream was restarted after text had been sent"
