"""OpenNIH: the matching surface the request picks, and the page it returns.

Two things the wrapper never asked the service for, measured live 2026-12-29
against https://mcp.opennih.org/mcp:

* ``topic_trend`` takes a ``mode`` of ``terms`` (the server default) or
  ``title``. The config declared no ``mode``, so every call went out on
  ``terms`` -- matching NIH's TERM list -- while the tool's own description said
  "using title-keyword matching" and its ``query`` said "Topic words to match in
  grant titles". The two surfaces disagree completely in both directions:
  'base editing' FY2016-2019 answers 0,0,0,0 grants on terms and 4,5,7,13 on
  title; 'organ-on-a-chip' FY2018-2021 answers 42,59,77,84 on terms and 1,0,0,1
  on title. A caller reading the description got the other question's answer,
  and on an un-termed topic got a flat zero line that reads as no funding.
* ``search`` takes ``limit`` (1-50, default 20) and ``offset`` (0-10000). The
  config declared neither, and the response carries no total, no page size and
  no next offset: 'cancer immunotherapy' returned exactly 20 citations with
  nothing marking them as a page.

These assert on the generated wrapper signature -- which is what a Python or
MCP caller can actually pass -- and on the paging metadata the handler now adds.
Both fail on origin/main.
"""

import json
import re
from pathlib import Path

import pytest

from tooluniverse.opennih_tool import OpenNIHTool

pytestmark = pytest.mark.unit

_REPO = Path(__file__).parents[2]
_CONFIG = _REPO / "src/tooluniverse/data/opennih_tools.json"
_WRAPPERS = _REPO / "src/tooluniverse/tools"


def _config(name):
    return next(
        item for item in json.loads(_CONFIG.read_text()) if item["name"] == name
    )


def _wrapper_signature(name):
    source = (_WRAPPERS / f"{name}.py").read_text()
    match = re.search(rf"def {name}\((.*?)\n\) ->", source, re.S)
    assert match, f"no generated signature for {name}"
    return match.group(1)


def _tool(name, response):
    tool = OpenNIHTool(_config(name))
    tool._make_mcp_request = lambda method, params: {
        "structuredContent": response,
        "content": [],
    }
    return tool


def test_topic_trend_lets_the_caller_pick_the_matching_surface():
    mode = _config("OpenNIH_topic_trend")["parameter"]["properties"]["mode"]
    assert mode["enum"] == ["terms", "title"]
    assert mode["default"] == "terms"
    assert "mode: Optional[str]" in _wrapper_signature("OpenNIH_topic_trend")


def test_topic_trend_no_longer_claims_it_matches_titles():
    config = _config("OpenNIH_topic_trend")
    description = config["description"]
    # The surface actually requested by default is the NIH term list, and the
    # description has to name both surfaces rather than only the one it does not
    # use. The pre-fix text said "using title-keyword matching" outright.
    assert "using title-keyword matching" not in description
    assert "mode='terms'" in description and "mode='title'" in description
    assert "NIH TERM list" in description
    query = config["parameter"]["properties"]["query"]["description"]
    assert query != "Topic words to match in grant titles."


def test_topic_trend_declares_which_surface_answered():
    meta = _config("OpenNIH_topic_trend")["return_schema"]["oneOf"][0]["properties"][
        "meta"
    ]["properties"]
    assert "mode" in meta and "mode_label" in meta


def test_the_mode_argument_reaches_the_service():
    sent = {}
    tool = OpenNIHTool(_config("OpenNIH_topic_trend"))

    def capture(method, params):
        sent.update(params)
        return {"structuredContent": {"meta": {"mode": "title"}, "data": []}}

    tool._make_mcp_request = capture
    tool.run({"query": "base editing", "mode": "title"})
    assert sent["arguments"]["mode"] == "title"


def test_search_says_a_page_is_a_page():
    rows = [{"id": f"1R01CA{i:06d}-01", "title": f"t{i}"} for i in range(20)]
    result = _tool("OpenNIH_search", {"results": rows}).run(
        {"query": "cancer immunotherapy"}
    )
    metadata = result["data"]["metadata"]
    assert metadata["returned"] == 20
    assert metadata["limit"] == 20
    assert metadata["offset"] == 0
    # The endpoint reports no total, so claiming one would be an invention.
    assert metadata["total_results"] is None
    assert metadata["has_more"] is True
    assert metadata["next_offset"] == 20
    assert "reports no total" in metadata["paging_note"]


def test_search_marks_a_short_page_as_the_end():
    rows = [{"id": "1R01CA000001-01", "title": "t"}]
    result = _tool("OpenNIH_search", {"results": rows}).run(
        {"query": "a very specific grant", "limit": 50, "offset": 100}
    )
    metadata = result["data"]["metadata"]
    assert metadata["has_more"] is False
    assert metadata["next_offset"] is None
    assert metadata["offset"] == 100


def test_search_accepts_the_paging_arguments_the_service_takes():
    properties = _config("OpenNIH_search")["parameter"]["properties"]
    assert properties["limit"]["maximum"] == 50
    assert properties["offset"]["maximum"] == 10000
    signature = _wrapper_signature("OpenNIH_search")
    assert "limit: Optional[int]" in signature and "offset: Optional[int]" in signature


def test_search_paging_metadata_is_only_added_to_search():
    """A sibling operation's envelope must not grow a page it never had."""
    result = _tool("OpenNIH_funding_trend", {"data": [{"fiscal_year": 2020}]}).run({})
    assert "metadata" not in result["data"]


@pytest.mark.parametrize(
    "tool_name, parameter",
    [
        ("OpenNIH_institution_concentration", "ic"),
        ("OpenNIH_institution_concentration", "combine_families"),
        ("OpenNIH_rank_institutions", "institution"),
        ("OpenNIH_rank_institutions", "institution_ids"),
        ("OpenNIH_rank_institutions", "combine_families"),
        ("OpenNIH_search_grants", "new_grants_only"),
    ],
)
def test_filters_the_service_accepts_are_offered_to_the_caller(tool_name, parameter):
    """Each is a filter the upstream tools/list declares and the config omitted.

    ``ic`` scopes a concentration measure to one Institute (NCI FY2020-2023:
    gini 0.786 over 1 of 76 ICs); ``combine_families`` decides whether a
    university and its hospitals are one body, which moves every concentration
    and ranking figure; ``institution``/``institution_ids`` keep an
    institution's position in the full 1,225-row ranking (Harvard Medical
    School is rank 59), which paging alone cannot find; ``new_grants_only``
    separates new awards from renewals.
    """
    assert parameter in _config(tool_name)["parameter"]["properties"]
    assert parameter in _wrapper_signature(tool_name)
