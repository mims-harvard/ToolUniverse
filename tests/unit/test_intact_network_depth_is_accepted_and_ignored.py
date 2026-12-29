"""intact_get_interaction_network answered a 2-hop request with the 1-hop list.

``depth`` was declared ("1 for direct interactions only, 2 for 2-hop network"),
constrained to 1-3 and schema-validated, but no line of intact_tool.py ever read
it. Live on origin/main, depth=1, depth=2 and depth=3 built the identical EBI
Search request and returned byte-identical data for P04637, reported as a
success -- so a caller asking for the neighbours of TP53's neighbours was
handed TP53's direct partners instead.

The records come from EBI Search's intact-interactions index, which holds one
interaction per document and offers no graph traversal, so there is nothing to
forward the value to. The request is now refused with the reason and a recipe,
and the one-hop scope is stated in the answer's note.
"""

import json
import os
from unittest.mock import MagicMock

from tooluniverse.intact_tool import IntActRESTTool

_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src",
    "tooluniverse",
    "data",
    "intact_tools.json",
)


def _network_config():
    with open(_CONFIG) as fh:
        for tool in json.load(fh):
            if tool["name"] == "intact_get_interaction_network":
                return tool
    raise AssertionError("intact_get_interaction_network is not in intact_tools.json")


def _tool():
    return IntActRESTTool(
        {"name": "intact_get_interaction_network", "fields": {}, "parameter": {}}
    )


def _response(n=3, total=900):
    response = MagicMock()
    response.json.return_value = {
        "hitCount": total,
        "entries": [
            {"id": f"EBI-{i}", "source": "intact", "fields": {}} for i in range(n)
        ],
    }
    response.url = "https://example.test/intact"
    response.status_code = 200
    return response


def test_a_two_hop_request_is_refused_instead_of_answered_with_one_hop():
    tool = _tool()
    tool.session.get = MagicMock(return_value=_response())

    result = tool.run({"identifier": "P04637", "depth": 2, "limit": 3})

    assert result["status"] == "error"
    assert "2-hop" in result["error"]
    # Nothing was asked of the service: the refusal is not a failed call.
    assert tool.session.get.call_count == 0


def test_the_refusal_names_the_way_to_expand_the_network():
    result = _tool().run({"identifier": "P04637", "depth": 3})

    assert result["status"] == "error"
    assert "depth=1" in result["error"]
    assert "each partner" in result["error"]


def test_depth_one_is_answered_and_says_it_is_one_hop():
    tool = _tool()
    tool.session.get = MagicMock(return_value=_response())

    result = tool._use_ebi_search(
        {"identifier": "P04637", "depth": 1, "limit": 3},
        "intact_get_interaction_network",
    )

    assert result["status"] == "success"
    assert "one-hop" in result["metadata"]["note"]


def test_the_schema_no_longer_advertises_a_depth_it_cannot_reach():
    depth = _network_config()["parameter"]["properties"]["depth"]

    assert depth["maximum"] == 1
    assert "Only depth=1 is supported" in depth["description"]
