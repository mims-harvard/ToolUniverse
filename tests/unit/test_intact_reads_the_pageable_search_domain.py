"""IntAct read EBI Search's `intact` domain, which cannot serve an offset.

Measured live on 2026-12-28 for P04637 (942 hits in both domains):

    ws/rest/intact               start=0/1/5   -> HTTP 200
                                 start=20/25/50 -> HTTP 500
                                 {"diagnostics":{"message":"Internal server error..."}}
    ws/rest/intact-interactions  start=0/25/50/100/500/900 -> HTTP 200, and each
                                 page holds exactly the rows at that offset of the
                                 whole 942-entry list
                                 start=1000    -> HTTP 400 (the documented ceiling)

The two domains answer the same hitCount for every query tried (BRCA1 1432,
P04637 942, TP53 1755, insulin 6620) and the same entry shape, and the `intact`
domain already labels every entry it serves "source": "intact-interactions".

Fully offline: `requests.Session.get` is patched and the URL it was given is
what is asserted.
"""

import json
from pathlib import Path

import pytest
from unittest.mock import MagicMock

from tooluniverse.intact_tool import IntActRESTTool

pytestmark = pytest.mark.unit

DATA = Path(__file__).resolve().parents[2] / "src" / "tooluniverse" / "data"

PAGEABLE = "https://www.ebi.ac.uk/ebisearch/ws/rest/intact-interactions"


def _response(n=25, total=942):
    response = MagicMock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.headers = {"content-type": "application/json"}
    response.json.return_value = {
        "hitCount": total,
        "entries": [
            {
                "id": f"EBI-366083-EBI-{i}",
                "source": "intact-interactions",
                "fields": {"name": [f"TP53-X{i}"]},
            }
            for i in range(n)
        ],
    }
    response.url = PAGEABLE
    return response


@pytest.mark.parametrize(
    "tool_name, arguments",
    [
        ("intact_search_interactions", {"query": "P04637"}),
        ("intact_get_interactions", {"identifier": "P04637"}),
        ("intact_get_interactions_by_organism", {"taxid": "9606"}),
    ],
)
def test_the_request_goes_to_the_domain_that_can_page(tool_name, arguments):
    """The domain is read out of the request the tool actually made."""
    tool = IntActRESTTool({"name": tool_name, "type": "IntActRESTTool", "fields": {}})
    tool.session.get = MagicMock(return_value=_response())

    result = tool.run(dict(arguments))

    assert result["status"] == "success"
    url = tool.session.get.call_args.args[0]
    assert url == PAGEABLE, f"{tool_name} queried {url}"
    # The old domain is a 500 for any start >= 20 and must not be reached.
    assert not url.endswith("/intact")


def test_the_config_endpoint_names_the_same_domain():
    """intact_tools.json carried the un-pageable domain in `fields.endpoint`."""
    configs = json.loads((DATA / "intact_tools.json").read_text())
    endpoints = [
        t["fields"]["endpoint"]
        for t in configs
        if "ebisearch" in str(t.get("fields", {}).get("endpoint", ""))
    ]
    assert endpoints, "no IntAct tool names an EBI Search endpoint any more"
    for endpoint in endpoints:
        assert endpoint == PAGEABLE


def test_the_thousand_entry_ceiling_is_still_disclosed():
    """start=1000 is a 400 on the new domain too, and callers are told so."""
    tool = IntActRESTTool(
        {"name": "intact_search_interactions", "type": "IntActRESTTool", "fields": {}}
    )
    tool.session.get = MagicMock(return_value=_response())

    result = tool.run({"query": "P04637", "max": 25, "first": 1500})

    assert result["status"] == "error"
    assert "1000" in result["error"]
    assert tool.session.get.call_args_list == []
