"""EuropePMC_search_articles reads the journal from the one answer it needs."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.europe_pmc_tool import EuropePMCTool

pytestmark = pytest.mark.unit


def test_the_journal_comes_from_the_core_answer():
    """A second request for the same page doubled the time of every search."""
    records = [
        {
            "id": "1",
            "source": "MED",
            "title": "A",
            "journalInfo": {
                "journal": {
                    "medlineAbbreviation": "Nat Med",
                    "title": "Nature medicine",
                }
            },
        },
        {
            "id": "2",
            "source": "MED",
            "title": "B",
            "journalInfo": {"journal": {"title": "New Journal"}},
        },
        {"id": "3", "source": "PPR", "title": "C"},
    ]
    response = MagicMock(status_code=200)
    response.json.return_value = {"hitCount": 3, "resultList": {"result": records}}
    tool = EuropePMCTool({"name": "EuropePMC_search_articles"})
    with patch(
        "tooluniverse.europe_pmc_tool.request_with_retry", return_value=response
    ) as request:
        result = tool.run({"query": "x", "limit": 3})
    journals = [article["journal"] for article in result["data"]]
    assert journals == ["Nat Med", "New Journal", "PPR"]
    assert request.call_count == 1
