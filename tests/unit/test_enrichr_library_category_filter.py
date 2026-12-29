"""Enrichr_list_libraries finds a library by the category it is filed under.

The parameter is called `category`, every row it returns reports a
`category_name`, and the filter looked only at the library's own name. So
asking for a category Enrichr publishes found nothing: measured live against
/Enrichr/datasetStatistics, "Diseases/Drugs" returned 0 of its 52 libraries,
"Cell Types" 0 of 28, "Ontologies" 0 of 13, and "Pathways" the 9 whose name
contains the word rather than the 33 filed under it.
"""

import json

import pytest

from tooluniverse import enrichr_ext_tool as ext

pytestmark = pytest.mark.unit

STATISTICS = {
    "categories": [
        {"categoryId": 2, "name": "Pathways"},
        {"categoryId": 4, "name": "Diseases/Drugs"},
        {"categoryId": 5, "name": "Cell Types"},
    ],
    "statistics": [
        {
            "libraryName": "CORUM",
            "categoryId": 2,
            "numTerms": 1658,
            "geneCoverage": 2741,
            "genesPerTerm": 6,
            "link": "https://mips.helmholtz-muenchen.de/corum/",
        },
        {
            "libraryName": "WikiPathways_2024_Human",
            "categoryId": 2,
            "numTerms": 801,
            "geneCoverage": 6887,
            "genesPerTerm": 36,
            "link": "https://www.wikipathways.org/",
        },
        {
            "libraryName": "OMIM_Disease",
            "categoryId": 4,
            "numTerms": 90,
            "geneCoverage": 1759,
            "genesPerTerm": 20,
            "link": "https://www.omim.org/",
        },
        {
            "libraryName": "Human_Gene_Atlas",
            "categoryId": 5,
            "numTerms": 84,
            "geneCoverage": 13877,
            "genesPerTerm": 165,
            "link": "https://biogps.org/",
        },
    ],
}


class Answer:
    status_code = 200

    def json(self):
        return STATISTICS

    def raise_for_status(self):
        return None


@pytest.fixture
def libraries(monkeypatch):
    tool = ext.EnrichrExtTool(
        {"name": "Enrichr_list_libraries", "fields": {"operation": "list_libraries"}}
    )
    monkeypatch.setattr(tool.session, "get", lambda *a, **k: Answer())

    def run(**arguments):
        arguments.setdefault("operation", "list_libraries")
        return tool.run(arguments)

    return run


def names(answer):
    return sorted(row["library_name"] for row in answer["data"])


def test_a_category_name_finds_the_libraries_filed_under_it(libraries):
    """'Diseases/Drugs' is no library's name, and was answered with nothing."""
    answer = libraries(category="Diseases/Drugs")
    assert names(answer) == ["OMIM_Disease"]
    assert answer["metadata"]["filter"]["matched_by_category_name"] == 1
    assert answer["metadata"]["filter"]["matched_by_library_name"] == 0


def test_a_category_also_takes_in_the_libraries_named_after_it(libraries):
    """'Pathways' is both a category and part of WikiPathways' name."""
    answer = libraries(category="Pathways")
    assert names(answer) == ["CORUM", "WikiPathways_2024_Human"]
    assert answer["metadata"]["filter"]["matched_by_category_name"] == 2
    assert answer["metadata"]["filter"]["matched_by_library_name"] == 1


def test_a_library_name_keyword_still_works(libraries):
    """The keyword behaviour the description promised is unchanged."""
    assert names(libraries(category="OMIM")) == ["OMIM_Disease"]


def test_the_answer_says_how_many_libraries_there_are_in_all(libraries):
    """Nine rows out of 230 read as the whole of Enrichr."""
    answer = libraries(category="Cell Types")
    assert answer["metadata"]["total_libraries"] == 4
    assert answer["metadata"]["returned"] == 1
    assert answer["metadata"]["categories"] == [
        {"category_name": "Cell Types", "library_count": 1},
        {"category_name": "Diseases/Drugs", "library_count": 1},
        {"category_name": "Pathways", "library_count": 2},
    ]


def test_the_parameter_says_it_matches_a_category(libraries):
    """A caller cannot use a filter whose description describes another one."""
    path = ext.__file__.rsplit("/", 1)[0] + "/data/enrichr_ext_tools.json"
    config = next(
        t
        for t in json.loads(open(path).read())
        if t["name"] == "Enrichr_list_libraries"
    )
    description = config["parameter"]["properties"]["category"]["description"]
    assert "category Enrichr files it under" in description
    assert "Diseases/Drugs" in description
