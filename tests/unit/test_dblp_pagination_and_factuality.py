"""DBLP answers come from its SPARQL service.

The search API at dblp.org answers programs with a browser check, so all three
tools failed on every call. sparql.dblp.org holds the same records.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from tooluniverse import dblp_tool
from tooluniverse.dblp_tool import DBLPTool

pytestmark = pytest.mark.unit

DBLP = "https://dblp.org/rdf/schema#"
PAPER = "https://dblp.org/rec/conf/nips/VaswaniSPUJGKP17"
PREPRINT = "https://dblp.org/rec/journals/corr/VaswaniSPUJGKP17"
TYPE = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"


def _rows(*rows):
    bindings = [
        {k: {"type": "literal", "value": v} for k, v in r.items()} for r in rows
    ]
    return Mock(
        status_code=200,
        text="",
        headers={},
        json=lambda: {"results": {"bindings": bindings}},
    )


def _facts(uri, *pairs):
    return [{"p": uri, "k": k if ":" in k else DBLP + k, "v": v} for k, v in pairs]


MATCHES = _rows(
    {"p": PAPER, "title": "Attention is All you Need.", "year": "2017", "total": "9"},
    {
        "p": PREPRINT,
        "title": "Attention Is All You Need.",
        "year": "2017",
        "total": "9",
    },
)
DETAILS = _rows(
    *_facts(
        PAPER,
        (TYPE, DBLP + "Publication"),
        (TYPE, DBLP + "Inproceedings"),
        ("publishedIn", "NIPS"),
        ("documentPage", "http://papers.nips.cc/paper/7181"),
    ),
    *_facts(
        PREPRINT,
        (TYPE, DBLP + "Article"),
        (TYPE, DBLP + "Informal"),
        ("doi", "https://doi.org/10.48550/ARXIV.1706.03762"),
    ),
)
# Out of order on purpose: SPARQL promises none.
AUTHORS = _rows(
    {
        "p": PAPER,
        "o": "2",
        "name": "Noam Shazeer",
        "who": "https://dblp.org/pid/80/4668",
    },
    {"p": PAPER, "o": "10", "name": "Tenth Author"},
    {
        "p": PAPER,
        "o": "1",
        "name": "Ashish Vaswani",
        "who": "https://dblp.org/pid/26/9012",
    },
)


def _run(answers, arguments, operation="publications"):
    tool = DBLPTool({"name": "DBLP", "fields": {"operation": operation}})
    with (
        patch.object(dblp_tool, "enforce_provider_rate_limit"),
        patch.object(dblp_tool.requests, "post", side_effect=answers) as post,
    ):
        result = tool.run(arguments)
    return result, [c.kwargs["data"]["query"] for c in post.call_args_list]


def test_papers_keep_the_fields_the_search_api_gave():
    papers, sent = _run(
        [MATCHES, DETAILS, AUTHORS],
        {"query": "attention is all you need", "limit": 2, "offset": 2},
    )
    assert "LIMIT 2 OFFSET 2" in sent[0]
    paper, preprint = papers
    assert paper["year"] == 2017
    assert paper["venue"] == "NIPS"
    assert paper["ee"] == "http://papers.nips.cc/paper/7181"
    assert paper["article_type"] == "conference-paper"
    assert paper["authors"] == [
        {"text": "Ashish Vaswani", "@pid": "26/9012"},
        {"text": "Noam Shazeer", "@pid": "80/4668"},
        {"text": "Tenth Author"},
    ]
    assert preprint["doi"] == "10.48550/ARXIV.1706.03762"
    assert preprint["publication_type"] == "Informal and Other Publications"
    page = paper["search_pagination"]
    assert (page["total_matches"], page["has_more"], page["next_offset"]) == (
        9,
        True,
        4,
    )


def test_missing_bibliometric_facts_are_unknown_not_zero():
    paper = _run([MATCHES, DETAILS, AUTHORS], {"query": "attention", "limit": 2})[0][0]
    assert paper["abstract"] is None
    assert paper["citations"] is None
    assert paper["open_access"] is None
    assert paper["publisher"] is None
    assert "citation_count" in paper["unavailable_fields"]


def test_every_word_must_match_and_fields_can_be_named():
    _, sent = _run(
        [_rows()], {"query": 'author:Yann_LeCun net$ self-attention "2017 a|b\\'}
    )
    query = sent[0]
    assert 'contains-word "yann* lecun*"' in query
    assert 'contains-word "net"' in query
    assert 'contains-word "self*"' in query
    assert 'contains-word "attention*"' in query
    assert '"2017"^^xsd:gYear' in query
    # A quote or backslash in the query cannot end the string it sits in.
    phrase = query.split("LCASE(?title), ", 1)[1].split("),", 1)[0]
    assert phrase.count('"') == 2
    assert "\\" not in phrase


@pytest.mark.parametrize("year", ["17", "2015-2017"])
def test_a_year_that_cannot_be_applied_is_refused(year):
    tool = DBLPTool({"name": "DBLP_search_publications"})
    with patch.object(dblp_tool.requests, "post") as post:
        result = tool.run({"query": f"leskovec year:{year}"})
    assert result["status"] == "error"
    assert f"year:{year}" in result["error"]
    post.assert_not_called()


def test_no_match_is_an_empty_list():
    assert _run([_rows()], {"query": "zzzqqq"})[0] == []


def test_authors_keep_the_search_api_shape():
    uri = "https://dblp.org/pid/l/YannLeCun"
    result, _ = _run(
        [
            _rows({"p": uri, "works": "506", "total": "1"}),
            _rows(
                *_facts(
                    uri,
                    ("primaryCreatorName", "Yann LeCun"),
                    ("creatorName", "Yann LeCun"),
                    ("creatorName", "Yann André LeCun"),
                    ("affiliation", "Facebook"),
                    ("note", "award (2018): Turing Award"),
                )
            ),
        ],
        {"query": "yann lecun"},
        "authors",
    )
    (hit,) = result["data"]["result"]["hits"]["hit"]
    info = hit["info"]
    assert info["author"] == "Yann LeCun"
    assert info["url"] == uri
    assert info["publications"] == 506
    assert info["aliases"] == {"alias": ["Yann André LeCun"]}
    assert {"@type": "award", "label": "2018", "text": "Turing Award"} in info["notes"][
        "note"
    ]
    assert result["metadata"]["total_matches"] == 1


def test_venues_keep_the_search_api_shape():
    uri = "https://dblp.org/streams/conf/icml"
    title = "International Conference on Machine Learning (ICML)"
    result, _ = _run(
        [
            _rows({"p": uri, "works": "20", "total": "1"}),
            _rows(
                *_facts(
                    uri,
                    (TYPE, DBLP + "Conference"),
                    ("primaryStreamTitle", title),
                    ("indexPage", "https://dblp.org/db/conf/icml/index"),
                )
            ),
        ],
        {"query": "ICML"},
        "venues",
    )
    info = result["data"]["result"]["hits"]["hit"][0]["info"]
    assert info["venue"] == title
    assert info["acronym"] == "ICML"
    assert info["type"] == "Conference or Workshop"


@pytest.mark.parametrize("operation", ["publications", "authors", "venues"])
def test_a_refusal_is_an_error_not_an_empty_answer(operation):
    refused = Mock(status_code=503, text="", headers={}, reason="Unavailable")
    result, _ = _run([refused], {"query": "x"}, operation)
    assert result["status"] == "error"
    assert "503" in result["error"]


def test_configs_no_longer_send_callers_to_the_blocked_api():
    path = Path(dblp_tool.__file__).parent / "data" / "dblp_tools.json"
    for config in json.loads(path.read_text()):
        assert config["type"] == "DBLPTool"
        assert "endpoint" not in config["fields"]
        assert "fails" not in config["description"]


@pytest.mark.parametrize(
    "argument,value",
    [("limit", v) for v in (0, 1001, True, 1.5, "10")]
    + [("offset", v) for v in (-1, True, 1.5, "2")],
)
def test_invalid_page_is_refused_before_the_network(argument, value):
    result, sent = _run([], {"query": "systems", argument: value})
    assert result["status"] == "error"
    assert result["parameter"] == argument
    assert sent == []
