"""A failure report has to say whose defect it is, and usually it is not ours.

Measured 2026-11-29 against failures this repository actually produced, not
invented ones: MassBank's silent host, BiGG's expired certificate, ConoServer's
sgcaptcha wall, OpenAlex's shared-IP 429, EBI Job Dispatcher's 403, iPTMnet's
503, DBLP's Anubis check, PubMLST's 401, a keyless Gemini initialisation,
`evaluate_function_call`'s missing-parameter message, jsonschema's "is a
required property", ChEMBL's schema mismatch under a `fields` projection,
PomBase's single-page app and a retired search endpoint.

Two of these cases were wrong when first written, which is why they are pinned:

* **OpenAlex's 429 was classified `configuration`**, because its message
  suggests configuring a key and the credential patterns ran first. The remedy
  a message suggests is not its cause, so what the service demonstrably did is
  now read before anything else.
* **A schema mismatch on a tool that sends a key was also `configuration`**,
  because an `api_key=` in the request URL matched a bare `api[_-]?key`
  pattern. A key in a URL says one was sent, not that one is missing. The
  credential patterns now need a statement of absence or refusal, and
  "Schema Mismatch" — which only our own validator can emit — is read first.

The negative controls matter as much as the table: `test_a_caller_s_own_query`
holds the line that "not found" for an identifier nobody has is not a defect
here, and `test_nothing_is_ever_sent` holds the design: this code hands a
person a link and stops.

A third control was added after the first version shipped. "It sends nothing"
was true of this code and false of the link it handed out: a prefilled issue
form carries its fields in the query string, so GitHub received the whole
report -- the failing call's arguments with it -- the moment anyone opened the
link, before pressing Submit. The default link is now blank, the prefilled one
is opt-in, and `test_the_default_link_carries_no_part_of_the_report` freezes
`issue_url`'s *signature* rather than only its output: a function given nothing
returns nothing identifying for trivial reasons, so the parameter list is what
the test has to hold.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

from tooluniverse.problem_report import (
    ISSUE_FORM,
    SCHEMA_VERSION,
    build_report,
    classify,
    fingerprint,
    issue_url,
    prefilled_issue_url,
    redact,
    render_markdown,
)

pytestmark = pytest.mark.unit


def _as_failure(message: str) -> dict:
    return {"status": "error", "error": message}


# (expected verdict, the message as the tool actually produced it)
MEASURED = [
    (
        "upstream",
        "HTTPSConnectionPool(host='msbi.ipb-halle.de', port=443): Read timed out. "
        "(read timeout=30) (3 attempts over 92.5s)",
    ),
    (
        "upstream",
        "HTTPSConnectionPool(host='bigg.ucsd.edu', port=443): certificate verify "
        "failed: certificate has expired",
    ),
    (
        "upstream",
        "ConoServer is unreachable: an anti-bot wall answered (/.well-known/sgcaptcha).",
    ),
    (
        "upstream",
        "OpenAlex rate-limited this host: HTTP 429. Retry later or configure an API key.",
    ),
    ("upstream", "EBI Job Dispatcher returned HTTP 403 for the submission."),
    ("upstream", "iPTMnet API returned HTTP 503 Service Unavailable."),
    (
        "upstream",
        "DBLP is behind an Anubis browser check; no API response was received.",
    ),
    (
        "configuration",
        "PubMLST requires a registered API account for this route; request one at "
        "https://pubmlst.org/site-accounts",
    ),
    (
        "configuration",
        "Failed to initialize GEMINI model gemini-3.6-flash: GEMINI_API_KEY not found",
    ),
    ("configuration", "HTTP 401 Unauthorized: the OMIM key was rejected"),
    ("configuration", "OMIM_API_KEY not set"),
    ("caller", "Missing required parameters: ['motif_id']"),
    (
        "caller",
        "Parameter validation failed for 'root': 'model_id' is a required property",
    ),
    ("caller", "Unknown topic 'foo'. Choose one of: ['loading', 'running', 'all']"),
    ("caller", "filter_status must be one of ACTIVE_NOT_RECRUITING, COMPLETED"),
    (
        "tooluniverse",
        "Schema Mismatch: At $.data[0]: 'molecule_chembl_id' is a required property",
    ),
    ("tooluniverse", "KeyError: 'results'"),
    ("tooluniverse", "Traceback (most recent call last):\n  TypeError: bad operand"),
    ("tooluniverse", "PomBase returned its web page (HTML) instead of JSON"),
    (
        # The host is deliberately a placeholder: a guard added with #914
        # forbids the retired iDigBio search URL anywhere in the repository,
        # and the classification reads the `HTTP 404` shape, not the host.
        "tooluniverse",
        "search failed: HTTP 404 Not Found for https://example.invalid/v2/search/records",
    ),
]


@pytest.mark.parametrize(
    ("verdict", "message"),
    MEASURED,
    ids=[f"{v}-{i}" for i, (v, _) in enumerate(MEASURED)],
)
def test_each_measured_failure_is_placed_where_it_belongs(verdict, message):
    """Every row was taken from a real failure; the verdict decides who acts."""
    got = classify(_as_failure(message))
    assert got["verdict"] == verdict, (
        f"{message[:70]!r} was classified {got['verdict']!r} ({got['why']})"
    )
    # The verdict is a triage label, not a gate: every placed cause is worth a
    # maintainer's attention except a missing local credential, which only this
    # installation can fix.
    assert got["worth_reporting"] is (verdict != "configuration")
    assert got["why"], "a verdict with no stated evidence cannot be argued with"


@pytest.mark.parametrize(
    "message",
    [
        "No gene found for symbol 'ZZZZZ'.",
        "The study ES99999 was not found in EWAS Atlas.",
        "0 results",
        "",
    ],
)
def test_a_caller_s_own_query_is_not_a_defect_here(message):
    """A query for something nobody has is the commonest reason for a bare
    "not found", and inviting an issue for it is how a tracker fills with
    other people's typing. The 404 evidence is therefore HTTP-shaped only."""
    got = classify(_as_failure(message))
    assert got["worth_reporting"] is False, got
    assert got["verdict"] != "tooluniverse"


def test_the_remedy_a_message_suggests_is_not_its_cause():
    """OpenAlex's 429 names a key as a remedy. It is still a rate limit."""
    got = classify(_as_failure("HTTP 429. Retry later or configure an API key."))
    assert got["verdict"] == "upstream"


def test_a_key_in_a_url_does_not_make_a_schema_mismatch_a_key_problem():
    """Measured: an `api_key=` in the request URL used to win over the
    schema mismatch, so the one verdict worth reporting was suppressed."""
    report = build_report(
        tool="OpenAlex_search_works",
        failure={
            "status": "error",
            "error": "Schema Mismatch: At $.data[0].doi: None is not of type 'string'",
            "data": {"request": "https://api.openalex.org/works?api_key=abc123"},
        },
        arguments={"query": "crispr", "api_key": "abc123"},
    )
    assert report["classification"]["verdict"] == "tooluniverse"
    assert report["classification"]["worth_reporting"] is True


# --------------------------------------------------------------------------
# Redaction. A report is public once sent, so this is the part that has to
# hold even when every other part is wrong.
# --------------------------------------------------------------------------


def test_a_value_from_the_environment_is_masked_wherever_it_appears(monkeypatch):
    """The general guard: anything in the environment is masked on sight, so a
    credential this module has never been told about is still covered."""
    secret = "sk-live-7f3a9c2e8b1d45"
    monkeypatch.setenv("SOME_SERVICE_TOKEN", secret)
    report = build_report(
        tool="X_search",
        failure={"status": "error", "error": f"called with {secret}"},
        arguments={"token": secret, "nested": {"again": [secret]}},
    )
    blob = json.dumps(report)
    assert secret not in blob
    assert report["redactions"] >= 3


def test_an_email_address_and_a_home_directory_do_not_survive():
    report = build_report(
        tool="X_search",
        failure={"status": "error", "error": "contact someone@example.org"},
        arguments={"path": "/home/someone/data/x.csv"},
    )
    blob = json.dumps(report)
    assert "someone@example.org" not in blob
    assert "<redacted-email>" in blob


def test_an_accession_is_not_mistaken_for_a_credential():
    """Redaction that eats the identifiers makes a report useless. The
    token-shaped pattern needs both length and a digit, so an accession and an
    ordinary word are left alone."""
    kept, _ = redact({"accession": "ENSG00000133703", "gene": "transcription"})
    assert kept["accession"] == "ENSG00000133703"
    assert kept["gene"] == "transcription"


# --------------------------------------------------------------------------
# Fingerprints
# --------------------------------------------------------------------------


def test_one_defect_hit_by_two_callers_has_one_fingerprint():
    """Built from the shape of the message, not its text, so different
    identifiers and different numbers still collapse to one id."""
    a = fingerprint(
        tool="T",
        verdict="tooluniverse",
        why="w",
        error="Schema Mismatch: At $.data[3].doi: None is not of type 'string'",
    )
    b = fingerprint(
        tool="T",
        verdict="tooluniverse",
        why="w",
        error="Schema Mismatch: At $.data[17].doi: None is not of type 'string'",
    )
    assert a == b


def test_two_defects_do_not_share_a_fingerprint():
    a = fingerprint(
        tool="T", verdict="tooluniverse", why="w", error="KeyError: 'results'"
    )
    b = fingerprint(tool="T", verdict="tooluniverse", why="w", error="KeyError: 'rows'")
    c = fingerprint(
        tool="U", verdict="tooluniverse", why="w", error="KeyError: 'results'"
    )
    assert len({a, b, c}) == 3


# --------------------------------------------------------------------------
# The channel, and the line this code does not cross
# --------------------------------------------------------------------------


def test_the_prefilled_form_matches_a_template_that_exists():
    """A renamed issue template would make every prefilled link open a blank
    form, and nothing else in the repository connects the two names."""
    root = Path(__file__).resolve().parents[2]
    assert (root / ".github" / "ISSUE_TEMPLATE" / ISSUE_FORM).is_file()


def test_the_default_link_carries_no_part_of_the_report():
    """A prefilled form puts its fields in the query string, so GitHub receives
    them the moment the link is opened -- before anyone presses Submit. The
    default link therefore carries nothing: not the body, not the title, not
    even the tool's name. The body is returned separately, as text."""
    report = build_report(
        tool="AlphaFold_get_structure",
        failure=_as_failure("Schema Mismatch: At $.data[0]: required property"),
        arguments={"gene": "BRCA2", "cohort": "unpublished-trial-cohort-7"},
        what_went_wrong="the structure came back for the wrong accession",
    )
    url = issue_url()
    assert parse_qs(urlparse(url).query) == {"template": [ISSUE_FORM]}
    # Nothing identifying survives -- an argument says what is being researched.
    for leaked in (
        "BRCA2",
        "unpublished-trial-cohort-7",
        "AlphaFold_get_structure",
        "wrong accession",
        report["fingerprint"],
    ):
        assert leaked not in url, f"the default link leaks {leaked!r}"

    # And it takes no report to leak. Checking only the output would pass
    # trivially: the function is blank because it is given nothing, so the
    # guarantee is the signature. A parameter added here is the regression,
    # because then a caller can quietly feed the report back into the default.
    assert list(inspect.signature(issue_url).parameters) == [], (
        "issue_url takes no arguments by design -- route report data through "
        "prefilled_issue_url, whose name carries the warning"
    )


def test_the_link_carries_the_report_the_person_will_read():
    report = build_report(
        tool="ChEMBL_get_activities",
        failure=_as_failure("Schema Mismatch: At $.data[0]: required property"),
        what_went_wrong="every row failed the tool's own schema",
    )
    body = render_markdown(report)
    url = prefilled_issue_url(report, body=body)
    query = parse_qs(urlparse(url).query)
    assert query["template"] == [ISSUE_FORM]
    assert query["tool"] == ["ChEMBL_get_activities"]
    assert "every row failed" in query["details"][0]
    assert report["fingerprint"] in query["details"][0]


def test_a_long_report_is_cut_to_fit_the_link_and_says_so():
    report = build_report(
        tool="T",
        failure={"status": "error", "error": "Schema Mismatch: " + "x " * 8000},
    )
    url = prefilled_issue_url(report)
    assert len(url) <= 6000
    assert "truncated" in parse_qs(urlparse(url).query)["details"][0]


def test_the_report_is_versioned_so_a_second_channel_can_read_it():
    """`prefilled_issue_url` is one renderer of the report, not its definition. A
    receiving endpoint would post the same dict, so the shape carries a
    version."""
    report = build_report(tool="T", failure=_as_failure("KeyError: 'x'"))
    assert report["schema_version"] == SCHEMA_VERSION
    for key in (
        "kind",
        "tool",
        "classification",
        "observed",
        "environment",
        "fingerprint",
    ):
        assert key in report


def test_nothing_is_ever_sent():
    """The design, not an implementation detail: an agent that files its own
    issues turns a tracker into a log. Neither module may reach the network."""
    import tooluniverse.problem_report as core
    import tooluniverse.problem_report_tool as tool

    for module in (core, tool):
        source = Path(module.__file__).read_text()
        for forbidden in (
            "import requests",
            "urlopen",
            "httpx",
            "socket.",
            "subprocess",
        ):
            assert forbidden not in source, (
                f"{module.__name__} reaches out via {forbidden}"
            )


def test_the_tool_withholds_a_link_only_for_a_missing_local_credential():
    """A missing key is this installation's setup, nothing a maintainer can
    fix, so it is the one cause that still hands back no link and no body."""
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run(
        {
            "tool_name": "OMIM_search",
            "failure": _as_failure("OMIM_API_KEY not set"),
        }
    )
    data = result["data"]
    assert result["status"] == "success"
    assert data["verdict"] == "configuration"
    assert data["worth_reporting"] is False
    assert data["report_url"] is None
    assert data["report_body"] is None
    assert data["sent"] is False
    assert "No issue needed" in data["next_step"]


def test_the_tool_reports_an_upstream_outage_with_a_retry_first_nudge():
    """A service outage is not our code, but a maintainer still wants to know:
    a tool whose service stays down may need delisting or a fallback. So the
    report is handed over -- with a nudge to retry once first, so a momentary
    blip does not become an issue."""
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run(
        {
            "tool_name": "MassBank_search",
            "failure": _as_failure("Read timed out. (read timeout=30)"),
        }
    )
    data = result["data"]
    assert result["status"] == "success"
    assert data["verdict"] == "upstream"
    assert data["worth_reporting"] is True
    assert data["report_url"] == issue_url()
    assert data["report_body"] is not None
    assert data["sent"] is False
    assert "retry once" in data["next_step"].lower()


def test_the_tool_reports_a_rejected_argument_as_a_possible_ambiguous_description():
    """Arguments refused before anything went out are reported too: if the
    caller followed the tool's own description and it still refused them, the
    description is ambiguous -- the maintainer's to fix."""
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run(
        {
            "tool_name": "EWAS_get_study",
            "failure": _as_failure(
                "filter_status must be one of ACTIVE_NOT_RECRUITING, COMPLETED"
            ),
        }
    )
    data = result["data"]
    assert data["verdict"] == "caller"
    assert data["worth_reporting"] is True
    assert data["report_url"] == issue_url()
    assert data["report_body"] is not None
    assert "description" in data["next_step"].lower()


def test_a_wrong_but_successful_answer_can_only_be_reported_by_describing_it():
    """A tool that returns success with a wrong answer leaves no error text, so
    the classifier has nothing to read. The caller's own words are the only
    evidence there is, and they are what promotes it."""
    from tooluniverse.problem_report_tool import ProblemReportTool

    tool = ProblemReportTool(tool_config={})
    silent = tool.run(
        {
            "tool_name": "T_search",
            "kind": "wrong_result",
            "failure": {"status": "success"},
        }
    )
    assert silent["data"]["worth_reporting"] is False, "no description, no report"

    described = tool.run(
        {
            "tool_name": "T_search",
            "kind": "wrong_result",
            "failure": {"status": "success", "data": []},
            "what_went_wrong": "the mouse search returned no mouse gene",
        }
    )
    assert described["data"]["worth_reporting"] is True
    assert described["data"]["report_url"]


def test_the_tool_hands_out_a_prefilled_link_only_when_asked():
    """The default is a blank form plus the body as text. A prefilled URL is a
    content carrier that does not look like one: it gets forwarded into chats
    and tickets, and opening it reaches GitHub before anyone submits. So it is
    opt-in, under its own name, and nothing identifying rides in the default."""
    from tooluniverse.problem_report_tool import ProblemReportTool

    tool = ProblemReportTool(tool_config={})
    call = {
        "tool_name": "ChEMBL_get_activities",
        "failure": _as_failure("Schema Mismatch: At $.data[0]: required property"),
        "arguments": {"target": "unpublished-target-X", "assay": "cohort-7"},
        "what_went_wrong": "every row failed the tool's own schema",
    }

    default = tool.run(dict(call))["data"]
    assert default["worth_reporting"] is True
    assert default["prefilled_report_url"] is None, "not asked for, not built"
    assert default["report_url"], "the blank form is still offered"
    assert parse_qs(urlparse(default["report_url"]).query) == {"template": [ISSUE_FORM]}
    # The body is how the report reaches a person, and it is text, not a URL.
    assert "unpublished-target-X" in default["report_body"]
    for url in (default["report_url"],):
        for leaked in ("unpublished-target-X", "cohort-7", "ChEMBL_get_activities"):
            assert leaked not in url, f"the default link leaks {leaked!r}"

    asked = tool.run(dict(call, prefill_url=True))["data"]
    assert asked["prefilled_report_url"], "requested, so built"
    details = parse_qs(urlparse(asked["prefilled_report_url"]).query)["details"][0]
    assert "every row failed" in details
    assert asked["report_url"] == default["report_url"], "the blank form is unchanged"
    assert asked["sent"] is False


def test_the_tool_refuses_without_a_tool_name():
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run({})
    assert result["status"] == "error"
    assert "tool_name" in result["error"]


# --------------------------------------------------------------------------
# A subject can be a skill, and a report can be a suggestion, not a failure.
# --------------------------------------------------------------------------


def test_a_skill_is_a_valid_subject_and_renders_as_one():
    """A skill has no `failure` to classify, but it is still a reportable
    subject; the report must name it as a skill, not an empty tool."""
    report = build_report(
        skill="tooluniverse:literature-sweep",
        kind="suggestion",
        what_went_wrong="the ranked table hides the year, so I cannot sort by it",
    )
    assert report["subject"] == "tooluniverse:literature-sweep"
    assert report["subject_type"] == "skill"
    assert report["classification"]["verdict"] == "tooluniverse"
    assert report["classification"]["worth_reporting"] is True
    body = render_markdown(report)
    assert "**Skill:** `tooluniverse:literature-sweep`" in body
    # and a skill subject gets a distinct fingerprint from a same-named tool
    assert (
        report["fingerprint"]
        != build_report(
            tool="tooluniverse:literature-sweep", failure=_as_failure("KeyError")
        )["fingerprint"]
    )


def test_a_suggestion_needs_a_description_to_be_worth_passing_on():
    """A suggestion is feedback on our own content, so it is never an outage to
    filter -- but an empty suggestion carries nothing, so it is not promoted."""
    empty = build_report(tool="UniProt_get_entry_by_accession", kind="suggestion")
    assert empty["classification"]["worth_reporting"] is False
    described = build_report(
        tool="UniProt_get_entry_by_accession",
        kind="suggestion",
        what_went_wrong="the accession parameter does not say it must be reviewed",
    )
    assert described["classification"]["worth_reporting"] is True


def test_the_tool_reports_a_skill_suggestion_with_its_own_next_step():
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run(
        {
            "skill_name": "tooluniverse:compare",
            "kind": "suggestion",
            "what_went_wrong": "the column set is fixed; let me choose the columns",
        }
    )
    data = result["data"]
    assert result["status"] == "success"
    assert data["worth_reporting"] is True
    assert data["report_url"] == issue_url()
    assert data["report_body"] is not None
    assert "**Skill:** `tooluniverse:compare`" in data["report_body"]
    # the next step is the suggestion one, not the whose-defect one
    assert "suggestion" in data["next_step"].lower()
    assert "defect in ToolUniverse" not in data["next_step"]
    assert data["sent"] is False


def test_a_prefilled_link_for_a_skill_carries_the_skill_name():
    report = build_report(
        skill="tooluniverse:cross-validate",
        kind="suggestion",
        what_went_wrong="let me pass the databases to check against",
    )
    url = prefilled_issue_url(report, body=render_markdown(report))
    query = parse_qs(urlparse(url).query)
    assert query["tool"] == ["tooluniverse:cross-validate"]
    assert "tooluniverse:cross-validate" in query["title"][0]


def test_the_tool_refuses_without_a_tool_or_skill():
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run({})
    assert result["status"] == "error"
    assert "tool_name" in result["error"]
    assert "skill_name" in result["error"]


def test_a_skill_carrying_an_upstream_failure_is_still_placed_as_upstream():
    """Naming a skill does not force the verdict to ours: a failure that shows
    an upstream cause is still placed there, not promoted to a code defect.
    The report is now handed over all the same -- the verdict is the triage
    label a maintainer reads, not a gate."""
    from tooluniverse.problem_report_tool import ProblemReportTool

    result = ProblemReportTool(tool_config={}).run(
        {
            "skill_name": "tooluniverse:literature-sweep",
            "failure": _as_failure("Read timed out. (read timeout=30)"),
        }
    )
    data = result["data"]
    assert data["verdict"] == "upstream"
    assert data["worth_reporting"] is True
    assert data["report_url"] == issue_url()
