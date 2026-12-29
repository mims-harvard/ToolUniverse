"""NCBI BLAST is a job service, and the wrapper must bound the wait.

Biopython's ``NCBIWWW.qblast`` polls NCBI in a ``while True`` loop with no
deadline (verified in Biopython 1.89: it warns after ten minutes and keeps
going), and it keeps polling when NCBI reports a terminal ``Status=FAILED``
or ``Status=UNKNOWN``. The wrapper set ``self.timeout``/``self.max_wait_time``
and then never used either, so a caller could be held open indefinitely with
no message. These tests drive the wrapper over a fake transport and a fake
clock: no network, no BLAST job submitted.
"""

import pytest
import requests

from tooluniverse import blast_tool
from tooluniverse.blast_tool import NCBIBlastTool

RID = "ABCD1234016"

SUBMIT_BODY = f"""<html><body><!--
QBlastInfoBegin
    RID = {RID}
    RTOE = 17
QBlastInfoEnd
--></body></html>"""


def _status_body(status):
    return f"""<html><body><!--
QBlastInfoBegin
    Status={status}
QBlastInfoEnd
--></body></html>"""


class _Response:
    def __init__(self, text):
        self.text = text
        self.status_code = 200

    def raise_for_status(self):
        return None


class _FakeTransport:
    """Stands in for ``requests`` inside the module under test."""

    exceptions = requests.exceptions

    def __init__(self, statuses, xml="<BlastOutput/>"):
        self.statuses = list(statuses)
        self.xml = xml
        self.submits = []
        self.status_polls = []
        self.fetches = []

    def post(self, url, data=None, headers=None, timeout=None):
        self.submits.append(data)
        return _Response(SUBMIT_BODY)

    def get(self, url, params=None, headers=None, timeout=None):
        params = params or {}
        if params.get("FORMAT_OBJECT") == "SearchInfo":
            self.status_polls.append(params)
            status = self.statuses.pop(0) if self.statuses else self.statuses_default()
            return _Response(_status_body(status))
        self.fetches.append(params)
        return _Response(self.xml)

    def statuses_default(self):
        return "WAITING"


class _FakeClock:
    """A monotonic clock that only moves when the wrapper sleeps."""

    def __init__(self):
        self.t = 0.0

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


class _Hsp:
    score = 100.0
    bits = 50.0
    expect = 1e-20
    identities = 48
    positives = 48
    gaps = 0
    align_length = 50
    query_start = 1
    query_end = 50
    sbjct_start = 1000
    sbjct_end = 1049
    query = "A" * 50
    match = "|" * 50
    sbjct = "A" * 50
    frame = (1, -1)


class _Alignment:
    hit_id = "ref|NM_000546.6|"
    hit_def = "Homo sapiens tumor protein p53"
    length = 2512

    def __init__(self, hsps):
        self.hsps = hsps


class _Record:
    query_id = "Query_1"
    query_length = 50
    database = "nt"
    application = "BLASTN"

    def __init__(self, alignments):
        self.alignments = alignments


def _fake_xml_parser(record):
    class _NCBIXML:
        @staticmethod
        def read(handle):
            return record

    return _NCBIXML


@pytest.fixture
def blast(monkeypatch):
    """A BLAST tool that cannot reach the network on any branch."""

    def _boom(*args, **kwargs):
        raise AssertionError(
            "an unbounded NCBIWWW.qblast poll was started by this call"
        )

    class _NCBIWWW:
        qblast = staticmethod(_boom)

    monkeypatch.setattr(blast_tool, "NCBIWWW", _NCBIWWW, raising=False)
    monkeypatch.setattr(blast_tool, "Seq", lambda value: value, raising=False)
    monkeypatch.setattr(blast_tool, "BIOPYTHON_AVAILABLE", True, raising=False)
    monkeypatch.setattr(
        blast_tool,
        "NCBIXML",
        _fake_xml_parser(_Record([_Alignment([_Hsp()])])),
        raising=False,
    )
    clock = _FakeClock()
    monkeypatch.setattr(blast_tool, "_now", clock.now, raising=False)
    monkeypatch.setattr(blast_tool, "_sleep", clock.sleep, raising=False)
    return NCBIBlastTool(
        {
            "name": "BLAST_nucleotide_search",
            "type": "NCBIBlastTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _install(monkeypatch, transport):
    monkeypatch.setattr(blast_tool, "requests", transport, raising=False)
    return transport


def test_a_search_that_never_finishes_gives_up_and_hands_back_the_request_id(
    blast, monkeypatch
):
    transport = _install(monkeypatch, _FakeTransport(statuses=[]))  # always WAITING

    result = blast.run({"sequence": "ATGCGATCGATCGATCGATCG", "max_wait_seconds": 120})

    assert result["status"] == "error"
    # It must say that it gave up, and on what limit.
    assert result["timed_out"] is True
    assert result["max_wait_seconds"] == 120
    assert result["waited_seconds"] >= 120
    # It must hand back the job so the caller is not left with nothing.
    assert result["request_id"] == RID
    assert RID in result["result_url"]
    assert "stopped waiting" in result["error"]
    # And it must actually have stopped: a bounded number of polls.
    assert 0 < len(transport.status_polls) <= 10


def test_a_failed_job_is_reported_rather_than_polled_for_ever(blast, monkeypatch):
    transport = _install(
        monkeypatch, _FakeTransport(statuses=["WAITING", "FAILED", "WAITING"])
    )

    result = blast.run({"sequence": "ATGCGATCGATCGATCGATCG"})

    assert result["status"] == "error"
    assert "FAILED" in result["error"]
    assert result["request_id"] == RID
    # The loop stopped at the terminal status instead of carrying on.
    assert len(transport.status_polls) == 2


def test_an_expired_or_rejected_request_id_is_named_as_unknown(blast, monkeypatch):
    _install(monkeypatch, _FakeTransport(statuses=["UNKNOWN"]))

    result = blast.run({"sequence": "ATGCGATCGATCGATCGATCG"})

    assert result["status"] == "error"
    assert "no longer knows request id" in result["error"]
    assert result["request_id"] == RID


def test_the_declared_hit_limit_reaches_both_the_search_and_the_formatter(
    blast, monkeypatch
):
    transport = _install(monkeypatch, _FakeTransport(statuses=["READY"]))

    result = blast.run({"sequence": "ATGCGATCGATCGATCGATCG", "hitlist_size": 7})

    assert result["status"] == "success"
    assert transport.submits[0]["HITLIST_SIZE"] == 7
    # NCBI caps the alignment section at its own default of 500 unless
    # ALIGNMENTS/DESCRIPTIONS are sent with the Get as well.
    assert transport.fetches[0]["ALIGNMENTS"] == 7
    assert transport.fetches[0]["DESCRIPTIONS"] == 7


def test_a_hit_list_as_long_as_the_limit_is_disclosed_as_cut(blast, monkeypatch):
    _install(monkeypatch, _FakeTransport(statuses=["READY"]))

    full = blast.run({"sequence": "ATGCGATCGATCGATCGATCG", "hitlist_size": 1})
    assert full["status"] == "success"
    assert full["hit_count"] == 1
    assert full["hit_list_truncated"] is True
    assert "hitlist_size" in full["truncation_note"]

    _install(monkeypatch, _FakeTransport(statuses=["READY"]))
    roomy = blast.run({"sequence": "ATGCGATCGATCGATCGATCG", "hitlist_size": 50})
    assert roomy["hit_list_truncated"] is False
    assert "truncation_note" not in roomy


def test_each_hit_says_which_strand_it_is_on(blast):
    parsed = blast._parse_blast_results("<BlastOutput/>")

    hsp = parsed["alignments"][0]["hsps"][0]
    # BLAST XML reports hit-from/hit-to in increasing order and puts the
    # orientation in Hsp_hit-frame alone, so start/end cannot carry it.
    assert hsp["hit_start"] < hsp["hit_end"]
    assert hsp["hit_frame"] == -1
    assert hsp["hit_strand"] == "minus"
    assert hsp["query_frame"] == 1
