"""Nine of ten drugs returned for "aspirin" were not aspirin.

DrugCentral files aspirin under the INN "acetylsalicylic acid", so
``drugcentral.structures.inn:aspirin`` matched nothing and the search fell
through to a free-text query. Measured live 2026-12-28,
``DrugCentral_search('aspirin')`` returned acetylsalicylic acid followed by
caffeine, paracetamol, chlorphenamine, phenylephrine, sodium bicarbonate,
citric acid, dextromethorphan, dipyridamole and butalbital -- the co-ingredients
of aspirin combination products -- with ``total_hits: 19, returned: 10`` and
nothing saying either that these are not drugs named aspirin or that nine
matches were left behind.

MyChem does hold the name: ``drugcentral.synonyms:"aspirin"`` answers with
acetylsalicylic acid, which is the rung ``_drug_named`` already uses for the
single-record lookups. The search now walks name, synonym, identifier, free
text, reports which rung answered, and warns on the last one.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.drugcentral_tool import DrugCentralTool

pytestmark = pytest.mark.unit


def _tool():
    return DrugCentralTool(
        {
            "name": "DrugCentral_search",
            "type": "DrugCentralTool",
            "fields": {"operation": "search"},
        }
    )


def _hit(inn, _id):
    return {"_id": _id, "drugcentral": {"structures": {"inn": inn}, "xrefs": {}}}


def _mychem(answers):
    """Answer each query in turn; `answers` maps a query fragment to its hits."""
    asked = []

    def get(url, params=None, timeout=None):
        query = (params or {}).get("q", "")
        asked.append(query)
        for fragment, payload in answers.items():
            if fragment in query:
                response = MagicMock(status_code=200)
                response.json.return_value = payload
                response.raise_for_status.return_value = None
                return response
        response = MagicMock(status_code=200)
        response.json.return_value = {"hits": [], "total": 0}
        response.raise_for_status.return_value = None
        return response

    return get, asked


def test_a_synonym_is_tried_before_free_text():
    """'aspirin' is a DrugCentral synonym of acetylsalicylic acid."""
    get, asked = _mychem(
        {
            "drugcentral.synonyms": {
                "hits": [_hit("acetylsalicylic acid", "BSYNRYMUTXBXSQ-UHFFFAOYSA-N")],
                "total": 1,
            },
            "_exists_:drugcentral": {
                "hits": [_hit("caffeine", "RYYVLZVUVIJVGH-UHFFFAOYSA-N")],
                "total": 19,
            },
        }
    )
    with patch("tooluniverse.drugcentral_tool.requests.get", side_effect=get):
        result = _tool().run({"query": "aspirin"})

    assert result["status"] == "success"
    assert [d["name"] for d in result["data"]] == ["acetylsalicylic acid"]
    assert result["metadata"]["matched_on"] == "synonym"
    assert "synonym" in result["metadata"]["matched_on_meaning"]
    assert "warning" not in result["metadata"]
    # The free-text rung was never reached.
    assert not any("_exists_:drugcentral" in q for q in asked)


def test_a_free_text_answer_says_these_are_not_drugs_of_that_name():
    get, _asked = _mychem(
        {
            "_exists_:drugcentral": {
                "hits": [
                    _hit("paracetamol", "RZVAJINKPMORJF-UHFFFAOYSA-N"),
                    _hit("dextromethorphan", "MKXZASYAUGDDCJ-NJAFHUGGSA-N"),
                ],
                "total": 10,
            }
        }
    )
    with patch("tooluniverse.drugcentral_tool.requests.get", side_effect=get):
        result = _tool().run({"query": "Tylenol"})

    assert result["metadata"]["matched_on"] == "full_text"
    assert "NOT drugs of that name" in result["metadata"]["warning"]
    assert "Tylenol" in result["metadata"]["warning"]


def test_a_page_of_the_matches_says_how_many_were_left():
    get, _asked = _mychem(
        {
            "drugcentral.structures.inn": {
                "hits": [_hit("ibuprofen", "HEFNNWSXXWATRW-UHFFFAOYSA-N")],
                "total": 19,
            }
        }
    )
    with patch("tooluniverse.drugcentral_tool.requests.get", side_effect=get):
        result = _tool().run({"query": "ibuprofen"})

    meta = result["metadata"]
    assert meta["matched_on"] == "name"
    assert meta["returned"] == 1
    assert meta["total_hits"] == 19
    assert meta["has_more"] is True
    assert meta["result_set_complete"] is False
    assert "1 of 19 matches" in meta["truncation_note"]


def test_a_complete_answer_is_marked_complete():
    get, _asked = _mychem(
        {
            "drugcentral.structures.inn": {
                "hits": [_hit("metformin", "XZWYZXLIPXDOLR-UHFFFAOYSA-N")],
                "total": 1,
            }
        }
    )
    with patch("tooluniverse.drugcentral_tool.requests.get", side_effect=get):
        result = _tool().run({"query": "metformin"})

    assert result["metadata"]["has_more"] is False
    assert result["metadata"]["result_set_complete"] is True
    assert "truncation_note" not in result["metadata"]
