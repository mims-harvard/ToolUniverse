"""EBI Job Dispatcher jobs run under the user's own email address, or not at all.

Every install used to send the same made-up address when none was set. EBI
counts jobs per submitter, so on 2026-12-22 it answered every EBI tool with "You
have been temporarily blocked from submitting new sequence analysis jobs".
"""

import re
from pathlib import Path

import pytest
import requests

import tooluniverse
from tooluniverse import ToolUniverse
from tooluniverse.ebi_alignment_tool import MISSING_EMAIL, _contact_email

pytestmark = pytest.mark.unit

FASTA = ">a\nMKTAYIAKQR\n>b\nMKTAYIAKQK"
CALLS = {
    "EBI_msa_align": {"sequences": FASTA},
    "EBI_build_phylogenetic_tree": {"aligned_sequences": FASTA},
    "EBI_pairwise_align": {"sequence_a": "MKTAYIAKQR", "sequence_b": "MKTAYIAKQK"},
    "EBI_translate_sequence": {"sequence": "ATGAAAACCGCATATATTGCG"},
    "EBI_scan_pfam_domains": {"sequence": "MKTAYIAKQR"},
    "EBI_predict_membrane_topology": {"sequence": "MKTAYIAKQR"},
    "EBI_profile_search": {"sequence": "MKTAYIAKQR"},
    "InterProScan_scan_sequence": {"sequence": "MKTAYIAKQR"},
}


@pytest.fixture(scope="module")
def universe():
    loaded = ToolUniverse()
    loaded.load_tools(include_tools=list(CALLS))
    return loaded


@pytest.fixture
def posted(monkeypatch):
    """The form data of every submission; the job itself is refused."""
    sent = []

    def post(url, data=None, **_kwargs):
        sent.append(data)
        response = requests.Response()
        response.status_code = 400
        response._content = b"<error><description>stop here</description></error>"
        return response

    monkeypatch.setattr(requests, "post", post)
    monkeypatch.delenv("EBI_EMAIL", raising=False)
    return sent


def call(universe, name, **extra):
    return universe.run_one_function(
        {"name": name, "arguments": {**CALLS[name], **extra}}, use_cache=False
    )


@pytest.mark.parametrize("name", CALLS)
def test_without_an_address_no_job_is_sent(universe, posted, name):
    result = call(universe, name)
    assert result["status"] == "error"
    assert MISSING_EMAIL in result["error"]
    assert posted == []


@pytest.mark.parametrize("name", CALLS)
def test_the_address_given_with_the_call_is_sent(universe, posted, name):
    call(universe, name, email="call@lab.org")
    assert [data["email"] for data in posted] == ["call@lab.org"]


@pytest.mark.parametrize("name", CALLS)
def test_ebi_email_is_sent_when_the_call_has_none(universe, posted, monkeypatch, name):
    monkeypatch.setenv("EBI_EMAIL", "env@lab.org")
    call(universe, name)
    assert [data["email"] for data in posted] == ["env@lab.org"]


def test_the_address_given_with_the_call_wins(monkeypatch):
    monkeypatch.setenv("EBI_EMAIL", "env@lab.org")
    assert _contact_email("call@lab.org") == "call@lab.org"
    assert _contact_email("   ") == "env@lab.org"


def test_no_tool_sends_a_made_up_address():
    package = Path(tooluniverse.__file__).parent
    made_up = [
        path.name
        for path in package.glob("*.py")
        if re.search(r"[\w.]+@example\.(com|org|net)", path.read_text(encoding="utf-8"))
    ]
    assert made_up == []
