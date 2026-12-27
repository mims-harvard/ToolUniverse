"""OSF preprint search rows must carry the inline attributes that say what a
preprint is and whether it is still a live preprint.

The OSF v2 search response returns each preprint's ``subjects`` (discipline
taxonomy), ``tags`` (author keywords) and ``reviews_state`` (moderation state,
including ``withdrawn``) inline in the same payload the wrapper already reads.
The wrapper returned title/doi/url and ``is_published`` only, so a withdrawn
preprint came back as an ordinary hit and a caller could not tell what field a
result was in. Each field below is checked against a fixture in OSF's shape.
"""

from unittest.mock import patch

import pytest

from tooluniverse import osf_preprints_tool
from tooluniverse.osf_preprints_tool import OSFPreprintsTool

pytestmark = pytest.mark.unit


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload
        self.headers = {"content-type": "application/json"}
        self.text = "{}"

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


OSF_PAYLOAD = {
    "data": [
        {
            "id": "abcde",
            "attributes": {
                "title": "A withdrawn preprint",
                "description": "desc",
                "date_published": "2025-01-01T00:00:00",
                "date_created": "2024-12-01T00:00:00",
                "date_modified": "2025-02-01T00:00:00",
                "is_published": True,
                "reviews_state": "withdrawn",
                "date_withdrawn": "2025-03-01T00:00:00",
                "withdrawal_justification": "Data error found after posting.",
                "subjects": [
                    [
                        {"id": "s1", "text": "Life Sciences"},
                        {"id": "s2", "text": "Bioinformatics"},
                    ]
                ],
                "tags": ["CRISPR", "Cas9"],
                "original_publication_date": "2025-06-01T00:00:00",
                "doi": "10.1/abc",
            },
            "links": {"html": "https://osf.io/abcde/"},
            "relationships": {"provider": {"data": {"id": "osf"}}},
        }
    ],
    "links": {"meta": {"total": 1, "per_page": 10}},
}


def _run():
    with patch.object(
        osf_preprints_tool.requests, "get", return_value=_FakeResponse(OSF_PAYLOAD)
    ):
        return OSFPreprintsTool({}).run({"query": "CRISPR", "max_results": 10})


def test_row_carries_review_state_and_withdrawal():
    # is_published is True; only reviews_state reveals the preprint is withdrawn.
    row = _run()["data"][0]
    assert row["reviews_state"] == "withdrawn"
    assert row["date_withdrawn"] == "2025-03-01T00:00:00"
    assert row["withdrawal_justification"] == "Data error found after posting."


def test_row_carries_subjects_and_tags():
    row = _run()["data"][0]
    assert row["tags"] == ["CRISPR", "Cas9"]
    assert row["subjects"][0][0]["text"] == "Life Sciences"
    assert row["subjects"][0][1]["text"] == "Bioinformatics"


def test_row_carries_creation_and_journal_dates():
    row = _run()["data"][0]
    assert row["date_created"] == "2024-12-01T00:00:00"
    assert row["date_modified"] == "2025-02-01T00:00:00"
    assert row["original_publication_date"] == "2025-06-01T00:00:00"
