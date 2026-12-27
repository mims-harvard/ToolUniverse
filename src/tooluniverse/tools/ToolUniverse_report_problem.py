"""
ToolUniverse_report_problem

Turn a tool or skill problem -- a failure, a wrong result, or a suggestion to improve one -- into...
"""

from typing import Any, Optional, Callable
from ._shared_client import get_shared_client


def ToolUniverse_report_problem(
    tool_name: Optional[str] = None,
    skill_name: Optional[str] = None,
    failure: Optional[dict[str, Any]] = None,
    arguments: Optional[dict[str, Any]] = None,
    what_went_wrong: Optional[str] = None,
    expected: Optional[str] = None,
    kind: Optional[str] = "tool_failure",
    prefill_url: Optional[bool] = False,
    *,
    stream_callback: Optional[Callable[[str], None]] = None,
    use_cache: bool = False,
    validate: bool = True,
) -> dict[str, Any]:
    """
    Turn a tool or skill problem -- a failure, a wrong result, or a suggestion to improve one -- into...

    Parameters
    ----------
    tool_name : str
        The tool that misbehaved, e.g. 'UniProt_get_entry_by_accession'. Give this or...
    skill_name : str
        The skill the feedback is about, e.g. 'tooluniverse:literature-sweep', when t...
    failure : dict[str, Any]
        The result the tool returned, passed through unchanged. This is what the verd...
    arguments : dict[str, Any]
        The arguments the tool was called with, so the failure can be reproduced.
    what_went_wrong : str
        One or two sentences in your own words. Say what you asked for and what made ...
    expected : str
        What the tool's own description led you to expect instead.
    kind : str
        'tool_failure' (it errored), 'wrong_result' (it succeeded and the answer is w...
    prefill_url : bool
        Also return a GitHub issue link with the report already filled in. Off by def...
    stream_callback : Callable, optional
        Callback for streaming output
    use_cache : bool, default False
        Enable caching
    validate : bool, default True
        Validate parameters

    Returns
    -------
    dict[str, Any]
    """
    # Handle mutable defaults to avoid B006 linting error

    # Strip None values so optional parameters don't trigger schema validation errors
    _args = {
        k: v
        for k, v in {
            "tool_name": tool_name,
            "skill_name": skill_name,
            "failure": failure,
            "arguments": arguments,
            "what_went_wrong": what_went_wrong,
            "expected": expected,
            "kind": kind,
            "prefill_url": prefill_url,
        }.items()
        if v is not None
    }
    return get_shared_client().run_one_function(
        {
            "name": "ToolUniverse_report_problem",
            "arguments": _args,
        },
        stream_callback=stream_callback,
        use_cache=use_cache,
        validate=validate,
    )


__all__ = ["ToolUniverse_report_problem"]
