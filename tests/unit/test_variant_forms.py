"""gnomAD and MyVariant tools take a variant as rsID or as genomic HGVS.

gnomAD answered both with "Invalid variant ID"; MyVariant's search read
"chr7:g.140453136A>T" as a search in a field called chr7 and found 0 records.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.mygene_tool import MyVariantTool

pytestmark = pytest.mark.unit


def _gnomad(variant, reply):
    tu = ToolUniverse()
    tu.load_tools(include_tools=["gnomad_get_variant"])
    answer = MagicMock(status_code=200)
    answer.json.return_value = reply
    with patch("requests.Session.post", return_value=answer) as post:
        result = tu.run_one_function(
            {"name": "gnomad_get_variant", "arguments": {"variant_id": variant}},
            use_cache=False,
        )
    return result, post.call_args.kwargs["json"]


FOUND = {"data": {"variant": {"variant_id": "7-140753336-A-T"}}}


def test_gnomad_is_asked_by_rsid():
    result, sent = _gnomad("rs113488022", FOUND)
    assert "rsid: $variantId" in sent["query"]
    assert "variantId: $variantId" not in sent["query"]
    assert result["status"] == "success"


@pytest.mark.parametrize("given", ["chr7:g.140753336A>T", "7-140753336-A-T"])
def test_gnomad_is_asked_by_position(given):
    _, sent = _gnomad(given, FOUND)
    assert sent["variables"]["variantId"] == "7-140753336-A-T"
    assert "variantId: $variantId" in sent["query"]


@pytest.mark.parametrize(
    "message,advice",
    [
        ("Multiple variants found, query using variant ID", "gnomad_search_variants"),
        ("Invalid variant ID", "7-140753336-A-T"),
    ],
)
def test_gnomad_errors_say_what_to_pass(message, advice):
    result, _ = _gnomad("rs334", {"errors": [{"message": message}]})
    assert advice in result["error"] and "rs334" in result["error"]


@pytest.mark.parametrize(
    "query,sent",
    [
        ("chr7:g.140453136A>T", '_id:"chr7:g.140453136A>T"'),
        ("chr13:g.32914438del", '_id:"chr13:g.32914438del"'),
        ("chr7:140453136-140453137", "chr7:140453136-140453137"),
        ("dbnsfp.genename:BRAF", "dbnsfp.genename:BRAF"),
    ],
)
def test_myvariant_query(query, sent):
    tool = MyVariantTool({"name": "t", "fields": {"operation": "query"}})
    with patch("tooluniverse.mygene_tool.requests.get") as get:
        get.return_value.json.return_value = {"hits": [], "total": 0}
        tool.run({"query": query})
    assert get.call_args.kwargs["params"]["q"] == sent
