"""A call without a required id says what the id is and which tool finds it."""

import pytest

from tooluniverse.base_tool import BaseTool

pytestmark = pytest.mark.unit


def _message(description, about="iNaturalist taxon ID.", arguments=None):
    tool = BaseTool(
        {
            "name": "iNaturalist_get_taxon",
            "description": description,
            "parameter": {
                "type": "object",
                "properties": {"taxon_id": {"type": "integer", "description": about}},
                "required": ["taxon_id"],
            },
        }
    )
    return str(tool.validate_parameters(arguments or {"query": "Ambystoma"}))


def test_the_finder_named_in_the_description_is_repeated():
    message = _message(
        "Get taxonomy by taxon ID. Returns names, e.g. for a dolphin. "
        "Use iNaturalist_search_taxa first to find taxon IDs. Example: 41482."
    )
    assert "'taxon_id' is a required property" in message
    assert "taxon_id: iNaturalist taxon ID." in message
    assert message.endswith("Use iNaturalist_search_taxa first to find taxon IDs.")
    assert "Returns names" not in message


def test_a_finder_in_the_parameter_is_not_repeated():
    message = _message(
        "Get taxonomy. Use iNaturalist_search_taxa to find IDs.",
        about="Taxon ID from iNaturalist_search_taxa",
    )
    assert message.count("iNaturalist_search_taxa") == 1


def test_other_tools_and_the_tool_itself_are_not_finders():
    message = _message(
        "Use iNaturalist_get_taxon with an ID. For photos use iNaturalist_get_photos."
    )
    assert message.endswith("taxon_id: iNaturalist taxon ID.")


def test_no_description_adds_nothing():
    message = _message("", about="")
    assert message.endswith("(unrecognized parameter(s): 'query')")


def test_a_long_description_is_cut():
    assert len(_message("", about="word " * 200)) < 400
