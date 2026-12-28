"""``status`` on an answer that worked, for the tools that built one without it.

``docs/guide/coding_api.rst`` tells a caller to read ``status``. A failure
carries it on every tool since #1498. A success did not always: measured over
1,029 tools called with their own ``test_examples``, 415 came back as a dict
with no ``status`` key at all -- a correct, useful answer that a caller checking
``result.get("status") == "success"`` reads as not a success, and that sits
beside the same tool's own ``{"status": "error", ...}`` failures.

This is applied by a tool at its own return, not by the engine: the engine
cannot tell a payload dict from an answer dict, and the rule would change the
shape of every tool's answer at once. The tools that call it are listed in the
pull request that added this module.

A bare list is a legitimate answer shape and is left alone.
"""

from typing import Any, Dict

__all__ = ["with_success_status"]


def with_success_status(answer: Any) -> Any:
    """The answer with ``status: "success"``, when it is a success without one.

    Args:
        answer: What the tool is about to return.

    Returns:
        Any: The answer itself unless it is a dict that reports neither a
        ``status`` nor a failure. Anything that is not a dict -- a list, a
        string, ``None`` -- is returned unchanged.
    """
    if not isinstance(answer, dict):
        return answer
    if answer.get("status") is not None:
        return answer
    # ``{"success": False}`` and ``{"error": ...}`` are failures; utils.with_failure_status
    # gives the second one its status and must not be contradicted here.
    if answer.get("success") is False or answer.get("error"):
        return answer
    out: Dict[str, Any] = {**answer, "status": "success"}
    return out
