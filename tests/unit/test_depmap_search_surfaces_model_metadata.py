"""Guard: DepMap_search_cell_lines surfaces the model metadata the
/search/models endpoint already returns inline (model type, growth
properties, mutational burden, ploidy and data_available), not just the id
and name.

Red on origin/main: the wrapper emitted only {model_id, model_name,
exact_match} per hit and discarded every other attribute, while the tool's
description promised "cancer types" that this endpoint does not even carry.
The attributes are the identical set DepMap_get_cell_lines surfaces, returned
in the same response at no extra request.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest

from tooluniverse.depmap_tool import DepMapTool

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).parents[2]

_AVAIL = (
    "crispr_ko",
    "expression",
    "mutations",
    "rnaseq",
    "cnv",
    "methylation",
    "proteomics",
    "fusions",
    "drugs",
)


def _config(name):
    configs = json.loads(
        (_ROOT / "src/tooluniverse/data/depmap_tools.json").read_text()
    )
    return next(config for config in configs if config["name"] == name)


def _search_response():
    # A /search/models hit carries the same attribute set as a /models list
    # item.
    attributes = {
        "names": ["A549", "NCI-A549"],
        "model_type": "Cell Line",
        "growth_properties": "Adherent",
        "model_treatment": None,
        "mutations_per_mb": 39.18,
        "ploidy_wes": 2.76,
        "ploidy_wgs": None,
        "ploidy": 2.76,
        "pmed": "12345678",
        "doi": "10.1000/x",
        "comment": None,
        "commercial_available": True,
    }
    attributes.update({f"{key}_available": True for key in _AVAIL})
    attributes["crispr_ko_available"] = False  # make at least one differ
    return {"data": [{"id": "SIDM00903", "attributes": attributes}]}


def _resp(body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = body
    r.raise_for_status = MagicMock()
    return r


def test_search_cell_lines_surfaces_model_metadata_and_assay_availability():
    tool = DepMapTool(_config("DepMap_search_cell_lines"))
    with patch(
        "tooluniverse.depmap_tool.requests.get", return_value=_resp(_search_response())
    ):
        result = tool.run({"query": "A549"})

    assert result["status"] == "success"
    hit = result["data"]["cell_lines"][0]

    assert hit["model_id"] == "SIDM00903"
    assert hit["model_name"] == "A549"
    assert hit["exact_match"] is True
    # Metadata the endpoint returns inline and the old wrapper discarded.
    assert hit["model_type"] == "Cell Line"
    assert hit["growth_properties"] == "Adherent"
    assert hit["mutations_per_mb"] == 39.18
    assert hit["model_names"] == ["A549", "NCI-A549"]
    # data_available is the question a target-validation screen starts from.
    assert set(hit["data_available"]) == set(_AVAIL)
    assert hit["data_available"]["crispr_ko"] is False
    assert hit["data_available"]["expression"] is True

    jsonschema.validate(
        result["data"],
        _config("DepMap_search_cell_lines")["return_schema"]["properties"]["data"],
    )


def test_search_cell_lines_description_does_not_promise_cancer_type_inline():
    # This endpoint has no tissue/cancer_type field; the description must not
    # claim it returns one, and must point at DepMap_get_cell_line instead.
    description = _config("DepMap_search_cell_lines")["description"]
    assert "with IDs and cancer types" not in description
    assert "DepMap_get_cell_line" in description
