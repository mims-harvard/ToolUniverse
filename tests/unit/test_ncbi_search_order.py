"""NCBI Gene and MedGen searches ask for the best match first.

NCBI's own default is newest first: "TP53" listed ten new gene records of other
species out of 13,086 and not human TP53, "marfan syndrome" not Marfan syndrome.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import ToolUniverse

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "tool,arguments",
    [
        ("NCBIGene_search", {"term": "TP53"}),
        ("MedGen_search_conditions", {"query": "marfan syndrome"}),
    ],
)
def test_best_match_first(tool, arguments):
    tu = ToolUniverse()
    tu.load_tools(include_tools=[tool])
    reply = MagicMock(status_code=200, headers={})
    reply.json.return_value = {"esearchresult": {"idlist": [], "count": "0"}}
    with (
        patch("requests.sessions.Session.request", return_value=reply) as request,
        patch("requests.api.request", request),
    ):
        tu.run_one_function({"name": tool, "arguments": arguments}, use_cache=False)
    sent = [c for c in request.call_args_list if "esearch" in str(c)]
    assert sent and "'sort': 'relevance'" in str(sent[0])
