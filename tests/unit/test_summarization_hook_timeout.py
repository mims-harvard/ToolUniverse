"""The summarising hook gives the original text back when its limit is reached."""

import subprocess
import sys
import textwrap
import threading
import time

import pytest

from tooluniverse.output_hook import SummarizationHook

pytestmark = pytest.mark.unit

COMPOSER = "OutputSummarizationComposer"
TEXT = "x" * 6000


class FakeToolUniverse:
    all_tool_dict = {}
    callable_functions = {COMPOSER: object()}

    def __init__(self, summarise):
        self.run_one_function = summarise


def make_hook(summarise, limit=1):
    return SummarizationHook(
        {"name": "s", "hook_config": {"composer_timeout_sec": limit}},
        FakeToolUniverse(summarise),
    )


@pytest.fixture
def warnings_logged(monkeypatch):
    seen = []
    monkeypatch.setattr(
        "tooluniverse.output_hook._logger.warning",
        lambda message, *args: seen.append(message % args),
    )
    return seen


def test_original_text_comes_back_at_the_limit(warnings_logged):
    release, finished = threading.Event(), threading.Event()

    def slow(call):
        release.wait(20)
        finished.set()
        return {"success": True, "summary": "late"}

    try:
        start = time.monotonic()
        assert make_hook(slow).process(TEXT, "t", {}, {}) == TEXT
        waited = time.monotonic() - start
        assert not finished.is_set(), "the hook waited for the summary to finish"
        assert 0.9 < waited < 15
        assert warnings_logged == ["Composer execution failed/timeout: "]
    finally:
        release.set()


def test_abandoned_summary_does_not_keep_the_process_alive():
    script = textwrap.dedent(
        """
        import time
        from tooluniverse.output_hook import SummarizationHook

        class TU:
            all_tool_dict = {}
            callable_functions = {"OutputSummarizationComposer": 1}
            def run_one_function(self, call):
                time.sleep(600)

        hook = SummarizationHook({"hook_config": {"composer_timeout_sec": 1}}, TU())
        print(len(hook.process("x" * 6000, "t", {}, {})))
        """
    )
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, timeout=120
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.split()[-1] == "6000"


def test_summary_in_time_is_returned_and_the_call_is_unchanged():
    calls = []

    def quick(call):
        calls.append(call)
        return {"success": True, "summary": "short"}

    assert make_hook(quick, 30).process(TEXT, "t", {}, {}) == "short"
    assert [c["name"] for c in calls] == [COMPOSER]
    assert calls[0]["arguments"]["tool_output"] == TEXT


def test_an_error_keeps_its_message(warnings_logged):
    def broken(call):
        raise ValueError("model refused")

    assert make_hook(broken, 30).process(TEXT, "t", {}, {}) == TEXT
    assert warnings_logged == ["Composer execution failed/timeout: model refused"]


def test_a_system_exit_still_reaches_the_caller():
    def leave(call):
        raise SystemExit(5)

    with pytest.raises(SystemExit) as raised:
        make_hook(leave, 30).process(TEXT, "t", {}, {})
    assert raised.value.code == 5
