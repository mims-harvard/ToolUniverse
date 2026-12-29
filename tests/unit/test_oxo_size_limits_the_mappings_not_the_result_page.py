"""OxO's ``size`` pages the result set, not the mappings inside it.

Confirmed live on 2026-12-29: /search?ids=HP:0001250&distance=3 answers
page {size: N, totalElements: 1} for every N from 1 to 100 and carries all 40
mappings each time. The tool declared `size` as "maximum number of mappings to
return" and sent it straight through, so a caller asking for 5 got 40 and
`total_mappings` was read off whatever came back.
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


def _response(mapping_count):
    response = Mock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "page": {"size": 1, "totalElements": 1, "totalPages": 1, "number": 0},
        "_embedded": {
            "searchResults": [
                {
                    "queryId": "HP:0001250",
                    "label": "Seizure",
                    "mappingResponseList": [
                        {
                            "curie": f"MESH:D{index:06d}",
                            "label": f"term {index}",
                            "targetPrefix": "MESH",
                            "distance": 2,
                            "sourcePrefixes": ["HP"],
                        }
                        for index in range(mapping_count)
                    ],
                }
            ]
        },
    }
    return response


def test_size_caps_the_mapping_list_and_the_full_count_is_still_reported():
    tool = OxOTool(_config("OxO_get_ontology_mappings"))
    with patch("tooluniverse.oxo_tool.requests.get", return_value=_response(40)):
        result = tool.run({"term_id": "HP:0001250", "distance": 3, "size": 5})

    assert result["status"] == "success"
    assert len(result["data"]["mappings"]) == 5
    assert result["data"]["returned"] == 5
    # The number OxO holds, not the number listed.
    assert result["data"]["total_mappings"] == 40
    assert result["metadata"]["truncated"] is True
    assert "40" in result["metadata"]["truncation_note"]


def test_a_list_shorter_than_size_is_not_reported_as_truncated():
    tool = OxOTool(_config("OxO_get_ontology_mappings"))
    with patch("tooluniverse.oxo_tool.requests.get", return_value=_response(2)):
        result = tool.run({"term_id": "HP:0001250", "distance": 1})

    assert result["data"]["total_mappings"] == 2
    assert result["data"]["returned"] == 2
    assert result["metadata"]["truncated"] is False
    assert "truncation_note" not in result["metadata"]


def test_size_is_not_sent_as_the_result_page_size():
    tool = OxOTool(_config("OxO_get_ontology_mappings"))
    with patch(
        "tooluniverse.oxo_tool.requests.get", return_value=_response(40)
    ) as request:
        tool.run({"term_id": "HP:0001250", "distance": 3, "size": 5})

    params = request.call_args.kwargs["params"]
    assert params["size"] != 5, (
        "OxO applies size to the search-result page, so sending the caller's "
        "mapping cap there limits nothing"
    )
