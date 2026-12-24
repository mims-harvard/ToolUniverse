"""A record of a closed service must say what to do, not only that it closed.

`src/tooluniverse/data/broken_apis/` exists so the next reader does not
re-derive a diagnosis from scratch. That only works if each record carries the
three things a reader needs: how to tell the service is back, whether anything
else answers the same question, and -- when the answer is a tool -- a tool that
exists.

The last one has bitten before. `test_tool_pointers_name_real_tools.py` was
written after eleven remediation notes pointed at tools that do not exist, each
emitted exactly where the caller was already stuck. A `workaround` naming a
dead tool is the same failure in a different file, so these records are held to
the same rule.

Config-only assertions -- no network.
"""

import json
import re
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

ROOT = Path(__file__).resolve().parents[2]
BROKEN = ROOT / "src" / "tooluniverse" / "data" / "broken_apis"
DATA = ROOT / "src" / "tooluniverse" / "data"

# The records this file governs. The directory holds older entries written
# before these fields settled, and retrofitting them all is a separate job, so
# the rule is applied to the ones that have been through it.
GOVERNED = (
    "powo.json",
    "pharmacodb_graphql.json",
    "lovd_rest.json",
    "encori_degradome.json",
)


def _records():
    for name in GOVERNED:
        path = BROKEN / name
        assert path.is_file(), f"{name} is missing from {BROKEN}"
        yield name, json.loads(path.read_text())


def _all_tool_names():
    names = set()
    for path in DATA.glob("*.json"):
        try:
            configs = json.loads(path.read_text())
        except (ValueError, UnicodeDecodeError):
            continue
        if not isinstance(configs, list):
            continue
        for config in configs:
            if isinstance(config, dict) and isinstance(config.get("name"), str):
                names.add(config["name"])
    return names


@pytest.fixture(scope="module")
def tool_names():
    names = _all_tool_names()
    assert len(names) > 2000, f"only {len(names)} tool names found; glob is wrong"
    return names


@pytest.mark.parametrize("filename,record", list(_records()), ids=lambda v: v)
def test_a_record_carries_the_fields_a_reader_needs(filename, record):
    for field in (
        "api_name",
        "base_url",
        "failure_mode",
        "root_cause",
        "retry_after",
        "retry_notes",
        "workaround",
        "affected_tools",
    ):
        assert record.get(field), f"{filename} has no {field}"


@pytest.mark.parametrize("filename,record", list(_records()), ids=lambda v: v)
def test_retry_notes_say_how_to_tell_it_is_back(filename, record):
    """ "Retry later" is useless without the signal that means "fixed"."""
    notes = record["retry_notes"].lower()
    assert "means" in notes, (
        f"{filename}'s retry_notes do not say what a given answer means, so a "
        "reader cannot tell a recovered service from the same failure."
    )


@pytest.mark.parametrize("filename,record", list(_records()), ids=lambda v: v)
def test_the_workaround_either_names_a_route_or_says_there_is_none(
    filename, record, tool_names
):
    """Naming a tool that does not exist is a second dead end, not a route."""
    workaround = record["workaround"]
    named = {
        candidate
        for candidate in re.findall(
            r"\b[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]+\b", workaround
        )
        if candidate in tool_names
        or candidate.split("_")[0] in {part.split("_")[0] for part in tool_names}
    }
    missing = sorted(
        candidate
        for candidate in named
        if candidate not in tool_names and not candidate.endswith((".txt", ".php"))
    )
    assert not missing, (
        f"{filename}'s workaround names {missing}, which are not registered "
        "tools. A caller reading this is already stuck; a pointer at a tool "
        "that does not exist sends them to a second dead end."
    )
    if not named:
        assert re.search(r"\bno(ne|t)\b", workaround, re.IGNORECASE), (
            f"{filename}'s workaround names no tool and does not say that "
            "there is none, so a reader cannot tell which it means."
        )


@pytest.mark.parametrize("filename,record", list(_records()), ids=lambda v: v)
def test_affected_tools_are_real(filename, record, tool_names):
    unknown = [name for name in record["affected_tools"] if name not in tool_names]
    assert not unknown, f"{filename} lists tools that do not exist: {unknown}"


def test_powo_no_longer_claims_nothing_answers_the_question(tool_names):
    """POWO's record said "None from an API client", and that was wrong.

    GBIF and IPNI both answer the same taxonomy, and the GBIF route is tools
    this repo already ships. A record that says a question is unanswerable
    stops the next reader looking, so it has to be right.
    """
    record = json.loads((BROKEN / "powo.json").read_text())
    workaround = record["workaround"]
    assert "GBIF_match_name" in workaround
    assert "GBIF_match_name" in tool_names
    assert "ipni.org" in workaround
    # World Flora Online looks like the obvious third option and is behind the
    # same challenge; saying so saves the next reader the request.
    assert "worldfloraonline" in workaround.lower()


def test_both_powo_tools_point_at_a_route_that_is_not_powo():
    """Pointing POWO_get_taxon at POWO_search_plants was a dead-end chain.

    Both sit behind the same challenge, so the first tool could never supply
    the fqId the second one needs.
    """
    configs = json.loads((DATA / "powo_tools.json").read_text())
    assert len(configs) == 2
    for config in configs:
        description = config["description"]
        assert "403" in description
        assert "GBIF_match_name" in description, config["name"]
