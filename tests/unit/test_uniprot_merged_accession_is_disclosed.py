"""A UniProt answer says when it is about a different accession.

``rest.uniprot.org/uniprotkb/<id>.json`` answers HTTP 303 for a secondary
accession or an entry name and redirects to the entry that now holds it;
``requests`` follows that redirect. Measured live:
``UniProt_get_sequence_by_accession(accession='Q15086')`` -- an accession
UniProt merged into P04637 -- returned p53's 393-residue sequence, and
``accession='P53_HUMAN'`` returned the same, both with nothing saying the
answer is about another record. The DELETED case was already reported (it is
served as an ``Inactive`` entry, with no redirect); MERGED and entry-name
lookups were silent.

An isoform accession is not a mismatch: UniProt serves ``P04637-2`` as its own
entry, whose ``primaryAccession`` is ``P04637-2``.

HTTP is mocked.
"""

import json
from pathlib import Path
from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.uniprot_tool import UniProtRESTTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).parents[2] / "src" / "tooluniverse" / "data" / "uniprot_tools.json"
)


def _config(name: str) -> Dict[str, Any]:
    configs = {item["name"]: item for item in json.loads(CONFIG_PATH.read_text())}
    return configs[name]


def _entry(primary: str, sequence: str) -> Dict[str, Any]:
    return {
        "entryType": "UniProtKB reviewed (Swiss-Prot)",
        "primaryAccession": primary,
        "uniProtkbId": "P53_HUMAN",
        "secondaryAccessions": ["Q15086", "Q15087"],
        "sequence": {"value": sequence, "length": len(sequence)},
    }


def _ok(payload: Dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    return response


def _sequence_tool() -> UniProtRESTTool:
    return UniProtRESTTool(_config("UniProt_get_sequence_by_accession"))


def _run(accession: str, served: Dict[str, Any]) -> Any:
    with patch("tooluniverse.uniprot_tool.requests.get", return_value=_ok(served)):
        return _sequence_tool().run({"accession": accession})


def test_a_merged_secondary_accession_says_whose_record_it_answered():
    result = _run("Q15086", _entry("P04637", "MEEPQSD"))

    assert result["status"] == "success"
    assert result["data"] == "MEEPQSD"
    assert result["requested_accession"] == "Q15086"
    assert result["resolved_accession"] == "P04637"
    assert "merged into P04637" in result["accession_note"]


def test_an_entry_name_says_which_accession_it_answered():
    result = _run("P53_HUMAN", _entry("P04637", "MEEPQSD"))

    assert result["requested_accession"] == "P53_HUMAN"
    assert result["resolved_accession"] == "P04637"
    assert "entry NAME" in result["accession_note"]


def test_the_accession_asked_for_keeps_the_plain_answer():
    assert _run("P04637", _entry("P04637", "MEEPQSD")) == "MEEPQSD"


def test_an_isoform_accession_is_not_treated_as_a_mismatch():
    served = _entry("P04637-2", "MEEPQSDQ")
    assert _run("P04637-2", served) == "MEEPQSDQ"


def test_the_declared_schema_allows_the_disclosure_shape():
    schema = _config("UniProt_get_sequence_by_accession")["return_schema"]
    branches = schema["oneOf"]
    assert {"type": "string"} in branches
    disclosure = [
        branch
        for branch in branches
        if "accession_note" in (branch.get("properties") or {})
    ]
    assert len(disclosure) == 1
    assert set(disclosure[0]["required"]) == {
        "requested_accession",
        "resolved_accession",
        "accession_note",
    }
