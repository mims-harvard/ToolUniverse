from tooluniverse.openaire_tool import OpenAIRETool


def _tool():
    return OpenAIRETool({"name": "OpenAIRE_search_publications"})


def test_normalize_current_entity_schema_and_singleton_shapes():
    payload = {
        "response": {
            "results": {
                "result": {
                    "metadata": {
                        "oaf:entity": {
                            "oaf:result": {
                                "title": [
                                    {"$": "Primary title"},
                                    {"$": "normalized title"},
                                ],
                                "creator": {"$": "Dmitriy Sonkin"},
                                "dateofacceptance": {"$": "2015-10-22"},
                                "pid": {
                                    "@classid": "doi",
                                    "$": "10.7554/elife.10279",
                                },
                                "children": {
                                    "instance": {
                                        "webresource": {
                                            "url": {"$": "https://example.org/a&amp;b"}
                                        }
                                    }
                                },
                            }
                        }
                    }
                }
            }
        }
    }

    result = _tool()._normalize(payload, "publications")

    # Assert the normalization this test was written for -- the singleton /
    # list shapes for title, creator, date, pid and the url &amp; unescape --
    # by key, so the row may also carry the newer surfaced fields.
    assert len(result) == 1
    row = result[0]
    assert row["title"] == "Primary title"
    assert row["authors"] == ["Dmitriy Sonkin"]
    assert row["year"] == 2015
    assert row["doi"] == "10.7554/elife.10279"
    assert row["url"] == "https://example.org/a&b"
    assert row["type"] == "publications"
    assert row["source"] == "OpenAIRE"
    # This payload carries no description/bestaccessright/subject/language/
    # measure, so the surfaced fields take their absent-value defaults; a
    # missing citation measure is None, not 0.
    assert row["abstract"] is None
    assert row["access_right"] is None
    assert row["language"] is None
    assert row["subjects"] == []
    assert row["citation_count"] is None


def test_normalize_lists_and_falls_back_to_doi_url():
    payload = {
        "response": {
            "results": {
                "result": [
                    {
                        "metadata": {
                            "oaf:entity": {
                                "oaf:result": {
                                    "title": {"$": "CRISPR paper"},
                                    "creator": [
                                        {"$": "Author One"},
                                        {"$": "Author Two"},
                                    ],
                                    "dateofacceptance": {"$": "2020"},
                                    "pid": [
                                        {"@classid": "pmid", "$": 123},
                                        {
                                            "@classid": "doi",
                                            "$": "10.1000/test",
                                        },
                                    ],
                                }
                            }
                        }
                    }
                ]
            }
        }
    }

    result = _tool()._normalize(payload, "publications")[0]

    assert result["title"] == "CRISPR paper"
    assert result["authors"] == ["Author One", "Author Two"]
    assert result["year"] == 2020
    assert result["doi"] == "10.1000/test"
    assert result["url"] == "https://doi.org/10.1000/test"


def test_normalize_retains_legacy_direct_oaf_result_shape():
    payload = {
        "response": {
            "results": {
                "result": [
                    {
                        "metadata": {
                            "oaf:result": {
                                "title": {"$": "Legacy title"},
                            }
                        }
                    }
                ]
            }
        }
    }

    result = _tool()._normalize(payload, "datasets")[0]

    assert result["title"] == "Legacy title"
    assert result["type"] == "datasets"


def test_a_doi_held_by_an_instance_is_returned():
    instance = {
        "alternateidentifier": [
            {"@classid": "doi", "$": "10.1371/journal.pone.0233563"}
        ]
    }
    record = {"title": {"$": "T"}, "children": {"instance": [{}, instance]}}
    payload = {
        "response": {
            "results": {"result": {"metadata": {"oaf:entity": {"oaf:result": record}}}}
        }
    }

    result = _tool()._normalize(payload, "publications")[0]

    assert result["doi"] == "10.1371/journal.pone.0233563"
    assert result["url"] == "https://doi.org/10.1371/journal.pone.0233563"
