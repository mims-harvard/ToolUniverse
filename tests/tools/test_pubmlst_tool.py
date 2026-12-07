"""Live smoke test for the PubMLST tools (needs network)."""

from pathlib import Path

import pytest

from tooluniverse import ToolUniverse

pytestmark = [pytest.mark.integration, pytest.mark.network]

FASTA = (
    Path(__file__).resolve().parents[1]
    / "fixtures"
    / "pubmlst"
    / "neisseria_st11_mlst_loci.fasta"
)


@pytest.fixture(scope="module")
def tu():
    universe = ToolUniverse()
    universe.load_tools(
        include_tools=[
            "PubMLST_list_databases",
            "PubMLST_list_schemes",
            "PubMLST_get_profile",
            "PubMLST_type_sequence",
        ]
    )
    return universe


def test_neisseria_st11_round_trip(tu):
    dbs = tu.run(
        {"name": "PubMLST_list_databases", "arguments": {"query": "neisseria"}}
    )
    assert dbs["status"] == "success"
    database = dbs["data"][0]["seqdef_database"]
    assert database == "pubmlst_neisseria_seqdef"

    schemes = tu.run(
        {"name": "PubMLST_list_schemes", "arguments": {"database": database}}
    )
    assert {"scheme_id": 1, "description": "MLST"} in schemes["data"]

    profile = tu.run(
        {
            "name": "PubMLST_get_profile",
            "arguments": {"database": database, "scheme_id": 1, "st": 11},
        }
    )
    assert profile["data"]["clonal_complex"] == "ST-11 complex"
    assert profile["data"]["alleles"]["abcZ"] == "2"


def test_typing_a_sequence_reports_the_login_pubmlst_now_requires(tu):
    """PubMLST closed the sequence route to anonymous callers.

    Until 2026-11-28 this was the last leg of the round trip above and
    asserted ST 11. PubMLST now answers the POST with
    ``{"message": "Sequence queries require API authentication",
    "status": 401}``, and ToolUniverse carries no PubMLST credentials, so the
    only thing left to hold the tool to is that it says so plainly -- the
    status, the upstream's own reason, where to get an account, and which
    operations still need none. A test that keeps demanding ST 11 reports a
    repo defect every night for an upstream policy change.
    """
    typed = tu.run(
        {
            "name": "PubMLST_type_sequence",
            "arguments": {
                "database": "pubmlst_neisseria_seqdef",
                "scheme_id": 1,
                "sequence": FASTA.read_text(),
            },
        }
    )
    if typed.get("status") == "success":
        # If PubMLST reopens the route, or credentials arrive, the original
        # assertion is the one that matters.
        assert typed["data"]["fields"]["ST"] == "11"
        return
    error = str(typed.get("error", ""))
    assert "401" in error, error
    assert "API authentication" in error, error
    assert "pubmlst.org/site-accounts" in error, error
    assert "PubMLST_get_profile" in error, error
