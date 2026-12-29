"""Turn a tool failure, or feedback about a tool or skill, into a report a maintainer can act on.

Three things live here, and they are deliberately separate:

**Classification.** Most failures are not defects in this repository's code.
Across the weekly health sweep the `failed` column is almost entirely
runner-IP blocks, anti-bot walls, rate limits and upstream outages. So
`classify()` names the cause accurately -- a service outage, a missing
credential, an ambiguous description, or our own code -- rather than echoing
whatever the service advised: ClinicalTrials.gov answers a request whose enum
the *caller* misspelled with "Retry the request / Check service status /
Report issue if persistent", advice that is actively wrong, and `ctg_tool`
carries a comment saying so. The verdict then serves as a triage label, not a
gate: a report is offered for every cause a maintainer can act on -- an outage
they may want to delist or wrap in a fallback, a description they need to
disambiguate -- and withheld only for a missing local credential, which is the
caller's own setup and nothing a maintainer can fix.

**Redaction.** A useful report carries the call that failed, and a call can carry
a credential, a home directory with a username in it, or an email address. Every
value in `os.environ` at least eight characters long is masked wherever it
appears in the report, which catches a secret this module has never heard of.
Redaction runs over the assembled report, not over the pieces, so a value that
reaches it by a path nobody anticipated is still masked.

**A channel-agnostic report.** `build_report()` returns one structure with a
`schema_version`. `prefilled_issue_url()` renders it into a GitHub issue form;
a future receiving endpoint would post the same dict. Neither is the source of
truth about what a report contains.

No function here opens a network connection. But "it sends nothing" is a claim about this
code, not about a link this code hands out, and those are not the same thing: a
prefilled form carries its fields in the query string, so GitHub receives the
whole report the instant the link is opened -- before anyone presses Submit, and
whether or not they then close the tab. So `issue_url()`, the default, is the
*blank* form and carries nothing at all; `prefilled_issue_url()` is a separate
function whose name says what opening it costs, and the body is returned
alongside for a person to read first, in the terminal, where reading it sends
nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import sys
from typing import Any, Dict, Iterable, List, Tuple
from urllib.parse import urlencode

__all__ = [
    "ISSUE_FORM",
    "REPO_URL",
    "SCHEMA_VERSION",
    "VERDICTS",
    "build_report",
    "classify",
    "fingerprint",
    "issue_url",
    "prefilled_issue_url",
    "redact",
    "render_markdown",
]

SCHEMA_VERSION = 1
REPO_URL = "https://github.com/mims-harvard/ToolUniverse"
ISSUE_FORM = "tool-failure.yml"

# A GitHub prefill is a URL, and a URL that is too long is rejected or
# silently truncated by a browser. Measured against GitHub's own forms, well
# under 8 KiB is safe; the body is cut to fit and says that it was cut.
_URL_BUDGET = 6000

VERDICT_OURS = "tooluniverse"
VERDICT_UPSTREAM = "upstream"
VERDICT_CALLER = "caller"
VERDICT_CONFIG = "configuration"
VERDICT_UNKNOWN = "unknown"

VERDICTS = (
    VERDICT_OURS,
    VERDICT_UPSTREAM,
    VERDICT_CALLER,
    VERDICT_CONFIG,
    VERDICT_UNKNOWN,
)

# ---------------------------------------------------------------------------
# Classification
#
# Order matters: the first family that matches wins, so the narrow and
# unambiguous signals come before the broad ones. Each pattern below was taken
# from a failure actually observed in this repository or its health sweep, not
# invented.
# ---------------------------------------------------------------------------

# A STATEMENT that a credential is missing or refused -- never the mere
# appearance of the word. An `api_key=` in a request URL says the tool sent a
# key, not that one is missing, and keying on the bare word filed a measured
# schema mismatch on OpenAlex as a configuration problem, which would have
# stopped it ever being reported.
_MISSING = (
    r"missing|not set|unset|not found|not configured|absent|no\b|without|"
    r"required|requires?|needs?|rejected|invalid|expired|denied"
)
_CONFIG_PATTERNS = (
    (
        rf"(?:{_MISSING})[^\n]{{0,40}}\b(api[ _-]?key|apikey|credential|token|secret)\b",
        "the call needs a credential that is not configured",
    ),
    (
        rf"\b(api[ _-]?key|apikey|credential|token|secret)\b[^\n]{{0,40}}(?:{_MISSING})",
        "the call needs a credential that is not configured",
    ),
    (
        r"\b[A-Z][A-Z0-9_]*_(?:API_)?KEY\b[^\n]{0,30}(?:not set|not found|missing|unset)",
        "an API-key environment variable is not set",
    ),
    (
        r"requires? (a )?(registered )?(api )?(account|credential|token|login)",
        "the route requires an account this installation does not have",
    ),
    (r"\b401\b|\bunauthorized\b", "the service refused the credential offered"),
)

# What only our own argument check says, so nothing upstream can produce it and
# nothing went out. Checked before every other family, the way
# ``_OURS_DEFINITIVE`` is: "'token' is a required property" was placed as a
# missing credential for the three ReactomeAnalysis tools, whose required
# parameter happens to be called `token` -- an analysis-session id, not a key --
# and sent the caller to configure a credential Reactome does not have.
_CALLER_DEFINITIVE = (
    (
        r"is a required property",
        "a required parameter was not supplied",
    ),
    (
        r"parameter validation failed|unrecognized parameter",
        "the arguments were rejected before any call went out",
    ),
)

_CALLER_PATTERNS = (
    (r"missing required parameter", "a required parameter was not supplied"),
    # The two shapes the framework itself produces for a missing argument:
    # `evaluate_function_call` says the first, jsonschema says the second, and
    # since #912 the first fires for the 2193 tools that declare `required` at
    # the top level. Measured against BiGG_get_model called with no arguments.
    (
        r"is a required property|required property\b",
        "a required parameter was not supplied",
    ),
    (
        r"parameter validation failed",
        "the arguments were rejected before any call went out",
    ),
    # The other half of what base_tool.validate_parameters emits. A name the
    # tool does not declare is the single commonest way a call is refused --
    # `ChEMBL_search_drugs {"drug_name": ...}` is answered with
    # "Unrecognized parameter(s): 'drug_name'. This tool accepts: query, ..."
    # -- and with no rule for it the verdict stayed `unknown`, which withholds
    # the report body. That is exactly backwards: a caller who used the name
    # the description led them to means the description is ours to fix. The
    # same wording covers the warning `execute_tool` attaches to a *successful*
    # answer whose filter was never applied.
    (
        r"unrecognized parameter|unknown parameter|does not declare the input",
        "the tool does not declare an argument that was passed",
    ),
    (
        r"unknown (operation|topic|mode|action)",
        "the operation name is not one the tool offers",
    ),
    (
        r"must be one of|choose one of|valid values are|allowed values",
        "an argument is outside the values the tool accepts",
    ),
    (
        r"invalid (value|argument|parameter|input)",
        "an argument was rejected before any call went out",
    ),
    (
        r"no (such|valid) (gene|accession|identifier|id)\b",
        "the identifier supplied does not resolve",
    ),
    (
        r"provide (either|one of|at least)",
        "the argument combination is not one the tool accepts",
    ),
)

# What the service demonstrably DID. These are checked before everything
# else, because a message may also *mention* a remedy ("retry later or
# configure an API key") and the remedy is not the cause: an OpenAlex 429 that
# suggests a key is a rate limit, not a missing credential.
_UPSTREAM_HARD = (
    (
        r"sgcaptcha|just a moment|anubis|cloudflare|security check|captcha",
        "an anti-bot wall answered instead of the API",
    ),
    (r"\b429\b|rate ?limit|too many requests", "the service rate-limited this host"),
    (
        r"\b(500|502|503|504)\b|bad gateway|service unavailable|gateway time",
        "the service returned a server-side error",
    ),
    (r"timed out|timeout|read timed out", "the service did not answer in time"),
    (
        r"connection (error|refused|reset|aborted)|failed to establish",
        "the connection to the service failed",
    ),
    (
        r"certificate verify failed|ssl: |sslerror|expired certificate",
        "the service's TLS certificate could not be verified",
    ),
    (
        r"temporarily unavailable|under maintenance",
        "the service says it is unavailable",
    ),
)

# Weaker upstream evidence, checked AFTER the credential and argument families:
# a 403 is how several services spell "you have no key", and "unreachable" is a
# phrase our own wrappers use for a wall they have already named.
_UPSTREAM_SOFT = (
    (r"\b403\b|forbidden", "the service refused this host"),
    (r"\bunreachable\b", "the tool reported the service unreachable"),
)

# Evidence that the defect is in this repository.
_OURS_PATTERNS = (
    (
        r"\b(KeyError|AttributeError|IndexError|UnboundLocalError|TypeError)\b",
        "the tool raised a Python error that escaped its own handling",
    ),
    (
        r"\bTraceback \(most recent call last\)",
        "the tool raised an exception that escaped its own handling",
    ),
    # HTTP-shaped evidence only. A bare "not found" is how most services say
    # an identifier does not exist, which is the caller's query, not a defect.
    (
        r"(?:http[^\n]{0,12}|status[ _]?code[^\n]{0,8}|\s)\b(404|410)\b"
        r"|\b(404|410)\s*(not found|gone|client error)",
        "the address the tool calls answered 404/410, so the wrapper may point at a retired route",
    ),
    (
        r"web page \(html\) instead of json|returned html instead of json",
        "the route the tool calls now serves a web page, not the API it expects",
    ),
    (
        r"no handler|not implemented|unsupported operation",
        "the tool declares something it does not implement",
    ),
    (
        r"expecting value: line 1 column 1|not a gzipped file|json(decode)?error",
        "the tool could not parse what the service returned and did not say what arrived",
    ),
)


# Evidence that NOTHING upstream can produce. "Schema Mismatch" is emitted by
# our own validator against our own declared `return_schema`: whatever the
# service sent, a reply that fails the schema the tool ships is this
# repository's defect, so this is checked before any other family.
#
# A leaked traceback is deliberately NOT here. It is also always our defect --
# a tool's run() must return an error, never raise -- but during an upstream
# outage it would invite an issue per blip, so it stays in the family below
# where a wall or a timeout outranks it.
_OURS_DEFINITIVE = (
    (
        r"schema mismatch|does not match .*return_schema|failed validation against",
        "the reply failed the return_schema the tool itself ships",
    ),
)


# Keys whose value is the tool's own declaration rather than anything that
# happened. A ToolValidationError echoes the whole parameter schema back under
# ``error_details.details.schema``, and the tables below were matching inside
# it: a ``"maximum": 500`` was read as "the service returned a server-side
# error" and a parameter described as "No API key required" as a missing
# credential. Measured over the shipped catalogue, 143 of the 2111 tools that
# declare a required parameter answered "you forgot an argument" with the
# verdict of an outage or a missing key -- FAERS_count_reactions_by_drug_event
# among them, which needs no key at all.
_DECLARATION_KEYS = frozenset(
    {
        "schema",
        "parameter",
        "parameters",
        "properties",
        "return_schema",
        "test_examples",
        "valid_parameters",
    }
)


def _without_declarations(node: Any) -> Any:
    """``node`` with every echoed declaration left out."""
    if isinstance(node, dict):
        return {
            key: _without_declarations(value)
            for key, value in node.items()
            if key not in _DECLARATION_KEYS
        }
    if isinstance(node, list):
        return [_without_declarations(item) for item in node]
    return node


def _succeeded(failure: Any) -> bool:
    """True when the payload says, at its own top level, that the call worked.

    Same three guards as ``answer_status.with_success_status``: a ``status`` of
    success, no top-level ``error`` and no ``success: False``.
    """
    if not isinstance(failure, dict):
        return False
    status = failure.get("status")
    if not isinstance(status, str) or status.strip().lower() not in {"success", "ok"}:
        return False
    return not failure.get("error") and failure.get("success") is not False


def _text_of(failure: Any) -> str:
    """The text in a failure payload that says what happened, flattened.

    What the tool *declared* is left out, and so is the data of an answer that
    reports itself a success: an answer's own rows are not evidence of a cause.
    ``grep_tools`` returning a tool whose description mentions a Cloudflare
    challenge, or any record carrying the number 500, was classified as an
    outage -- on a report whose whole point was that a *successful* answer is
    wrong. The caller's own words are the only evidence there, which is what
    ``ProblemReportTool`` already promotes an unplaced wrong_result on.
    A success's own ``warnings`` are kept: those are ToolUniverse speaking
    about the call, not data.
    """
    if failure is None:
        return ""
    if isinstance(failure, str):
        return failure
    if _succeeded(failure):
        failure = {
            key: failure[key] for key in ("warning", "warnings") if key in failure
        }
        if not failure:
            return ""
    try:
        return json.dumps(_without_declarations(failure), default=str)
    except (TypeError, ValueError):
        return str(failure)


def _first_match(text: str, table: Iterable[Tuple[str, str]]) -> str | None:
    for pattern, why in table:
        if re.search(pattern, text, re.IGNORECASE):
            return why
    return None


def classify(failure: Any, *, tool_name: str | None = None) -> Dict[str, Any]:
    """Say whose defect a failure looks like, and whether to report it here.

    Returns ``{"verdict", "why", "worth_reporting"}``. The verdict is a triage
    label a maintainer reads -- a service outage, a missing credential, an
    ambiguous description, or our own code -- and every placed cause is worth
    reporting except a missing local credential (``configuration``), which only
    this installation can fix. The default stays ``unknown`` with
    ``worth_reporting`` false: a failure this function cannot place -- a bare
    "not found" for an identifier nobody has is the common one -- is not
    evidence of anything, and inviting a report for it is how an issue tracker
    fills with other people's typing.
    """
    text = _text_of(failure)
    if not text.strip():
        return {
            "verdict": VERDICT_UNKNOWN,
            "why": "there is nothing in the failure to classify",
            "worth_reporting": False,
        }

    # Order: what the service did, then whose input is at fault, then the
    # weaker upstream signals, and only then the evidence that the defect is
    # ours. Each step rules out a cause the next step would otherwise claim.
    why = _first_match(text, _OURS_DEFINITIVE)
    if why:
        return {"verdict": VERDICT_OURS, "why": why, "worth_reporting": True}

    why = _first_match(text, _CALLER_DEFINITIVE)
    if why:
        return {"verdict": VERDICT_CALLER, "why": why, "worth_reporting": True}

    for table, verdict in (
        (_UPSTREAM_HARD, VERDICT_UPSTREAM),
        (_CONFIG_PATTERNS, VERDICT_CONFIG),
        (_CALLER_PATTERNS, VERDICT_CALLER),
        (_UPSTREAM_SOFT, VERDICT_UPSTREAM),
    ):
        why = _first_match(text, table)
        if why:
            # The verdict is a triage label, not a gate. A maintainer wants to
            # know a tool is failing even when the cause is not our code: a
            # service that is down may need delisting or a fallback, and
            # arguments refused after the caller followed the tool's own
            # description mean that description is ambiguous -- our defect to
            # fix. The one cause still withheld is a missing local credential:
            # that is this installation's setup, nothing a maintainer can act
            # on.
            return {
                "verdict": verdict,
                "why": why,
                "worth_reporting": verdict != VERDICT_CONFIG,
            }

    why = _first_match(text, _OURS_PATTERNS)
    if why:
        return {"verdict": VERDICT_OURS, "why": why, "worth_reporting": True}

    return {
        "verdict": VERDICT_UNKNOWN,
        "why": "the failure does not match a known cause",
        "worth_reporting": False,
    }


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------

_EMAIL = re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b")
_BEARER = re.compile(
    r"(?i)\b(bearer|token|api[_-]?key|apikey|secret|password)\b\s*[:=]\s*\S+"
)
_QUERY_SECRET = re.compile(
    r"(?i)([?&](?:api_?key|key|token|access_token|secret)=)[^&\s\"']+"
)
# A long unbroken run of credential-shaped characters. Deliberately not applied
# to ordinary words: it needs both a length floor and a digit, so "transcription"
# and an accession like "ENSG00000133703" (too short) are left alone.
_TOKENISH = re.compile(
    r"\b(?=[A-Za-z0-9_\-]{28,})(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{28,}\b"
)


def _environment_secrets() -> List[str]:
    """Values from the environment worth masking on sight.

    Anything at least eight characters long. This is the part that catches a
    credential this module has never been told about: if it is in the
    environment and it appears in the report, it is masked.
    """
    out = []
    for name, value in os.environ.items():
        if not isinstance(value, str) or len(value) < 8:
            continue
        # Paths and locale-ish settings are not secrets and masking them makes
        # a report unreadable.
        if name in {
            "PATH",
            "PYTHONPATH",
            "LD_LIBRARY_PATH",
            "HOME",
            "PWD",
            "OLDPWD",
            "SHELL",
            "TERM",
            "LANG",
            "LC_ALL",
            "USER",
            "LOGNAME",
            "HOSTNAME",
            "TMPDIR",
            "SHLVL",
            "_",
        }:
            continue
        if os.sep in value and os.path.exists(value):
            continue
        out.append(value)
    # Longest first, so a value that contains another is masked whole.
    return sorted(set(out), key=len, reverse=True)


def redact(value: Any) -> Tuple[Any, int]:
    """Mask credentials, addresses and home paths anywhere inside ``value``.

    Returns the redacted copy and how many substitutions were made, so a caller
    can say "4 values redacted" instead of asking anyone to take it on trust.
    """
    count = 0
    secrets = _environment_secrets()
    home = os.path.expanduser("~")
    user = os.environ.get("USER") or os.environ.get("LOGNAME") or ""

    def scrub(text: str) -> str:
        nonlocal count
        for secret in secrets:
            if secret and secret in text:
                count += text.count(secret)
                text = text.replace(secret, "<redacted>")
        if home and home != "/" and home in text:
            count += text.count(home)
            text = text.replace(home, "~")
        if user and len(user) >= 3:
            # After the home replacement, a username can still appear in a
            # path that is not under this home.
            pattern = re.compile(r"(?<=/)" + re.escape(user) + r"(?=/|\b)")
            text, n = pattern.subn("<user>", text)
            count += n
        for pattern, replacement in (
            (_QUERY_SECRET, r"\1<redacted>"),
            (_BEARER, lambda m: f"{m.group(1)}=<redacted>"),
            (_EMAIL, "<redacted-email>"),
            (_TOKENISH, "<redacted>"),
        ):
            text, n = pattern.subn(replacement, text)
            count += n
        return text

    def walk(node: Any) -> Any:
        if isinstance(node, str):
            return scrub(node)
        if isinstance(node, dict):
            return {
                walk(k) if isinstance(k, str) else k: walk(v) for k, v in node.items()
            }
        if isinstance(node, (list, tuple)):
            return [walk(v) for v in node]
        return node

    return walk(value), count


# ---------------------------------------------------------------------------
# The report
# ---------------------------------------------------------------------------

KINDS = (
    "tool_failure",
    "wrong_result",
    "declaration_mismatch",
    "documentation",
    # Not a failure at all: the subject works, but a tool or a skill is awkward
    # to use, under-documented, or could be better. There is nothing to place
    # blame for, so classification is skipped for this kind.
    "suggestion",
    "other",
)


def _version() -> str:
    try:
        from tooluniverse import __version__

        return str(__version__)
    except Exception:
        return "unknown"


def _install_location() -> str:
    """Where the running package actually lives.

    Worth a line because `__version__` comes from installed metadata, and an
    editable install reports the version it was installed AT, not the version
    of the tree it is importing. A report that says 1.5.8 from a checkout at
    1.5.12 sends a maintainer looking for a bug that was fixed; the path makes
    that visible instead. Redaction turns a home directory into `~` later.
    """
    try:
        import tooluniverse

        path = os.path.dirname(os.path.abspath(tooluniverse.__file__ or ""))
    except Exception:
        return "unknown"
    if "site-packages" in path or "dist-packages" in path:
        return "installed"
    return path


def _environment() -> Dict[str, str]:
    """Facts a maintainer always has to ask for, and nothing else."""
    return {
        "tooluniverse": _version(),
        "python": platform.python_version(),
        "platform": f"{platform.system()} {platform.machine()}",
        "interpreter": os.path.basename(sys.executable or "python"),
        "running_from": _install_location(),
    }


def fingerprint(*, tool: str, verdict: str, why: str, error: str) -> str:
    """A stable short id for "this failure, again".

    Built from the tool, the verdict and the *shape* of the message rather than
    its text, so two callers hitting one defect with different identifiers and
    different numbers in the message land on the same fingerprint and can see
    it has already been reported.
    """
    shape = re.sub(r"\d+", "#", (error or "").lower())
    shape = re.sub(r"<redacted[^>]*>", "", shape)
    shape = re.sub(r"[^a-z#\s]+", " ", shape)
    shape = " ".join(shape.split()[:40])
    blob = "\x00".join((tool or "", verdict or "", why or "", shape))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def build_report(
    *,
    tool: str = "",
    skill: str = "",
    failure: Any = None,
    arguments: Any = None,
    what_went_wrong: str = "",
    expected: str = "",
    kind: str = "tool_failure",
) -> Dict[str, Any]:
    """Assemble the channel-agnostic report, redacted.

    The subject is a tool or a skill: pass ``tool`` or ``skill``. The same dict
    renders as a GitHub issue form today and would be the body of a POST to a
    receiving endpoint later; neither channel decides what a report contains.
    """
    if kind not in KINDS:
        kind = "other"
    subject_type = "skill" if skill else "tool"
    subject = (skill or tool or "").strip()
    if kind == "suggestion":
        # A suggestion is not a failure, so there is nothing to classify and no
        # blame to place: it is feedback on ToolUniverse's own tool or skill,
        # ours by construction, and worth passing on exactly when the person
        # actually described it in their own words.
        verdict = {
            "verdict": VERDICT_OURS,
            "why": f"a suggestion to improve a ToolUniverse {subject_type}",
            "worth_reporting": bool((what_went_wrong or "").strip()),
        }
    else:
        verdict = classify(failure, tool_name=subject)
    error = ""
    if isinstance(failure, dict):
        for key in ("error", "message", "detail"):
            value = failure.get(key)
            if isinstance(value, str) and value.strip():
                error = value.strip()
                break
        if not error:
            data = failure.get("data")
            if isinstance(data, dict) and isinstance(data.get("error"), str):
                error = data["error"].strip()
    elif isinstance(failure, str):
        error = failure.strip()

    report = {
        "schema_version": SCHEMA_VERSION,
        "kind": kind,
        "subject": subject,
        "subject_type": subject_type,
        "tool": tool or "",
        "classification": verdict,
        "what_went_wrong": (what_went_wrong or "").strip(),
        "expected": (expected or "").strip(),
        "call": {"arguments": arguments if arguments is not None else {}},
        "observed": {"error": error, "failure": failure},
        "environment": _environment(),
    }
    report, redactions = redact(report)
    report["redactions"] = redactions
    report["fingerprint"] = fingerprint(
        tool=report["subject"] or report["tool"],
        verdict=report["classification"]["verdict"],
        why=report["classification"]["why"],
        error=report["observed"]["error"],
    )
    return report


def _fenced(value: Any, limit: int) -> str:
    try:
        text = json.dumps(value, indent=2, default=str, ensure_ascii=False)
    except (TypeError, ValueError):
        text = str(value)
    if len(text) > limit:
        text = text[:limit] + f"\n... truncated at {limit} characters"
    return text


def render_markdown(report: Dict[str, Any], *, budget: int = 4000) -> str:
    """The report as the issue body a person will read before sending it."""
    c = report.get("classification") or {}
    env = report.get("environment") or {}
    subject = report.get("subject") or report.get("tool", "")
    subject_label = "Skill" if report.get("subject_type") == "skill" else "Tool"
    lines = [
        f"**{subject_label}:** `{subject}`",
        f"**ToolUniverse:** {env.get('tooluniverse', '?')}"
        f" | **Python:** {env.get('python', '?')}"
        f" | **Platform:** {env.get('platform', '?')}",
        f"**Classified as:** `{c.get('verdict', '?')}` — {c.get('why', '')}",
        f"**Fingerprint:** `{report.get('fingerprint', '')}`",
        "",
    ]
    if report.get("what_went_wrong"):
        lines += ["### What went wrong", report["what_went_wrong"], ""]
    if report.get("expected"):
        lines += ["### What was expected instead", report["expected"], ""]
    call_args = (report.get("call") or {}).get("arguments")
    lines += ["### The call", "```json"]
    lines.append(
        _fenced(call_args, budget // 4)
        if call_args
        else "// the arguments were not supplied with this report"
    )
    lines += ["```", "", "### What came back", "```json"]
    came_back = (report.get("observed") or {}).get("failure")
    lines.append(
        _fenced(came_back, budget // 2)
        if came_back is not None
        else "// the reply was not captured with this report"
    )
    lines += ["```", ""]
    note = (
        f"_Assembled by `ToolUniverse_report_problem`; {report.get('redactions', 0)} "
        "value(s) redacted (credentials, addresses, home paths). Review before sending._"
    )
    lines.append(note)
    return "\n".join(lines)


def issue_url() -> str:
    """The blank issue form. Carries nothing: opening it transmits nothing.

    This is the default link, and it is blank on purpose. The prefilled variant
    below puts the report in a query string, and a query string is sent the
    moment the link is opened -- see `prefilled_issue_url`.
    """
    return f"{REPO_URL}/issues/new?{urlencode({'template': ISSUE_FORM})}"


def prefilled_issue_url(report: Dict[str, Any], *, body: str | None = None) -> str:
    """A prefilled GitHub issue form. **Opening it sends the report.**

    The fields ride in the query string, so GitHub receives the whole body --
    the failing arguments included -- as soon as the link is opened, before
    anyone presses Submit, and closing the tab does not take it back. A link is
    also forwarded more freely than a document is: it looks like an address, not
    like content, so it travels into chats and tickets carrying the report with
    it.

    That is a real convenience and a real cost, so it is never the default.
    Callers ask for it by name, and the name is the warning.
    """
    c = report.get("classification") or {}
    # The caller's own sentence makes a better title than the classifier's
    # reason, and for a wrong-but-successful answer the classifier has no
    # reason to give: the reason there is only ever "promoted because the
    # caller described it".
    said = (report.get("what_went_wrong") or "").strip()
    headline = (
        said.split(". ")[0].rstrip(".")
        if said
        else (c.get("why") or "unexpected failure")
    )
    subject = report.get("subject") or report.get("tool") or "ToolUniverse"
    title = f"{subject}: {headline}"
    if len(title) > 120:
        title = title[:117] + "..."
    body = body if body is not None else render_markdown(report)
    base = f"{REPO_URL}/issues/new"
    fields = {
        "template": ISSUE_FORM,
        "title": title,
        "tool": report.get("subject") or report.get("tool") or "",
        "details": body,
    }
    url = f"{base}?{urlencode(fields)}"
    while len(url) > _URL_BUDGET and len(fields["details"]) > 400:
        keep = int(len(fields["details"]) * 0.8)
        fields["details"] = (
            fields["details"][:keep] + "\n\n_... truncated to fit the URL; "
            "paste the full report from the terminal._"
        )
        url = f"{base}?{urlencode(fields)}"
    return url
