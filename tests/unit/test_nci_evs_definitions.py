"""NCIEVS_get_concept surfaces every definition with its source.

An EVS concept can carry several definitions from different bodies. CTCAE
C143481 (Febrile neutropenia) carries two: an NCI ALT_DEFINITION and the
CTCAE_v5 DEFINITION -- the terminology's own clinical-grading definition,
which is the substance this tool is named for. The handler returned only
definitions[0] (the NCI one) and dropped the CTCAE_v5 definition and every
source label, so the vocabulary the caller asked for had its own definition
silently discarded.

Mocked against the real EVS response shape captured live on 2026-12-12.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.nci_evs_tool import NCIEVSTool

pytestmark = pytest.mark.unit


def _resp(json_body, status_code=200):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_body
    r.raise_for_status = MagicMock()
    return r


_CONCEPT = {
    "code": "C143481",
    "name": "Febrile neutropenia",
    "terminology": "ctcae5",
    "active": True,
    "conceptStatus": "DEFAULT",
    "definitions": [
        {
            "definition": "An NCI alternative definition.",
            "source": "NCI",
            "type": "ALT_DEFINITION",
            "code": "P325",
        },
        {
            "definition": "A disorder characterized by an ANC <1000/mm3 ...",
            "source": "CTCAE_v5",
            "type": "DEFINITION",
            "code": "P325",
        },
    ],
    "synonyms": [{"name": "Febrile neutropenia", "termType": "PT", "source": "NCI"}],
    "properties": [{"type": "MedDRA_Code", "value": "10016288"}],
}


def _tool():
    return NCIEVSTool({"name": "t", "fields": {"operation": "get_concept"}})


def test_get_concept_returns_all_definitions_with_sources():
    with patch(
        "tooluniverse.nci_evs_tool.requests.get", return_value=_resp(_CONCEPT)
    ):
        result = _tool().run({"terminology": "ctcae5", "code": "C143481"})
    data = result["data"]
    # The full definition set, each with its authoring body.
    assert data["definition_count"] == 2
    sources = {d["source"] for d in data["definitions"]}
    assert sources == {"NCI", "CTCAE_v5"}
    assert all("definition" in d and "type" in d for d in data["definitions"])


def test_get_concept_prefers_the_terminologys_own_definition():
    with patch(
        "tooluniverse.nci_evs_tool.requests.get", return_value=_resp(_CONCEPT)
    ):
        result = _tool().run({"terminology": "ctcae5", "code": "C143481"})
    data = result["data"]
    # The primary DEFINITION (CTCAE_v5) is chosen over the ALT_DEFINITION, and
    # its source is reported so the caller knows which body wrote it.
    assert data["definition_source"] == "CTCAE_v5"
    assert data["definition"].startswith("A disorder characterized")
