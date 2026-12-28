"""``status`` on an answer that worked, for the tools that built one without it.

``docs/guide/coding_api.rst`` tells a caller to read ``status``. A failure
carries it on every tool since #1498. A success did not always: measured over
1,029 tools called with their own ``test_examples``, 415 came back as a dict
with no ``status`` key at all -- a correct, useful answer that a caller checking
``result.get("status") == "success"`` reads as not a success, and that sits
beside the same tool's own ``{"status": "error", ...}`` failures.

Each repaired tool calls this at its own return. It is deliberately not a rule
in the engine: the engine cannot tell a payload dict from an answer dict, and
one rule there would change the shape of every tool's answer at once.

Two things it will not do, because either would make the key a lie:

* It never replaces a ``status`` that is already there. A service's own status
  -- a trial's ``"Recruiting"``, a job's ``"COMPLETED"``, a cold model's
  ``"loading"`` -- stays exactly as the tool put it.
* It never calls a failure, or an answer that holds one, a success. A
  ``{"error": ...}``, a non-empty ``errors``, a ``failed`` count or
  ``success: False`` at the top level is left to ``utils.with_failure_status``;
  and an envelope whose own entries are other tools' answers is left alone when
  any of those answers reports a failure, because a pipeline with a failed step
  is not a success and this module does not invent a third word for it.

A bare list is a legitimate answer shape and is left alone.
"""

from typing import Any, Dict

__all__ = ["with_success_status"]


def _reports_a_failure(value: Any) -> bool:
    """Whether a dict says, in any of the shapes tools use, that it failed."""
    if not isinstance(value, dict):
        return False
    if value.get("status") == "error" or value.get("success") is False:
        return True
    if value.get("error"):
        return True
    errors = value.get("errors")
    if isinstance(errors, (list, tuple, dict)) and len(errors) > 0:
        return True
    return bool(value.get("failed"))


def with_success_status(answer: Any) -> Any:
    """The answer with ``status: "success"``, when it is a success without one.

    Args:
        answer: What the tool is about to return.

    Returns:
        Any: The answer itself unless it is a dict that reports no ``status``,
        no failure of its own, and holds no failed answer of another tool.
        Anything that is not a dict -- a list, a string, ``None`` -- is
        returned unchanged.
    """
    if not isinstance(answer, dict):
        return answer
    if answer.get("status") is not None:
        return answer
    if _reports_a_failure(answer):
        return answer
    # One level down, not deeper: a composed answer holds each step's answer as
    # one of its own entries, while a drug label's own text fields are data and
    # a field there named "error" or "failed" says nothing about the call.
    for value in answer.values():
        if _reports_a_failure(value):
            return answer
        if isinstance(value, (list, tuple)) and any(
            _reports_a_failure(item) for item in value
        ):
            return answer
    out: Dict[str, Any] = {**answer, "status": "success"}
    return out
