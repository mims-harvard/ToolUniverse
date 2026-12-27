"""Guard: OpenAIRE search rows surface access status, abstract and subjects.

OpenAIRE is the open-science aggregator; a result's access status
(bestaccessright) is its signature field, and OpenAIRE_search_publications is
the only tool that exposes any of a record's content. The normalizer returned
title / authors / year / doi / url and dropped the abstract (what the keyword
search matches on), the access status, the subjects/keywords, the language and
the BIP! citation count. A caller could not tell an open-access hit from a
closed one, nor read why a result matched.

Each field is asserted from one OpenAIRE ``oaf:result`` record; every
assertion fails on the pre-fix normalizer, which never produced these keys.
"""

import pytest

from tooluniverse.openaire_tool import OpenAIRETool

pytestmark = pytest.mark.unit

# One faithful oaf:result, trimmed, as OpenAIRE's search API returns it.
_PAYLOAD = {
    "response": {
        "results": {
            "result": {
                "metadata": {
                    "oaf:entity": {
                        "oaf:result": {
                            "title": {"$": "A CRISPR paper"},
                            "creator": {"$": "Author One"},
                            "dateofacceptance": {"$": "2019-01-01"},
                            "bestaccessright": {
                                "@classid": "OPEN",
                                "@classname": "Open Access",
                            },
                            "language": {"@classname": "English"},
                            "description": {"$": "We edited a genome with Cas9."},
                            "subject": [
                                {"$": "CRISPR"},
                                {"$": "genome editing"},
                                {"$": "CRISPR"},
                            ],
                            "measure": [
                                {"@id": "influence", "@score": "1.2E-9"},
                                {"@id": "citationCount", "@score": "42"},
                            ],
                        }
                    }
                }
            }
        }
    }
}


def _row(prod_type="publications"):
    return OpenAIRETool({"name": "OpenAIRE_search_publications"})._normalize(
        _PAYLOAD, prod_type
    )[0]


def test_access_right_is_surfaced():
    # OpenAIRE's signature field; dropped before the fix.
    assert _row()["access_right"] == "Open Access"


def test_abstract_is_surfaced():
    # What the keyword search matches on.
    assert _row()["abstract"] == "We edited a genome with Cas9."


def test_subjects_are_surfaced_and_deduped():
    assert _row()["subjects"] == ["CRISPR", "genome editing"]


def test_language_is_surfaced():
    assert _row()["language"] == "English"


def test_citation_count_is_read_from_the_bip_measure():
    assert _row()["citation_count"] == 42


def test_absent_citation_measure_is_none_not_zero():
    payload = {
        "response": {
            "results": {
                "result": {
                    "metadata": {
                        "oaf:entity": {
                            "oaf:result": {"title": {"$": "No measure"}}
                        }
                    }
                }
            }
        }
    }
    row = OpenAIRETool({"name": "OpenAIRE_search_publications"})._normalize(
        payload, "publications"
    )[0]
    assert row["citation_count"] is None


def test_original_fields_are_retained():
    row = _row()
    assert row["title"] == "A CRISPR paper"
    assert row["authors"] == ["Author One"]
    assert row["year"] == 2019
    assert row["source"] == "OpenAIRE"
