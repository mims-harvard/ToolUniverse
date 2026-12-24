"""A call without a required id says what the id is and which tool finds it."""

import re
from pathlib import Path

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


def test_a_cut_description_never_halves_a_tool_name():
    """ModelDB_get_celltype told a caller to use 'ModelDB_list_cellt', which is not a tool.

    Cutting at a fixed character offset lands mid-token often enough to matter:
    19 of the shipped configs cut an identifier in half, among them the tool
    names IdentifiersOrg_search, IntOGen_list_cancer_types and
    Reactome_get_participants, and example values a caller is meant to copy
    such as the species 'saccharomyces_cerevisiae'.
    """
    message = _message("", about="Cell type ID from ModelDB. " + "filler " * 40 + "end")
    cut = message.split("taxon_id: ", 1)[1]
    assert cut.endswith("...")
    assert cut[:-3].endswith("filler"), "a cut lands on a word boundary"


def test_every_shipped_config_names_whole_identifiers():
    """No required parameter's message may stop in the middle of a word."""
    import glob
    import json as _json

    halved = []
    for path in glob.glob(
        f"{Path(__file__).resolve().parents[2]}/src/tooluniverse/data/**/*.json",
        recursive=True,
    ):
        try:
            configs = _json.load(open(path))
        except Exception:
            continue
        if not isinstance(configs, list):
            continue
        for config in configs:
            if not isinstance(config, dict) or not config.get("name"):
                continue
            schema = (config.get("parameter") or {}).get("properties") or {}
            for parameter in (config.get("parameter") or {}).get("required") or []:
                if not isinstance(parameter, str):
                    continue
                said = BaseTool(config)._where_to_get(parameter)
                shown = re.search(
                    rf"^\. {re.escape(parameter)}: (.*?)\.\.\.(?: |$)", said
                )
                if not shown:
                    continue
                about = schema.get(parameter) or {}
                whole = " ".join(str(about.get("description") or "").split())
                kept = shown.group(1)
                rest = whole[len(kept) :]
                # A cut that lands on a word's last letter halves it; one that
                # lands on a space or a comma does not.
                if kept and rest and (rest[0].isalnum() or rest[0] == "_"):
                    halved.append(
                        f"{config['name']}.{parameter}: ...{kept[-30:]}|{rest[:12]}"
                    )
    assert not halved, "a cut word is not something a caller can use: " + "; ".join(
        halved[:5]
    )
