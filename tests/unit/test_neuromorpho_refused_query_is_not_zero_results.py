"""A NeuroMorpho query the index refused must not be reported as no results.

NeuroMorpho answers a query naming a field it does not have with HTTP 200 and
a body that carries only ``{"status": 500, "error": ..., "message": "...
undefined field brain_region ..."}``. Reading the rows alone turned that into
"success, 0 results, result_set_complete: true" -- and the two NeuroMorpho
indexes spell the same thing differently (neurons 'brain_region',
publications 'brainRegion'), so this is the mistake a caller actually makes.
Network access is mocked.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse.neuromorpho_tool import NeuroMorphoTool

pytestmark = pytest.mark.unit

ROOT = Path(__file__).parents[2]
CONFIGS = {
    item["name"]: item
    for item in json.loads(
        (ROOT / "src/tooluniverse/data/neuromorpho_tools.json").read_text()
    )
}

_NEURON_FIELDS = {"Neuron Fields": ["species", "brain_region", "cell_type"]}
_LITERATURE_FIELDS = {
    "Literature Fields": ["species", "brainRegion", "cellType", "journal"]
}


def _ok(body):
    response = Mock()
    response.status_code = 200
    response.json.return_value = body
    response.raise_for_status.return_value = None
    return response


def _undefined_field(field):
    return {
        "status": 500,
        "error": "Internal Server Error",
        "message": (
            "Error from server at http://localhost:8983/solr: undefined field "
            f"{field}; nested exception is org.apache.solr.client.solrj.impl."
            f"HttpSolrClient$RemoteSolrException: undefined field {field}"
        ),
        "path": "/api/literature/select",
    }


def test_literature_search_with_a_neuron_field_is_an_error_naming_the_field():
    tool = NeuroMorphoTool(CONFIGS["NeuroMorpho_search_literature"])
    with patch("tooluniverse.neuromorpho_tool.requests.get") as get:
        get.side_effect = [
            _ok(_undefined_field("brain_region")),
            _ok(_LITERATURE_FIELDS),
        ]
        result = tool.run({"query_field": "brain_region", "query_value": "hippocampus"})

    assert result["status"] == "error"
    assert "brain_region" in result["error"]
    # The caller is told which fields do exist for publications.
    assert "brainRegion" in result["error"]
    assert result["parameter"] == "query_field"


def test_neuron_search_with_an_unknown_filter_field_is_refused():
    tool = NeuroMorphoTool(CONFIGS["NeuroMorpho_search_neurons"])
    with patch("tooluniverse.neuromorpho_tool.requests.get") as get:
        get.side_effect = [_ok(_undefined_field("bogusfield")), _ok(_NEURON_FIELDS)]
        result = tool.run(
            {
                "query_field": "species",
                "query_value": "mouse",
                "filter_field": "bogusfield",
                "filter_value": "x",
            }
        )

    assert result["status"] == "error"
    assert result["parameter"] == "filter_field"


def test_field_values_for_an_unknown_field_is_refused():
    """The /fields route reports the same cause as a Solr stats URL."""
    tool = NeuroMorphoTool(CONFIGS["NeuroMorpho_get_field_values"])
    body = {
        "status": 500,
        "error": "Internal Server Error",
        "message": (
            "Server returned HTTP response code: 400 for URL: "
            "http://localhost:8983/solr/neuron/select?stats.field=brainRegion"
            "&stats=true&stats.calcdistinct=true&indent=on&q=*:*&rows=0&wt=json"
        ),
        "path": "/api/neuron/fields/brainRegion",
    }
    with patch("tooluniverse.neuromorpho_tool.requests.get") as get:
        get.side_effect = [_ok(body), _ok(_NEURON_FIELDS)]
        result = tool.run({"field_name": "brainRegion"})

    assert result["status"] == "error"
    assert "brainRegion" in result["error"]
    assert "brain_region" in result["error"]


def test_a_real_empty_page_is_still_a_success():
    """An answer with rows (or none) and a page block stays a success."""
    tool = NeuroMorphoTool(CONFIGS["NeuroMorpho_search_neurons"])
    with patch("tooluniverse.neuromorpho_tool.requests.get") as get:
        get.return_value = _ok(
            {
                "_embedded": {"neuronResources": []},
                "page": {
                    "size": 20,
                    "totalElements": 0,
                    "totalPages": 0,
                    "number": 0,
                },
            }
        )
        result = tool.run({"query_field": "species", "query_value": "mouse"})

    assert result["status"] == "success"
    assert result["metadata"]["total_results"] == 0
