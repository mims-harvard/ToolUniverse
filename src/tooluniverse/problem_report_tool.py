"""The tool an agent reaches for when a tool looks broken.

It assembles a report and hands back a link. It does not send anything, and it
has no network access at all: an agent that files issues by itself turns an
issue tracker into a log, and nobody reads a log. The person decides.

It is also useful when the answer is "do not report this". Most failures are an
upstream outage, a wall, a rate limit, a missing key or a bad argument, and for
those it names the cause and what to do instead. That is the common case, and
getting it right is what keeps the reportable minority visible.
"""

from __future__ import annotations

from typing import Any, Dict

from tooluniverse.base_tool import BaseTool
from tooluniverse.problem_report import (
    KINDS,
    REPO_URL,
    build_report,
    issue_url,
    render_markdown,
)
from tooluniverse.tool_registry import register_tool

_NEXT_STEP = {
    "upstream": (
        "This is the service, not ToolUniverse. Nothing here will fix it. Retry "
        "later, or use another source for the same fact. Report it only if the "
        "tool's own description still claims the service works."
    ),
    "configuration": (
        "This installation is missing a credential. Run the setup-keys skill or "
        "`tu status` to see which keys the loaded tools want, and where to put "
        "them. No issue needed."
    ),
    "caller": (
        "The arguments were rejected before anything went out. Read the tool's "
        "own parameter description (`tu info <tool>`) and call it again. Report "
        "it only if the description told you to pass exactly what was refused "
        "-- then the defect is the description."
    ),
    "tooluniverse": (
        "This looks like a defect in ToolUniverse itself. Give the person the "
        "`report_url` below and let them review and send it. Do not open it "
        "yourself."
    ),
    "unknown": (
        "The cause could not be placed. If the tool's description promised what "
        "you asked for and you can repeat the failure, say so in "
        "`what_went_wrong` and call this again -- a described, repeatable "
        "failure is worth a person's attention even when the cause is unclear."
    ),
}


@register_tool(
    "ProblemReportTool",
    config={
        "name": "ToolUniverse_report_problem",
        "type": "ProblemReportTool",
        "category": "special_tools",
        "description": (
            "Turn a tool failure or a wrong result into a report a ToolUniverse "
            "maintainer can act on, and say first whether it is worth reporting "
            "at all. Pass the name of the tool that misbehaved and, when you "
            "have it, the exact result it returned and the arguments you called "
            "it with. Returns a verdict (is this ToolUniverse's defect, the "
            "service's, a missing API key, or your arguments?), what to do about "
            "it, and -- only when the defect looks like ToolUniverse's -- a "
            "prefilled GitHub issue link plus the issue body. "
            "IT SENDS NOTHING: give the link to the person so they can review "
            "the report and decide. Credentials, email addresses and home "
            "directories are masked before the report is assembled, and the "
            "count of masked values is returned. Offline, no API key, no "
            "network access."
        ),
        "parameter": {
            "type": "object",
            "properties": {
                "tool_name": {
                    "type": "string",
                    "description": "The tool that misbehaved, e.g. 'UniProt_get_entry_by_accession'.",
                },
                "failure": {
                    "type": "object",
                    "description": (
                        "The result the tool returned, passed through unchanged. "
                        "This is what the verdict is computed from, so pass it "
                        "whenever you have it rather than retyping the message."
                    ),
                },
                "arguments": {
                    "type": "object",
                    "description": "The arguments the tool was called with, so the failure can be reproduced.",
                },
                "what_went_wrong": {
                    "type": "string",
                    "description": (
                        "One or two sentences in your own words. Say what you "
                        "asked for and what made the answer wrong -- especially "
                        "for a result that came back as a success but is wrong, "
                        "which nothing here can detect on its own."
                    ),
                },
                "expected": {
                    "type": "string",
                    "description": "What the tool's own description led you to expect instead.",
                },
                "kind": {
                    "type": "string",
                    "description": (
                        "'tool_failure' (it errored), 'wrong_result' (it "
                        "succeeded and the answer is wrong), "
                        "'declaration_mismatch' (the reply does not match the "
                        "declared return_schema), 'documentation' (the "
                        "description or an example is wrong), or 'other'."
                    ),
                    "enum": list(KINDS),
                    "default": "tool_failure",
                },
            },
            "required": ["tool_name"],
        },
        "return_schema": {
            "type": "object",
            "properties": {
                "status": {"type": "string", "enum": ["success", "error"]},
                "error": {"type": "string"},
                "data": {
                    "type": "object",
                    "properties": {
                        "verdict": {
                            "type": "string",
                            "enum": [
                                "tooluniverse",
                                "upstream",
                                "caller",
                                "configuration",
                                "unknown",
                            ],
                            "description": "Whose defect this looks like.",
                        },
                        "why": {
                            "type": "string",
                            "description": "The evidence the verdict was read from.",
                        },
                        "worth_reporting": {
                            "type": "boolean",
                            "description": "True only when the defect looks like ToolUniverse's own.",
                        },
                        "next_step": {
                            "type": "string",
                            "description": "What to do about it, which is usually not 'file an issue'.",
                        },
                        "report_url": {
                            "type": ["string", "null"],
                            "description": (
                                "A prefilled GitHub issue form for a person to "
                                "review and send, or null when the failure is "
                                "not ToolUniverse's to fix. Nothing is sent."
                            ),
                        },
                        "report_body": {
                            "type": ["string", "null"],
                            "description": "The issue body as markdown, redacted; null when there is nothing to report.",
                        },
                        "fingerprint": {
                            "type": "string",
                            "description": (
                                "A short stable id for this failure shape. Two "
                                "callers hitting one defect get the same "
                                "fingerprint, so a maintainer can tell a repeat "
                                "from a new report."
                            ),
                        },
                        "redactions": {
                            "type": "integer",
                            "description": "How many values were masked while assembling the report.",
                        },
                        "report": {
                            "type": "object",
                            "description": (
                                "The full structured report. Channel-agnostic "
                                "and versioned by 'schema_version'."
                            ),
                        },
                    },
                    "required": [
                        "verdict",
                        "why",
                        "worth_reporting",
                        "next_step",
                        "fingerprint",
                        "redactions",
                    ],
                },
            },
            "required": ["status"],
        },
    },
)
class ProblemReportTool(BaseTool):
    """Classify a failure, assemble a redacted report, return a link. Sends nothing."""

    def run(self, arguments: Dict[str, Any] | None = None) -> Dict[str, Any]:
        arguments = arguments or {}
        tool_name = arguments.get("tool_name")
        if not isinstance(tool_name, str) or not tool_name.strip():
            return {
                "status": "error",
                "error": (
                    "tool_name is required: name the tool that misbehaved, e.g. "
                    "'UniProt_get_entry_by_accession'."
                ),
            }

        failure = arguments.get("failure")
        what = arguments.get("what_went_wrong") or ""
        kind = arguments.get("kind") or "tool_failure"

        report = build_report(
            tool=tool_name.strip(),
            failure=failure,
            arguments=arguments.get("arguments"),
            what_went_wrong=what,
            expected=arguments.get("expected") or "",
            kind=kind,
        )
        verdict = report["classification"]["verdict"]
        worth = bool(report["classification"]["worth_reporting"])

        # A described, repeatable complaint is worth a person's attention even
        # when the classifier cannot place the cause -- and a wrong *successful*
        # answer leaves no error text at all, so nothing could ever place it.
        # The caller's own words are the only evidence in that case, so they are
        # what promotes it.
        if (
            not worth
            and what.strip()
            and kind
            in {
                "wrong_result",
                "declaration_mismatch",
                "documentation",
            }
        ):
            worth = True
            report["classification"]["why"] = (
                f"{report['classification']['why']}; promoted because the caller "
                f"described a {kind.replace('_', ' ')} in their own words"
            )

        body = render_markdown(report) if worth else None
        url = issue_url(report, body=body) if worth else None

        return {
            "status": "success",
            "data": {
                "verdict": verdict,
                "why": report["classification"]["why"],
                "worth_reporting": worth,
                "next_step": _NEXT_STEP.get(verdict, _NEXT_STEP["unknown"]),
                "report_url": url,
                "report_body": body,
                "fingerprint": report["fingerprint"],
                "redactions": report["redactions"],
                "report": report,
                "repository": REPO_URL,
                "sent": False,
            },
        }
