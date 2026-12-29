"""A member-database signature's GO terms live on its InterPro entry.

InterPro records GO terms, and often the abstract, on its own integrated
entries rather than on the member-database signature. Measured live against
www.ebi.ac.uk/interpro/api: PF00069, SM00220, cd00001, PR00386 and SSF49417
all answer ``go_terms: null`` and three of the five answer
``description: null``, while the InterPro entry each is integrated into
carries them (IPR000719 has 2 GO terms and a 312-character abstract).

InterPro_get_member_signature promises "description, GO terms" and answered
``go_terms: []`` and ``description: null``. Pfam_get_family_detail already
follows the hop to the integrated entry; this tool did not.

HTTP is mocked.
"""

from typing import Any, Dict
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.interpro_member_db_tool import InterProMemberDBTool

pytestmark = pytest.mark.unit


SIGNATURE = {
    "metadata": {
        "accession": "PF00069",
        "name": {"name": "Protein kinase domain", "short": "Pkinase"},
        "source_database": "pfam",
        "type": "domain",
        "integrated": "IPR000719",
        "description": None,
        "go_terms": None,
        "counters": {"proteins": 1420919, "structures": 5572, "taxa": 36925},
    }
}

INTEGRATED_ENTRY = {
    "metadata": {
        "accession": "IPR000719",
        "type": "domain",
        "description": [
            {"text": "<p>This entry represents the protein kinase domain</p>"}
        ],
        "go_terms": [
            {
                "identifier": "GO:0005524",
                "name": "ATP binding",
                "category": {"code": "F", "name": "molecular_function"},
            },
            {
                "identifier": "GO:0006468",
                "name": "protein phosphorylation",
                "category": {"code": "P", "name": "biological_process"},
            },
        ],
    }
}


def _tool() -> InterProMemberDBTool:
    return InterProMemberDBTool(
        {
            "name": "InterPro_get_member_signature",
            "fields": {"endpoint": "get_member_entry"},
        }
    )


def _ok(payload: Dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.json.return_value = payload
    return response


def _fail() -> MagicMock:
    response = MagicMock()
    response.status_code = 503
    response.json.return_value = {}
    return response


def _run(integrated_response):
    calls = []

    def fake_get(url, params=None, timeout=None):
        calls.append(url)
        if "/entry/interpro/" in url:
            return integrated_response
        return _ok(SIGNATURE)

    with patch("tooluniverse.interpro_member_db_tool.requests.get", fake_get):
        result = _tool().run({"member_database": "pfam", "accession": "PF00069"})
    return result, calls


def test_go_terms_are_read_from_the_integrated_interpro_entry():
    result, calls = _run(_ok(INTEGRATED_ENTRY))

    assert result["status"] == "success"
    data = result["data"]
    assert [term["identifier"] for term in data["go_terms"]] == [
        "GO:0005524",
        "GO:0006468",
    ]
    assert data["go_terms"][0]["category"] == "molecular_function"
    assert "IPR000719" in data["go_terms_source"]
    assert any("/entry/interpro/IPR000719" in url for url in calls)


def test_description_is_read_from_the_integrated_interpro_entry():
    result, _ = _run(_ok(INTEGRATED_ENTRY))

    data = result["data"]
    assert "protein kinase domain" in data["description"]
    assert "IPR000719" in data["description_source"]


def test_an_unread_integrated_entry_is_not_reported_as_no_go_terms():
    result, _ = _run(_fail())

    data = result["data"]
    assert data["go_terms"] == []
    assert "not read" in data["go_terms_source"]
    assert "IPR000719" in data["go_terms_source"]
