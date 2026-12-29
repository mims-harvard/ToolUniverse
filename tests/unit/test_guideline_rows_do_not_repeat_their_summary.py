"""The guideline searches must not send the same text twice in one row.

Measured live on 2026-12-28, compact JSON, `max_results` 10 for the query
"type 2 diabetes": every row of five search tools carried `content` as a byte
copy of a field already in the same row, and the copy was most of the answer --
PubMed_Guidelines_Search 21,903 of 49,521 characters (44.2%),
EuropePMC_Guidelines_Search 13,639 of 33,558 (40.6%),
NICE_Clinical_Guidelines_Search 2,117 of 7,060 (30.0%),
OpenAlex_Guidelines_Search 3,138 of 11,695 (26.8%, plus `doi` equal to `url` on
9 of 10 rows) and TRIP_Database_Guidelines_Search 1,154 of 7,939 (14.5%).

`content` now matches WHO_Guidelines_Search, the sibling in the same module: the
key is present and null, because a search reads no guideline text. The text each
row does have stays where it was, and the row shape is declared, which is why
nobody saw the duplication.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import unified_guideline_tools as U

pytestmark = pytest.mark.unit

DATA_DIR = Path(U.__file__).parent / "data"

NICE_SUMMARY = "This guideline covers care for adults with type 2 diabetes."
TRIP_SUMMARY = "TRIP summary of type 2 diabetes management."
ABSTRACT = "Objective To grade the evidence on metformin. Results It helps."


def _row_schema(tool_name):
    configs = json.loads((DATA_DIR / "unified_guideline_tools.json").read_text())
    config = next(c for c in configs if c["name"] == tool_name)
    branches = [
        branch["properties"]["data"]["items"]
        for branch in config["return_schema"]["oneOf"]
        if "data" in branch.get("properties", {})
    ]
    assert branches, f"{tool_name} declares no data array"
    return branches[0]


def _nice():
    page = {
        "props": {
            "pageProps": {
                "results": {
                    "documents": [
                        {
                            "title": "Type 2 diabetes in adults",
                            "url": "/guidance/ng28",
                            "abstract": NICE_SUMMARY,
                            "niceResultType": "NICE guideline",
                        }
                    ],
                    "resultCount": 1,
                }
            }
        }
    }
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.content = (
        '<html><script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(page)
        + "</script></html>"
    ).encode()
    tool = U.NICEWebScrapingTool({"name": "NICE_Clinical_Guidelines_Search"})
    with (
        patch.object(tool.session, "get", return_value=resp),
        patch.object(U.time, "sleep"),
    ):
        return tool.run({"query": "type 2 diabetes", "limit": 5})


def _trip():
    xml = (
        "<results><total>1</total><count>1</count>"
        "<document><title>Type 2 diabetes guideline</title>"
        "<link>https://example.org/t2d</link><category>Guidelines</category>"
        f"<description>{TRIP_SUMMARY}</description></document></results>"
    )
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.content = xml.encode()
    tool = U.TRIPDatabaseTool({"name": "TRIP_Database_Guidelines_Search"})
    with patch.object(tool.session, "get", return_value=resp):
        return tool.run({"query": "type 2 diabetes"})


def _pubmed():
    summaries = {
        "result": {
            "uids": ["111"],
            "111": {
                "title": "Type 2 diabetes guideline",
                "pubdate": "2026",
                "source": "Diabetes Care",
                "pubtype": ["Practice Guideline"],
                "elocationid": "doi: 10.2337/dc26-0001",
            },
        }
    }
    abstracts = (
        "<PubmedArticleSet><PubmedArticle><PMID>111</PMID>"
        f"<AbstractText>{ABSTRACT}</AbstractText>"
        "</PubmedArticle></PubmedArticleSet>"
    )

    def fake_get(url, **kwargs):
        r = MagicMock()
        r.status_code = 200
        r.raise_for_status.return_value = None
        if "esearch" in url:
            r.json.return_value = {"esearchresult": {"idlist": ["111"], "count": "1"}}
        elif "esummary" in url:
            r.json.return_value = summaries
        else:
            r.text = abstracts
        return r

    tool = U.PubMedGuidelinesTool({"name": "PubMed_Guidelines_Search"})
    with patch.object(tool.session, "get", side_effect=fake_get):
        return tool.run({"query": "diabetes"})


def _europepmc():
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "hitCount": 1,
        "resultList": {
            "result": [
                {
                    "title": "Type 2 diabetes guideline",
                    "pmid": "222",
                    "doi": "10.2337/dc26-0002",
                    "pubTypeList": {"pubType": ["Practice Guideline"]},
                    "abstractText": ABSTRACT,
                }
            ]
        },
    }
    tool = U.EuropePMCGuidelinesTool({"name": "EuropePMC_Guidelines_Search"})
    with patch.object(tool.session, "get", return_value=resp):
        return tool.run({"query": "type 2 diabetes"})


def _openalex():
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "meta": {"count": 1},
        "results": [
            {
                "id": "https://openalex.org/W1",
                "title": "Clinical practice guideline for type 2 diabetes care",
                "publication_year": 2026,
                "doi": "https://doi.org/10.2337/dc26-0003",
                "cited_by_count": 7,
                "authorships": [],
                "abstract_inverted_index": {
                    w: [i] for i, w in enumerate(ABSTRACT.split())
                },
            }
        ],
    }
    tool = U.OpenAlexGuidelinesTool({"name": "OpenAlex_Guidelines_Search"})
    with patch("tooluniverse.unified_guideline_tools.requests.get", return_value=resp):
        return tool.run({"query": "type 2 diabetes"})


@pytest.mark.parametrize(
    "tool_name,run,text_field,text",
    [
        ("NICE_Clinical_Guidelines_Search", _nice, "summary", NICE_SUMMARY),
        ("TRIP_Database_Guidelines_Search", _trip, "description", TRIP_SUMMARY),
        ("PubMed_Guidelines_Search", _pubmed, "abstract", ABSTRACT),
        ("EuropePMC_Guidelines_Search", _europepmc, "abstract", ABSTRACT),
        ("OpenAlex_Guidelines_Search", _openalex, "abstract", ABSTRACT),
    ],
)
def test_content_is_null_and_the_text_is_still_there(tool_name, run, text_field, text):
    """The copy is gone and the text a caller came for is not."""
    result = run()
    assert result["status"] == "success", result
    row = result["data"][0]

    assert row["content"] is None, f"{tool_name} still copies {text_field}"
    assert row[text_field] == text, f"{tool_name} lost its {text_field}"
    # Nothing else in the row repeats it either.
    repeats = [k for k, v in row.items() if k != text_field and v == text]
    assert repeats == [], f"{tool_name} repeats {text_field} in {repeats}"


@pytest.mark.parametrize(
    "tool_name,text_field",
    [
        ("NICE_Clinical_Guidelines_Search", "summary"),
        ("TRIP_Database_Guidelines_Search", "description"),
        ("PubMed_Guidelines_Search", "abstract"),
        ("EuropePMC_Guidelines_Search", "abstract"),
        ("OpenAlex_Guidelines_Search", "abstract"),
    ],
)
def test_the_row_shape_is_declared_and_content_says_it_is_null(tool_name, text_field):
    """An undeclared row shape is why the duplication went unseen."""
    items = _row_schema(tool_name)
    properties = items.get("properties")
    assert properties, f"{tool_name} declares `data` items as a bare object"

    assert text_field in properties, f"{tool_name} does not declare {text_field}"
    content = properties["content"]
    assert content["type"] == "null"
    assert "always null" in content["description"].lower()
    # The caller is told where the text it wanted actually is.
    assert f"`{text_field}`" in content["description"]


def test_openalex_reports_a_bare_doi_and_one_resolver_link():
    """`doi` used to arrive pre-resolved, so it and `url` were one string."""
    row = _openalex()["data"][0]

    assert row["doi"] == "10.2337/dc26-0003"
    assert row["url"] == "https://doi.org/10.2337/dc26-0003"
    assert row["doi"] != row["url"]
    # The link is still reachable from the identifier, and documented.
    schema = _row_schema("OpenAlex_Guidelines_Search")["properties"]
    assert "https://doi.org/{doi}" in schema["url"]["description"]


def test_openalex_keeps_a_link_for_a_work_without_a_doi():
    """With no DOI the OpenAlex landing page is the only link there is."""
    resp = MagicMock()
    resp.raise_for_status.return_value = None
    resp.json.return_value = {
        "meta": {"count": 1},
        "results": [
            {
                "id": "https://openalex.org/W2",
                "title": "Clinical practice guideline for type 2 diabetes care",
                "publication_year": 2026,
                "cited_by_count": 0,
                "authorships": [],
            }
        ],
    }
    tool = U.OpenAlexGuidelinesTool({"name": "OpenAlex_Guidelines_Search"})
    with patch("tooluniverse.unified_guideline_tools.requests.get", return_value=resp):
        row = tool.run({"query": "type 2 diabetes"})["data"][0]

    assert row["doi"] == ""
    assert row["url"] == "https://openalex.org/W2"
