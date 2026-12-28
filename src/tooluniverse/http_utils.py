"""
Shared HTTP utilities for ToolUniverse tools.

Goal: provide a small, dependency-light helper for retrying transient HTTP failures
without changing individual tool return formats.
"""

from __future__ import annotations

from typing import Any, Dict, Mapping, Optional, Sequence, Union
import time
import random
import re

import requests
from urllib3.exceptions import NewConnectionError


RetryStatuses = Sequence[int]


# Query-string credentials are frequently included in ``requests.Response.url``
# and in RequestException messages.  Returning those values from a tool turns an
# otherwise harmless diagnostics field into a secret disclosure.  Match exact
# credential parameter names only: ordinary parameters such as ``keyword`` must
# remain untouched.
_SENSITIVE_QUERY_VALUE_RE = re.compile(
    r"(?i)([?&](?:"
    r"api[_-]?key|apikey|key|accesskey|x[_-]?api[_-]?key|"
    r"token|api[_-]?token|access[_-]?token|refresh[_-]?token|"
    r"client[_-]?secret|password"
    r")=)[^&#\s\"']*"
)


def upstream_reason(response: Any) -> str:
    """A short reason from an error body, when the service gave one.

    Only a JSON `message`/`error`/`detail` string, or a one-line plain-text
    body: an HTML error page would only add noise to a one-line error.
    Returns "" when there is nothing worth quoting (including ``None``).
    """
    if response is None:
        return ""
    try:
        body = response.json()
    except Exception:
        body = None
    if isinstance(body, dict):
        for key in ("message", "error", "detail", "errorMessage"):
            value = body.get(key)
            # NCBI Variation nests it: {"error": {"code": 400, "message": ...}}
            if isinstance(value, dict):
                value = value.get("message")
            if isinstance(value, str) and value.strip():
                return value.strip()[:200]
        return ""
    text = getattr(response, "text", "")
    text = text.strip() if isinstance(text, str) else ""
    if text and "\n" not in text and "<" not in text and len(text) <= 200:
        return text
    return ""


def upstream_reason_suffix(response: Any) -> str:
    """``": <reason>"`` for an error message, or ``""`` when there is none."""
    reason = upstream_reason(response)
    return f": {reason}" if reason else ""


def redact_url_secrets(value: Any) -> Any:
    """Redact credential-bearing query values in a URL or error message.

    The helper accepts arbitrary text because ``requests`` exceptions often
    embed a full URL inside a longer sentence.  Non-string values are returned
    unchanged so callers can safely use it around optional response fields.
    """
    if not isinstance(value, str):
        return value
    return _SENSITIVE_QUERY_VALUE_RE.sub(r"\1[REDACTED]", value)


_CHANGES_AN_ADDRESS = re.compile(r"[?#&+%]")
_ALREADY_ESCAPED = re.compile(r"%(?![2-9A-Fa-f][0-9A-Fa-f])")


def quote_value(value: Any, slash: bool = False) -> str:
    """Percent-encode what would end or change a value written into an address.

    ``requests`` escapes spaces and other unsafe characters by itself but must
    leave these alone, because it cannot tell a value from the address around
    it: "HEAD & SHOULDERS" ended the query at "&", the nitrile "N#Cc1ccccc1"
    was asked for as "N", and "+" is read as a space in a query. Everything
    else is returned as it is, so an ordinary value gives the address it always
    gave. Not for values passed through ``params=``, which are escaped already.

    "/" is kept unless ``slash`` is true: several services (KEGG, bioRxiv,
    Metabolomics Workbench) take it only as written and answer "%2F" with 404.

    A value whose every "%" starts the escape of a printable character is
    taken to be escaped by the caller and keeps those. Otherwise "%" is part
    of the value, as in "0.9%" or the SMILES ring closure "%10".
    """
    text = str(value)
    escaped = not _ALREADY_ESCAPED.search(text)
    text = _CHANGES_AN_ADDRESS.sub(
        lambda m: m[0] if m[0] == "%" and escaped else f"%{ord(m[0]):02X}", text
    )
    return text.replace("/", "%2F") if slash else text


def _jittered_sleep(backoff_seconds: float, attempt: int) -> None:
    """Sleep with exponential backoff and a small random jitter."""
    sleep_s = backoff_seconds * (2**attempt)
    sleep_s += random.uniform(0.0, backoff_seconds * 0.25)
    time.sleep(sleep_s)


# How long to keep trying a service that is answering with its own error. Seven
# seconds is what a caller waiting for one answer can be asked to spend; a
# service that is down for longer than that is down, and saying so is the
# better answer.
SERVER_ERROR_WAITS = (1.0, 2.0, 4.0)


def get_through_server_errors(
    get: Any, url: str, waits: Sequence[float] = SERVER_ERROR_WAITS, **kwargs: Any
) -> Any:
    """``get(url, **kwargs)``, repeated while the answer is a 5xx.

    A 5xx is the service's own fault rather than the request's, so the same
    request is worth sending again; a 4xx is not, and is returned at once.

    The GET callable is passed in rather than taken from ``requests`` here, so
    that each tool module keeps its own ``requests.get`` as the name a test
    replaces.

    Args:
        get: The callable that performs one GET, e.g. ``requests.get``.
        url: The URL to fetch.
        waits: Seconds to wait before each further attempt; its length is how
            many further attempts are made.
        **kwargs: Passed to *get* unchanged.

    Returns:
        Any: The last response, a 5xx included -- what a failure means is still
        the caller's to decide.
    """
    response = get(url, **kwargs)
    for wait in waits:
        code = getattr(response, "status_code", None)
        # Anything that is not a number is not a server error: a stand-in
        # response in a test has no status to compare, and is left alone.
        if not isinstance(code, int) or isinstance(code, bool) or code < 500:
            return response
        time.sleep(wait)
        response = get(url, **kwargs)
    return response


# Some upstreams block the literal User-Agent requests sends by default.
#
# Harvard Dataverse, which hosts every TDC dataset, answers 403 to
# "python-requests/x.y" and 200 to anything else -- measured on
# /api/access/datafile/4259569: 199 bytes of "403 Forbidden" HTML by default,
# 82501 bytes of the actual file with any other User-Agent, including an empty
# one. ConoServer's nginx does the same to
# /download/conoserver_protein.xml.gz: 403 by default, 856975 bytes otherwise.
#
# request_with_retry passed headers straight through and set none of its own,
# and only 99 of the 551 tool modules mention a User-Agent at all, so the rest
# were sending the blocked string. Naming ourselves is also the polite thing to
# do: an upstream that wants to rate-limit or contact a heavy client can.
DEFAULT_USER_AGENT = "ToolUniverse/1.0 (+https://github.com/mims-harvard/ToolUniverse)"


def with_user_agent(
    headers: Optional[Mapping[str, str]] = None,
    user_agent: str = DEFAULT_USER_AGENT,
) -> Dict[str, str]:
    """Return *headers* with a User-Agent, leaving a caller's own in place."""
    merged: Dict[str, str] = dict(headers or {})
    if not any(key.lower() == "user-agent" for key in merged):
        merged["User-Agent"] = user_agent
    return merged


def cloudflare_challenge(resp: Any) -> Optional[str]:
    """Describe a Cloudflare JavaScript challenge, or None if it is not one.

    A site behind Cloudflare's managed challenge answers any HTTP client with
    403, ``cf-mitigated: challenge`` and a "Just a moment... Enable JavaScript
    and cookies to continue" page. Passing it needs a JavaScript engine, so no
    header, User-Agent or retry gets through -- measured on rest.wormbase.org
    and foodb.ca with the requests default, ToolUniverse, curl and a current
    Chrome User-Agent: 403 for all four.

    Worth naming rather than reporting a bare 403, because the two are acted on
    very differently: a 403 invites checking credentials and headers, and this
    one means the site has turned on a protection no API client can satisfy.
    """
    try:
        status = getattr(resp, "status_code", None)
        headers = getattr(resp, "headers", {}) or {}
    except Exception:  # noqa: BLE001 - never raise from an error path
        return None
    if status != 403:
        return None
    mitigated = str(headers.get("cf-mitigated") or "").lower()
    server = str(headers.get("Server") or headers.get("server") or "").lower()
    if mitigated != "challenge" and "cloudflare" not in server:
        return None
    body = ""
    try:
        body = (getattr(resp, "text", "") or "")[:2000].lower()
    except Exception:  # noqa: BLE001
        body = ""
    if mitigated != "challenge" and "just a moment" not in body:
        return None
    return (
        "the site is behind a Cloudflare JavaScript challenge "
        "(HTTP 403, cf-mitigated: challenge). Passing it requires a browser "
        "engine, so no User-Agent, header or retry will get through -- this is "
        "a setting on their side, not a problem with your credentials or setup"
    )


# Markers of an interstitial served in place of the data. Matched against the
# head of the body, case-folded. Kept in several languages on purpose: GSA's
# page was Chinese when it first appeared and is English now, and a marker
# list in one language silently stops matching when a site translates its own
# wall.
_CHALLENGE_MARKERS = (
    # Anubis proof-of-work, which dblp.org serves
    "making sure you're not a bot",
    "making sure you are not a bot",
    ".within.website",
    # Self-written "verifying your browser" interstitials, e.g. GSA's
    "verifying your browser",
    "securitycheck",
    "\u6b63\u5728\u8fdb\u884c\u5b89\u5168\u68c0\u67e5",
    "\u6b63\u5728\u9a8c\u8bc1\u60a8\u7684\u6d4f\u89c8\u5668",
    # Cloudflare's, when the header is absent but the page is not
    "just a moment",
    "enable javascript and cookies to continue",
    # Sucuri/GoDaddy's sgcaptcha, which conoserver.org serves: HTTP 202 and
    # 204 bytes whose only content is a meta refresh to
    # "/.well-known/sgcaptcha/?r=...&y=ipc:<client ip>:<token>". There is no
    # sentence in it to match -- no title, no body text -- so the path is the
    # marker. Measured 2026-11-28 on
    # https://www.conoserver.org/download/conoserver_protein.xml.gz, which
    # answered 202 + that HTML where the tool expected 857 KB of gzip, and the
    # tool reported "Not a gzipped file (b'<h')".
    "/.well-known/sgcaptcha",
    "sgcaptcha",
)


# A maintenance notice served where the data was asked for. Measured
# 2026-12-28 on pharmacodb.ca and synergxdb.ca, which the same lab hosts and
# which both answer every path -- the site root, /api/..., /graphql -- with a
# page titled "Under Maintenance" ("We are performing scheduled maintenance").
# Each tool read it as something else entirely: SYNERGxDB as a JSON parse
# failure ("Expecting value: line 1 column 1"), PharmacoDB as "HTTP 404",
# which reads as a wrong path. Both send the caller to check their query.
_MAINTENANCE_MARKERS = (
    "under maintenance",
    "maintenance in progress",
    "scheduled maintenance",
    "down for maintenance",
    "temporarily unavailable for maintenance",
)


def maintenance_page(resp: Any) -> Optional[str]:
    """Describe a maintenance notice served in place of the answer, else None.

    The status is not a reliable signal: these pages come back as 200, 404 and
    503 from the same host within one run, so the body is what says it. Only
    an HTML body is examined, so a JSON answer that happens to contain the
    word cannot trip it.
    """
    if resp is None:
        return None
    try:
        content_type = (getattr(resp, "headers", {}) or {}).get("content-type", "")
        text = getattr(resp, "text", "") or ""
    except Exception:  # noqa: BLE001 - never raise from an error path
        return None
    if "html" not in str(content_type).lower():
        return None
    head = text[:4000].lower()
    if not any(marker in head for marker in _MAINTENANCE_MARKERS):
        return None
    status = getattr(resp, "status_code", None)
    where = f"HTTP {status}" if status is not None else "its response"
    return (
        f"the service answered a maintenance page instead of the data "
        f"({where}): it is down for scheduled maintenance on its side. The "
        "query is not wrong and the record is not missing -- nothing can be "
        "read from it until the service is back"
    )


def fda_abuse_detection(obj: Any) -> Optional[str]:
    """Describe fda.gov's abuse-detection redirect, or None.

    fda.gov answers a scripted request from an address it has decided is
    sending too many by redirecting to
    ``/apology_objects/abuse-detection-apology.html`` -- which does not exist,
    so what the client finally sees is a 404 for a URL it never asked for.
    Both FDA scrapers reported exactly that on 2026-12-28
    ("404 Client Error: Not Found for url:
    https://www.fda.gov/apology_objects/abuse-detection-apology.html"), while
    the same requests answered normally from another address minutes later. A
    404 reads as "the page moved"; this is the opposite -- the page is there
    and the address is being turned away.

    Takes a response or a requests exception.
    """
    if obj is None:
        return None
    resp = getattr(obj, "response", None)
    if resp is None and hasattr(obj, "url"):
        resp = obj
    candidates = [getattr(resp, "url", "") or ""]
    try:
        candidates.extend(str(getattr(r, "url", "") or "") for r in (resp.history or []))
    except Exception:  # noqa: BLE001 - never raise from an error path
        pass
    candidates.append(str(obj))
    if not any("abuse-detection" in str(value) for value in candidates):
        return None
    return (
        "fda.gov turned this request away: it redirected to its "
        "abuse-detection page, which does not itself exist, so the request "
        "ends in a 404 for a URL that was never asked for. The data is still "
        "published and the query is not wrong -- fda.gov is refusing this "
        "client or this address. Retry later or from elsewhere"
    )


def bot_challenge(resp: Any) -> Optional[str]:
    """Describe an anti-bot interstitial, or None when the response is data.

    Three shapes, each measured 2026-11-05 against the live service, each
    served *in place of* the answer and each needing a browser to clear:

    - Cloudflare's managed challenge: 403 with ``cf-mitigated: challenge``.
      Delegated to :func:`cloudflare_challenge`, which already names it.
    - Anubis proof-of-work, which dblp.org now runs: **HTTP 202** and 7.4 KB
      of HTML reading "Making sure you're not a bot!", carrying
      ``{"rules":{"algorithm":"fast","difficulty":16}}``. The status is the
      trap -- a caller that branches on ``!= 200`` reports a bare
      "API error 202" and never reaches the message written for this case.
    - A site's own interstitial, which ngdc.cncb.ac.cn/gsa runs: **HTTP 200**
      and ~1 KB titled "SecurityCheck" ("Verifying your browser, please
      wait..."), whose script sets a cookie and reloads. 200 is the trap here:
      the page parses fine and simply has none of the fields the tool wants,
      so the tool concludes the record is missing.

    Worth naming rather than passing the status or the parse failure through.
    "HTTP 202", or "an HTML page -- the resource may not exist", sends the
    caller to hunt for a wrong identifier or a bad parameter, when the record
    is there and a wall this client does not climb is in front of it.

    Returns a sentence for the tool's ``error`` field, or None.
    """
    if resp is None:
        return None
    cf = cloudflare_challenge(resp)
    if cf:
        return cf
    try:
        text = getattr(resp, "text", "") or ""
        head = text[:4000].lower()
    except Exception:  # noqa: BLE001 - never raise from an error path
        return None
    if not any(marker in head for marker in _CHALLENGE_MARKERS):
        return None
    status = getattr(resp, "status_code", None)
    where = f"HTTP {status}" if status is not None else "its response"
    return (
        f"the site answered with a browser/bot check instead of the data "
        f"({where}). Clearing it requires running the page's JavaScript, so "
        "no User-Agent, header or retry gets through, and this tool does not "
        "work around it. It does not mean the record is missing or the query "
        "is wrong"
    )


# How long the caller actually waited, and how many times the wrapper tried.
#
# Measured on 2026-11-28 against MassBank, whose REST host accepts the
# connection and never answers: `MassBank_search_by_formula` took 92.5 s to
# return `MassBank_search_by_formula API error: ... Read timed out. (read
# timeout=30)`. Three attempts of 30 s each, and the only number in the message
# was 30. A caller reading it has no way to know the retry already happened, so
# the reasonable next move -- try again -- spends another 92 s on a host that is
# down, and the reported timeout is off by 3x for any budget built on it.
#
# requests' own exception text comes from `args[0]`, so the note is appended
# there: the exception class, `.request`, `.response` and every `except
# requests.exceptions.Timeout` in the tree keep working unchanged.
def _attempt_note(attempts: int, elapsed: float) -> str:
    tries = "attempt" if attempts == 1 else "attempts"
    return f"{attempts} {tries} over {elapsed:.1f}s"


def _disclose_attempts(
    exc: BaseException, attempts: int, elapsed: float
) -> BaseException:
    note = _attempt_note(attempts, elapsed)
    exc.tooluniverse_attempts = attempts
    exc.tooluniverse_elapsed_seconds = round(elapsed, 1)
    if attempts <= 1:
        return exc
    text = str(exc) or exc.__class__.__name__
    if "attempts over" not in text:
        exc.args = (f"{text} ({note})",) + tuple(exc.args[1:])
    return exc


def _record_attempts(resp: Any, attempts: int, elapsed: float) -> Any:
    """Leave the count on the response so a caller can disclose it too.

    A retried status is the other half of the same silence: a 429 or 503 that
    was already retried three times reaches the caller as a bare status code,
    and "retry later" is poor advice when the wrapper has just done it.
    Response objects are plain, but a caller may hand in a stub, so a refused
    assignment is not worth failing a successful request over.
    """
    try:
        resp.tooluniverse_attempts = attempts
        resp.tooluniverse_elapsed_seconds = round(elapsed, 1)
    except (AttributeError, TypeError):
        pass
    return resp


def attempts_note(obj: Any) -> str:
    """ "after N attempts over Ts" for a response or exception, else ""."""
    attempts = getattr(obj, "tooluniverse_attempts", None)
    elapsed = getattr(obj, "tooluniverse_elapsed_seconds", None)
    if not isinstance(attempts, int) or attempts <= 1:
        return ""
    if not isinstance(elapsed, (int, float)):
        return ""
    return f"after {_attempt_note(attempts, float(elapsed))}"


# Seconds allowed for making a connection, where a caller gives one number.
#
# requests uses one number for the connection and for the answer, so a service
# that is gone cost 3 x 30 s: 14 calls in the sweep of 2026-12-24 took 92 s each
# to say so. A service that is there connects fast however slow its answer is.
# Measured that day from one site, 36 services on four continents: TCP at most
# 0.31 s, TLS at most 0.87 s. Ten seconds leaves room for a far or lossy link:
# Linux repeats a lost SYN six times in it (three times on older kernels).
# The limit also covers the TLS handshake and a proxy's reply to CONNECT, and
# urllib3 grants it to each address of a host in turn. It covers sending the
# request body too, so a body passed as ``data`` keeps the caller's limit.
CONNECT_TIMEOUT_S = 10


def split_timeout(timeout: Any) -> Any:
    """``(connect, read)`` for one number of seconds above the connect limit.

    Anything else -- a shorter number, a caller's own pair, ``None`` -- is
    returned as it is.
    """
    if isinstance(timeout, (int, float)) and timeout > CONNECT_TIMEOUT_S:
        return (CONNECT_TIMEOUT_S, timeout)
    return timeout


# The request cannot be sent as written, or the redirects go in a circle.
_HOPELESS = (
    requests.exceptions.InvalidURL,
    requests.exceptions.InvalidSchema,
    requests.exceptions.MissingSchema,
    requests.exceptions.InvalidHeader,
    requests.exceptions.TooManyRedirects,
)


def _attempts_worth_making(exc: BaseException, attempts: int) -> int:
    """How many of *attempts* to use, given how the last one failed.

    - A request that cannot be sent, or a certificate that is refused: one.
    - No connection to the service (time-out, unknown host, refused, proxy):
      two. Such a failure can pass, but each try may cost the whole limit.
    - Anything else, a slow answer or a dropped connection among them: all.
    """
    if isinstance(exc, _HOPELESS):
        return 1
    if isinstance(
        exc, requests.exceptions.SSLError
    ) and "CERTIFICATE_VERIFY_FAILED" in str(exc):
        return 1
    # requests wraps urllib3's MaxRetryError, whose reason is the real failure.
    reason = getattr(exc.args[0], "reason", None) if exc.args else None
    if isinstance(
        exc, (requests.exceptions.ConnectTimeout, requests.exceptions.ProxyError)
    ) or isinstance(reason, NewConnectionError):
        return min(attempts, 2)
    return attempts


def request_with_retry(
    session: Union[requests.Session, Any],
    method: str,
    url: str,
    *,
    params: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    json: Any = None,
    data: Any = None,
    timeout: Any = None,
    retry_statuses: RetryStatuses = (408, 429, 500, 502, 503, 504),
    max_attempts: int = 3,
    backoff_seconds: float = 0.5,
    max_retry_after_seconds: float = 30.0,
) -> requests.Response:
    """
    Make an HTTP request with small exponential backoff on transient failures.

    Retries on:
    - Timeouts and connection errors, once only when no connection was made,
      and not at all when the URL is invalid or the certificate is refused
    - HTTP status codes listed in *retry_statuses*

    One number as *timeout* limits the wait for the answer; making the
    connection gets at most ``CONNECT_TIMEOUT_S`` of it, unless *data* is sent.
    Pass a ``(connect, read)`` pair to set both.

    A ``Retry-After`` response header is honoured but capped at
    *max_retry_after_seconds* — that wait happens outside the per-request
    timeout, so an oversized value must not be allowed to hang the caller.

    Does NOT call ``raise_for_status()``; callers decide how to handle non-2xx.
    Defaults: 3 attempts, 0.5 s initial backoff, Retry-After capped at 30 s.

    When more than one attempt was made, how many and how long they took is
    appended to the final exception's message and set on the returned response
    as ``tooluniverse_attempts`` / ``tooluniverse_elapsed_seconds``, so a
    refusal can say what the caller actually waited for. See
    :func:`attempts_note`.
    """
    m = (method or "GET").upper()
    attempts = max(1, int(max_attempts))
    retry_status_set = set(retry_statuses)
    last_exc: Optional[BaseException] = None
    if data is None:
        timeout = split_timeout(timeout)
    started = time.monotonic()

    for attempt in range(attempts):
        try:
            resp = session.request(
                m,
                url,
                params=params,
                headers=with_user_agent(headers),
                json=json,
                data=data,
                timeout=timeout,
            )

            if resp.status_code in retry_status_set and attempt < attempts - 1:
                retry_after_header = resp.headers.get("Retry-After")
                if retry_after_header:
                    try:
                        sleep_s = max(0.0, float(retry_after_header))
                    except (TypeError, ValueError):
                        sleep_s = backoff_seconds * (2**attempt)
                    # Cap the honoured Retry-After: this sleep happens outside
                    # the per-request timeout, so an oversized value (e.g. a
                    # server returning "Retry-After: 3600") would otherwise make
                    # the tool block far past its own timeout. If the server
                    # wants a long wait it isn't a "transient" retry -- fail fast
                    # and let the caller retry later.
                    #
                    # That is what this comment has always said, and until now
                    # the code did the opposite: it clamped the sleep to
                    # max_retry_after_seconds and retried anyway, so a retry the
                    # server had already said was too early was guaranteed to
                    # fail. Measured for openalex_search_works against
                    # "Retry-After: 38": three requests, two 30 s sleeps, 60.1 s
                    # of waiting, then an error. The seconds belong to the
                    # caller, who can decide whether to wait them.
                    if sleep_s > max_retry_after_seconds:
                        return _record_attempts(
                            resp, attempt + 1, time.monotonic() - started
                        )
                    sleep_s += random.uniform(0.0, backoff_seconds * 0.25)
                    time.sleep(sleep_s)
                else:
                    _jittered_sleep(backoff_seconds, attempt)
                continue

            return _record_attempts(resp, attempt + 1, time.monotonic() - started)

        except requests.exceptions.RequestException as e:
            last_exc = e
            if attempt < _attempts_worth_making(e, attempts) - 1:
                _jittered_sleep(backoff_seconds, attempt)
                continue
            raise _disclose_attempts(e, attempt + 1, time.monotonic() - started)

    # Should be unreachable, but keep a clear failure mode.
    if last_exc:
        raise _disclose_attempts(last_exc, attempts, time.monotonic() - started)
    raise RuntimeError("request_with_retry failed unexpectedly without an exception")
