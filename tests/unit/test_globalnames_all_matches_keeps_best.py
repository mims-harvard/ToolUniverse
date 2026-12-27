"""GlobalNames_verify must still report the best match when all_matches=true,
and surface the classification ids and the data source's short title.

Measured live against https://verifier.globalnames.org/api/v1 :

- With ``withAllMatches: true`` the API drops ``bestResult`` entirely and
  returns only ``results`` (sorted best-first), and it omits
  ``dataSourcesNum``. The wrapper read ``bestResult`` alone, so every primary
  field -- matched_name, current_name, taxonomic_status, is_synonym,
  data_source, outlink, classification -- came back null on a
  ``status: success`` response, and ``num_data_sources`` was null too. The
  tool's description promises "the best match ... for each name"; requesting
  the alternatives silently voided it. For "Felis concolor" the best match is
  the synonym of Puma concolor, which the all_matches response did not report.
- ``bestResult.classificationIds`` -- the numeric handle to each rank,
  running parallel to the classification_path and classification_ranks the
  wrapper already returned -- was dropped.
- ``data_sources`` dropped ``titleShort`` ("ITIS"), which is exactly what
  GlobalNames_verify reports as ``data_source``, so a verify result could not
  be joined back to the source list, and the list could not be searched by it.

The all_matches fixture below mirrors the real shape (no ``bestResult`` key).
The test fails on the pre-fix wrapper (null primary fields, missing keys) and
on the pre-fix return_schema (classification_ids / title_short undeclared).
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.globalnames_tool import GlobalNamesTool

pytestmark = pytest.mark.unit

VERIFY_CONFIG = {
    "type": "GlobalNamesTool",
    "name": "GlobalNames_verify",
    "description": "Reconcile scientific names",
    "parameter": {
        "type": "object",
        "properties": {
            "names": {"type": "string"},
            "all_matches": {"type": "boolean"},
        },
        "required": ["names"],
    },
    "fields": {"operation": "verify"},
}

SOURCES_CONFIG = {
    "type": "GlobalNamesTool",
    "name": "GlobalNames_data_sources",
    "description": "List data sources",
    "parameter": {"type": "object", "properties": {"query": {"type": "string"}}},
    "fields": {"operation": "data_sources"},
}


def _result(ds_id, ds_title, matched, current, synonym):
    return {
        "dataSourceId": ds_id,
        "dataSourceTitleShort": ds_title,
        "matchType": "Exact",
        "recordId": f"rec-{ds_id}",
        "outlink": f"https://example.test/{ds_id}",
        "matchedName": matched,
        "matchedCanonicalFull": matched.split(" Linn")[0],
        "currentName": current,
        "currentCanonicalFull": current.split(" (")[0],
        "taxonomicStatus": "Synonym" if synonym else "Accepted",
        "isSynonym": synonym,
        "classificationPath": "Animalia|Chordata|Mammalia|Carnivora|Felidae|Puma",
        "classificationRanks": "kingdom|phylum|class|order|family|genus",
        "classificationIds": "CS5HF|N|CH2|8V4V3|8V4V5|LG",
        "editDistance": 0,
    }


def _all_matches_payload():
    # Shape returned when withAllMatches=true: NO bestResult, NO dataSourcesNum.
    return {
        "metadata": {"namesNumber": 1},
        "names": [
            {
                "name": "Felis concolor",
                "matchType": "Exact",
                "results": [
                    _result(
                        1,
                        "Catalogue of Life",
                        "Felis concolor Linnaeus, 1771",
                        "Puma concolor (Linnaeus, 1771)",
                        True,
                    ),
                    _result(
                        11,
                        "GBIF",
                        "Felis concolor Linnaeus, 1771",
                        "Puma concolor (Linnaeus, 1771)",
                        True,
                    ),
                ],
            }
        ],
    }


def _mock_requests(payload, method="post"):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    requests_mod = MagicMock()
    getattr(requests_mod, method).return_value = response
    import requests as real_requests

    requests_mod.exceptions = real_requests.exceptions
    return requests_mod, response


def test_all_matches_still_reports_the_best_match():
    requests_mod, _ = _mock_requests(_all_matches_payload())
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run(
            {"names": "Felis concolor", "all_matches": True}
        )
    assert result["status"] == "success"
    row = result["data"][0]
    # The primary best match must be populated, not voided by all_matches.
    assert row["matched_name"] == "Felis concolor Linnaeus, 1771"
    assert row["current_name"] == "Puma concolor (Linnaeus, 1771)"
    assert row["is_synonym"] is True
    assert row["data_source"] == "Catalogue of Life"
    assert row["taxonomic_status"] == "Synonym"
    assert row["outlink"] == "https://example.test/1"
    # dataSourcesNum is absent in this mode; recovered from the result count.
    assert row["num_data_sources"] == 2
    # And the alternatives are still attached.
    assert {m["data_source"] for m in row["all_matches"]} == {
        "Catalogue of Life",
        "GBIF",
    }


def test_classification_ids_reach_the_caller():
    requests_mod, _ = _mock_requests(_all_matches_payload())
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        result = GlobalNamesTool(dict(VERIFY_CONFIG)).run(
            {"names": "Felis concolor", "all_matches": True}
        )
    row = result["data"][0]
    assert "classification_ids" in row
    assert row["classification_ids"] == "CS5HF|N|CH2|8V4V3|8V4V5|LG"
    # Aligned with the rank names already returned.
    assert len(row["classification_ids"].split("|")) == len(
        row["classification_ranks"].split("|")
    )


def _sources_payload():
    return [
        {
            "id": 3,
            "title": "Integrated Taxonomic Information SystemITIS",
            "titleShort": "ITIS",
            "recordCount": 900000,
            "curation": "Curated",
            "isOutlinkReady": True,
            "updatedAt": "2026-01-01",
        },
        {
            "id": 1,
            "title": "Catalogue of Life",
            "titleShort": "Catalogue of Life",
            "recordCount": 5432444,
            "curation": "Curated",
            "isOutlinkReady": True,
            "updatedAt": "2026-10-26",
        },
    ]


def test_data_sources_surface_short_title_and_search_by_it():
    requests_mod, _ = _mock_requests(_sources_payload(), method="get")
    with patch("tooluniverse.globalnames_tool.requests", requests_mod):
        # Searching by the SHORT title (what verify reports) must find it.
        result = GlobalNamesTool(dict(SOURCES_CONFIG)).run({"query": "ITIS"})
    assert result["status"] == "success"
    assert len(result["data"]) == 1
    row = result["data"][0]
    assert row["title_short"] == "ITIS"
    assert row["title"] == "Integrated Taxonomic Information SystemITIS"


def test_return_schemas_declare_the_restored_fields():
    path = (
        Path(__file__).resolve().parents[2]
        / "src"
        / "tooluniverse"
        / "data"
        / "globalnames_tools.json"
    )
    tools = {t["name"]: t for t in json.loads(path.read_text())}

    def _success_props(name):
        schema = tools[name]["return_schema"]
        branch = [
            b
            for b in schema["oneOf"]
            if "error" not in (b.get("properties") or {})
        ][0]
        return branch["items"]["properties"]

    assert "classification_ids" in _success_props("GlobalNames_verify")
    assert "title_short" in _success_props("GlobalNames_data_sources")


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
