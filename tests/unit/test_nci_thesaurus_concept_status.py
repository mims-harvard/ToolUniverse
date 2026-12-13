"""NCI Thesaurus concept retirement status reaches the caller.

NCIt keeps answering for retired concepts, so a hit (or a concept detail)
that carries a code and a name but no status can hand back a withdrawn
concept as though it were in use. The EVS REST response puts that status on
every record as `conceptStatus` / `active`; the sibling
NCIEVS_search_terminology already surfaces it, but the NCIt search and
get_concept handlers dropped it.

Mocked against the real EVS response shape captured live on 2026-12-12.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.nci_thesaurus_tool import NCIThesaurusTool

pytestmark = pytest.mark.unit


def _resp(json_body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = json_body
    r.raise_for_status = MagicMock()
    return r


# A retired concept: EVS answers active=False and a non-DEFAULT conceptStatus.
_RETIRED_SEARCH = {
    "total": 1,
    "concepts": [
        {
            "code": "C00000",
            "name": "Obsolete Example Concept",
            "terminology": "ncit",
            "leaf": True,
            "conceptStatus": "Retired_Concept",
            "active": False,
            "version": "26.11e",
        }
    ],
}

_RETIRED_CONCEPT = {
    "code": "C00000",
    "name": "Obsolete Example Concept",
    "terminology": "ncit",
    "version": "26.11e",
    "active": False,
    "conceptStatus": "Retired_Concept",
    "definitions": [{"definition": "An old definition.", "source": "NCI"}],
    "synonyms": [{"name": "Obsolete Example Concept", "termType": "PT"}],
    "properties": [],
}


def test_search_surfaces_concept_retirement_status():
    tool = NCIThesaurusTool({"name": "t", "fields": {"endpoint": "search"}})
    with patch(
        "tooluniverse.nci_thesaurus_tool.requests.get",
        return_value=_resp(_RETIRED_SEARCH),
    ):
        result = tool.run({"term": "obsolete", "page_size": 1})
    row = result["data"][0]
    # Pre-fix the row carried only code/name/terminology/leaf and a retired
    # concept was indistinguishable from a current one.
    assert row["concept_status"] == "Retired_Concept"
    assert row["active"] is False


def test_get_concept_surfaces_retirement_status_and_version():
    tool = NCIThesaurusTool({"name": "t", "fields": {"endpoint": "get_concept"}})
    with patch(
        "tooluniverse.nci_thesaurus_tool.requests.get",
        return_value=_resp(_RETIRED_CONCEPT),
    ):
        result = tool.run({"code": "C00000"})
    data = result["data"]
    assert data["active"] is False
    assert data["concept_status"] == "Retired_Concept"
    assert data["terminology_version"] == "26.11e"
