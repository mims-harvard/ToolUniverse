"""BioGRID-ORCS sent an organism name it did not recognise as a taxonomy id.

``_ORGANISM_MAP`` resolved seven spellings; every other value went to the ORCS
webservice verbatim as ``organismID``. The schema invites "Organism name (e.g.
'Homo sapiens', 'Mus musculus') or NCBI taxonomy ID", and ORCS holds screens for
rat and C. elegans among others, so ``organism='rat'`` sent
``organismID=rat`` and ``organism='Caenorhabditis elegans'`` sent that phrase.
The schema also said string only, so ``organism=9606`` -- the very form its own
description names -- failed validation before the wrapper saw it.

The same defect, and the same repair, as biogrid_tool.py (see
test_biogrid_organism_default_and_names.py): names go through ToolUniverse's own
species table, budding yeast keeps BioGRID's strain id, and a name the table
does not hold is refused with what to give instead.
"""

import json
import os
from unittest.mock import MagicMock, patch

from tooluniverse.biogridorcs_tool import BioGRIDORCSTool

_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src",
    "tooluniverse",
    "data",
    "biogridorcs_tools.json",
)


def _configs():
    with open(_CONFIG) as fh:
        return {tool["name"]: tool for tool in json.load(fh)}


def _run(tool_name, arguments):
    tool = BioGRIDORCSTool(_configs()[tool_name])
    tool.credential = lambda key: "test-key"
    captured = {}

    def fake_get(url, params=None, timeout=None, headers=None):
        captured["params"] = params
        response = MagicMock()
        response.status_code = 200
        response.text = "{}"
        response.json.return_value = {}
        response.raise_for_status.return_value = None
        return response

    with patch("tooluniverse.biogridorcs_tool.requests.get", side_effect=fake_get):
        result = tool.run(arguments)
    return result, captured.get("params", {})


def test_a_name_the_old_table_missed_becomes_a_taxon_id():
    for spelling, taxid in (
        ("rat", "10116"),
        ("Rattus norvegicus", "10116"),
        ("Caenorhabditis elegans", "6239"),
        ("worm", "6239"),
    ):
        _, params = _run("BioGRIDORCS_list_screens", {"organism": spelling})
        assert str(params["organismID"]) == taxid, spelling


def test_a_taxon_id_given_as_a_number_is_accepted():
    for name in ("BioGRIDORCS_list_screens", "BioGRIDORCS_get_gene_screens"):
        schema = _configs()[name]["parameter"]["properties"]["organism"]
        assert "integer" in schema["type"], name

    _, params = _run("BioGRIDORCS_list_screens", {"organism": 9606})
    assert str(params["organismID"]) == "9606"


def test_budding_yeast_keeps_the_strain_id():
    _, params = _run("BioGRIDORCS_list_screens", {"organism": "yeast"})
    assert str(params["organismID"]) == "559292"


def test_no_organism_still_means_every_organism():
    result, params = _run("BioGRIDORCS_list_screens", {})

    assert result["status"] == "success"
    assert "organismID" not in params


def test_an_organism_the_species_table_does_not_know_is_refused():
    result, params = _run("BioGRIDORCS_list_screens", {"organism": "Nonesuch"})

    assert result["status"] == "error"
    assert "not a species this tool knows by name" in result["error"]
    assert params == {}
