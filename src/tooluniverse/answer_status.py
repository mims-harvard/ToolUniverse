"""``status`` on an answer that worked, for the tools that built one without it.

``docs/guide/coding_api.rst`` tells a caller to read ``status``. A failure
carries it on every tool since #1498. A success did not always: measured over
1,029 tools called with their own ``test_examples``, 415 came back as a dict
with no ``status`` key at all -- a correct, useful answer that a caller checking
``result.get("status") == "success"`` reads as not a success, and that sits
beside the same tool's own ``{"status": "error", ...}`` failures. 409 of those
415 call this; the six ``ComposeTool`` pipelines do not, because only a
composition's own script knows whether one of its steps failed.

Each repaired tool calls this at its own success return, and
``ToolUniverse.run_one_function`` and its async form apply it to every answer as
well, beside ``utils.with_failure_status``, so a tool added later cannot leave
it out. One reason to keep the rule shallow applies to this module just as
much as it applied to keeping it out of the engine:
**the engine cannot tell a payload dict from an answer dict, and this function
cannot tell data from a failure.** ``error``, ``errors``, ``failed`` and
``success`` are ordinary words in scientific data -- a measurement error, a QC
report's failed count, an experiment record's own ``success`` field -- so any
rule that reads them inside the payload would make the key appear and disappear
with the data. The same tool would answer with a status for one query and
without one for the next, and nothing in the caller's code would mark the day
it changed. So do not add a walk over the values here. A tool that knows part
of its answer failed says so itself, by building its own status or by not
calling this function.

The only guards are the three ways a dict says, at its own top level, that the
call did not succeed. They are there to catch a wrong call site, not to
classify data.

The test is whether a ``status`` key is present, not whether its value is
useful, so an empty ``{"status": ""}`` is kept and never becomes
``"success"``. Nobody has found a tool that returns one; the rule is written
this way because replacing a value a tool deliberately set is the worse
mistake, and a tool that finds itself answering an empty status should fix
that where it builds the answer.

A bare list is a legitimate answer shape and is left alone.
"""

from typing import Any, Dict

__all__ = ["with_success_status"]


def with_success_status(answer: Any) -> Any:
    """The answer with ``status: "success"``, when it is a success without one.

    Args:
        answer: What the tool is about to return, on the path it takes when the
            call succeeded.

    Returns:
        Any: The answer with ``status: "success"`` added, unless it already
        reports a status of any kind -- a trial's ``"Recruiting"``, a job's
        ``"COMPLETED"``, a cold model's ``"loading"``, all of which are left
        exactly as the tool set them -- or unless its own top level says the
        call failed. Anything that is not a dict -- a list, a string, ``None``
        -- is returned unchanged.
    """
    if not isinstance(answer, dict):
        return answer
    if answer.get("status") is not None:
        return answer
    # The tool's own failure envelope, at the top level only. `error` here is
    # the tool's message to the caller; an `error` further in is a number or a
    # note that belongs to the data.
    if answer.get("success") is False or answer.get("error"):
        return answer
    out: Dict[str, Any] = {**answer, "status": "success"}
    return out
