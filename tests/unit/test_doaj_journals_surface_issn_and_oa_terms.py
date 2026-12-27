"""Guard: a DOAJ *journals* search must surface the fields a journal record is
keyed on and defined by.

A journal record spells its ISSNs as direct bibjson keys (bibjson.eissn /
bibjson.pissn) and its homepage as bibjson.ref.journal -- not in the
`identifier` / `link` lists an article record uses. The pre-fix wrapper read
only the article spellings, so eissn, pissn and url came back null on every
journal, and the open-access licence, the article-processing charge and the
DOAJ Seal (admin.ticked) -- the substance of what the Directory of Open Access
Journals records about a journal -- were dropped entirely.

Each assertion below names a field and why it is the substance of the answer,
and every one fails against origin/main's journals branch.
"""

from unittest.mock import Mock

from tooluniverse.doaj_tool import DOAJTool


def _journal_response():
    response = Mock()
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "total": 1,
        "page": 1,
        "pageSize": 1,
        "results": [
            {
                "id": "00023bea7c1444e9aa224df27beff895",
                "admin": {"ticked": True, "last_full_review": "2022-03-01"},
                "bibjson": {
                    "title": "Medical Laboratory Journal",
                    "publisher": {"country": "IR", "name": "Golestan University"},
                    "eissn": "2538-4449",
                    "pissn": "1234-5678",
                    "language": ["EN"],
                    "keywords": ["clinical pathology", "hematology"],
                    "oa_start": 2007,
                    "apc": {"has_apc": False, "url": "http://example.org/apc"},
                    "license": [
                        {"type": "CC BY-NC", "url": "https://creativecommons.org/..."}
                    ],
                    "ref": {"journal": "http://mlj.goums.ac.ir/index.php"},
                    "subject": [{"term": "Medicine", "scheme": "LCC", "code": "R"}],
                },
            }
        ],
    }
    return response


def test_doaj_journal_surfaces_issn_homepage_and_oa_terms(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.doaj_tool.requests.get", Mock(return_value=_journal_response())
    )

    result = DOAJTool({"name": "DOAJ_search_articles"}).run(
        {"query": "medicine", "type": "journals", "max_results": 1}
    )

    assert result["status"] == "success"
    j = result["data"][0]

    # The ISSN is a journal's primary identifier; it lives at bibjson.eissn /
    # bibjson.pissn, not in an identifier list. Pre-fix: null on every journal.
    assert j["eissn"] == "2538-4449"
    assert j["pissn"] == "1234-5678"

    # The homepage is at bibjson.ref.journal; a journal has no `link` list.
    # Pre-fix: null on every journal.
    assert j["url"] == "http://mlj.goums.ac.ir/index.php"

    # The open-access licence is the defining attribute of a DOAJ journal.
    assert j["license"] == [
        {"type": "CC BY-NC", "url": "https://creativecommons.org/..."}
    ]

    # Whether and how much it costs to publish.
    assert j["apc"] == {"has_apc": False, "url": "http://example.org/apc"}

    # The DOAJ Seal (quality marker) is recorded as admin.ticked.
    assert j["seal"] is True
    assert j["last_full_review"] == "2022-03-01"

    # The journal id is the key to the record; year OA began; its own keywords.
    assert j["journal_id"] == "00023bea7c1444e9aa224df27beff895"
    assert j["oa_start"] == 2007
    assert j["keywords"] == ["clinical pathology", "hematology"]
    assert j["language"] == ["EN"]
