"""openalex_literature_search reported publisher="Unknown" for every work.

OpenAlex source objects carry the publisher in ``host_organization_name``
(e.g. "Elsevier BV", "Nature Portfolio"); there is no ``source.publisher``
key, so the previous ``source.get("publisher", "Unknown")`` fabricated
"Unknown" on every result while the real publisher was available all along.
"""

from tooluniverse.openalex_tool import OpenAlexTool


def _tool():
    return OpenAlexTool({"name": "openalex_literature_search"})


def _work(host_organization_name):
    source = {"display_name": "Nature"}
    if host_organization_name is not None:
        source["host_organization_name"] = host_organization_name
    return {
        "id": "https://openalex.org/W1",
        "title": "A work",
        "type": "article",
        "primary_location": {"source": source},
    }


def test_publisher_comes_from_host_organization_name():
    # The upstream field OpenAlex actually sends. Before the fix this was read
    # from the non-existent ``source.publisher`` and came back "Unknown".
    info = _tool()._extract_paper_info(_work("Elsevier BV"))
    assert info["publisher"] == "Elsevier BV"


def test_publisher_falls_back_to_unknown_only_when_truly_absent():
    info = _tool()._extract_paper_info(_work(None))
    assert info["publisher"] == "Unknown"
