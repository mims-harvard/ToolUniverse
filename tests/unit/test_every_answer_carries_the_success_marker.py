"""Two tools returned a whole answer without marking it a success.

``iNaturalist_get_taxon`` and ``odphp_outlink_fetch`` each returned
``{"data"/"results": ..., "metadata": ...}`` with no ``status`` key, while
every sibling operation of the same tool class returned ``"status":
"success"`` and both tools' own declared return schemas name the field. A
caller that reads ``result["status"]`` -- which is how a failure is told from
an answer everywhere else in ToolUniverse -- saw nothing and could not tell
the two apart.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

DATA = Path(__file__).parent.parent.parent / "src" / "tooluniverse" / "data"


def _config(filename, name):
    tools = json.loads((DATA / filename).read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def test_inaturalist_get_taxon_marks_its_answer_a_success():
    from tooluniverse.inaturalist_tool import INaturalistTool

    tool = INaturalistTool(_config("inaturalist_tools.json", "iNaturalist_get_taxon"))
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "results": [
            {
                "id": 41482,
                "name": "Tursiops truncatus",
                "preferred_common_name": "Common Bottlenose Dolphin",
                "rank": "species",
                "observations_count": 26952,
                "is_active": True,
                "ancestors": [],
            }
        ]
    }
    with patch("requests.get", return_value=response):
        result = tool.run({"taxon_id": 41482})
    assert result.get("status") == "success", result
    assert result["data"]["name"] == "Tursiops truncatus"


def test_odphp_outlink_fetch_marks_its_answer_a_success():
    from tooluniverse.odphp_tool import ODPHPOutlinkFetch

    tool = ODPHPOutlinkFetch(_config("odphp_tools.json", "odphp_outlink_fetch"))
    response = MagicMock()
    response.status_code = 200
    response.headers = {"Content-Type": "application/json"}
    response.text = '{"Result": {"Total": 1}}'
    response.content = response.text.encode()
    response.raise_for_status.return_value = None
    with patch("requests.get", return_value=response):
        result = tool.run(
            {
                "urls": [
                    "https://odphp.health.gov/myhealthfinder/api/v4/itemlist.json"
                ],
                "max_chars": 2000,
            }
        )
    assert result.get("status") == "success", result
    assert len(result["results"]) == 1


@pytest.mark.parametrize(
    "filename,name",
    [
        ("inaturalist_tools.json", "iNaturalist_get_taxon"),
        ("odphp_tools.json", "odphp_outlink_fetch"),
    ],
)
def test_the_declared_schema_names_the_marker(filename, name):
    assert '"status"' in json.dumps(_config(filename, name)["return_schema"])
