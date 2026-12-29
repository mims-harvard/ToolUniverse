"""OxO names SNOMED CT ``SCTID``, so the documented 'SNOMEDCT' matched nothing.

``OxO_search_ontology_mappings`` offers 'SNOMEDCT' as an example target_prefix.
The filter was a case-insensitive substring test against OxO's own prefix, and
"snomedct" is not a substring of "sctid", so HP:0001250 -- which OxO maps to
SCTID:39194005 among 40 mappings, confirmed live 2026-12-29 -- came back as a
plain success with zero mappings and nothing to say a filter had removed them.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

from tooluniverse.oxo_tool import OxOTool


_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/oxo_tools.json"
)


def _config(name):
    configs = json.loads(_CONFIG_PATH.read_text())
    return next(config for config in configs if config["name"] == name)


def _response():
    response = Mock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "_embedded": {
            "searchResults": [
                {
                    "queryId": "HP:0001250",
                    "label": "Seizure",
                    "mappingResponseList": [
                        {
                            "curie": "MESH:D012640",
                            "label": "Seizures",
                            "targetPrefix": "MESH",
                            "distance": 1,
                            "sourcePrefixes": ["HP"],
                        },
                        {
                            "curie": "SCTID:39194005",
                            "label": "SCTID:39194005",
                            "targetPrefix": "SCTID",
                            "distance": 2,
                            "sourcePrefixes": ["HP"],
                        },
                    ],
                }
            ]
        }
    }
    return response


def test_snomedct_resolves_to_oxos_own_sctid_prefix():
    tool = OxOTool(_config("OxO_search_ontology_mappings"))
    with patch("tooluniverse.oxo_tool.requests.get", return_value=_response()):
        result = tool.run(
            {"term_ids": "HP:0001250", "distance": 3, "target_prefix": "SNOMEDCT"}
        )

    row = result["data"]["results"][0]
    assert row["mappings_count"] == 1
    assert row["mappings"][0]["curie"] == "SCTID:39194005"
    assert result["metadata"]["target_prefix_resolved_to"] == "sctid"


def test_a_hyphenated_spelling_matches_too():
    tool = OxOTool(_config("OxO_search_ontology_mappings"))
    with patch("tooluniverse.oxo_tool.requests.get", return_value=_response()):
        result = tool.run({"term_ids": "HP:0001250", "target_prefix": "SNOMED-CT"})

    assert result["data"]["results"][0]["mappings_count"] == 1


def test_a_filter_that_matched_nothing_says_what_was_available():
    tool = OxOTool(_config("OxO_search_ontology_mappings"))
    with patch("tooluniverse.oxo_tool.requests.get", return_value=_response()):
        result = tool.run({"term_ids": "HP:0001250", "target_prefix": "OMIM"})

    row = result["data"]["results"][0]
    assert row["mappings_count"] == 0
    assert row["total_mappings_before_filter"] == 2
    assert row["available_target_prefixes"] == ["MESH", "SCTID"]
    assert "OMIM" in row["filter_note"]
