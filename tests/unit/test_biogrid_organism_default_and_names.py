"""BioGRID pinned every organism-less request to human, and sent names as taxIds.

Two defects in ``BioGRIDRESTTool._build_params``:

1. ``params["taxId"] = 9606`` ran whenever no ``organism`` was supplied -- for
   every tool, including BioGRID_search_by_pubmed, whose own schema says
   "NCBI taxonomy ID to filter interactions by organism ... Leave empty for all
   organisms" and declares no default. A publication reporting a yeast, fly or
   worm screen was therefore searched for human interactions only and came back
   as a paper with none. The default now comes from each tool's own declared
   default, so only the three tools that declare "9606" get it.

2. ``_ORGANISM_MAP`` held three scientific names, and anything else went to
   BioGRID verbatim as ``taxId``. The schema invites "Organism name (e.g.,
   'Homo sapiens', 'Mus musculus')", so ``organism='human'`` sent
   ``taxId=human`` and ``organism='Drosophila melanogaster'`` sent
   ``taxId=Drosophila melanogaster``. Names now go through ToolUniverse's own
   species table, keeping BioGRID's strain id for budding yeast (559292), and an
   organism the table does not know is refused with what to give instead.

BioGRID needs an API key, so these assert on the request the wrapper builds.
"""

import json
import os
from unittest.mock import MagicMock, patch

from tooluniverse.biogrid_tool import BioGRIDRESTTool

_CONFIG = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "src",
    "tooluniverse",
    "data",
    "biogrid_tools.json",
)


def _configs():
    with open(_CONFIG) as fh:
        return {tool["name"]: tool for tool in json.load(fh)}


def _run(tool_name, arguments):
    tool = BioGRIDRESTTool(_configs()[tool_name])
    tool.credential = lambda key: "test-key"
    captured = {}

    def fake_get(url, params=None, timeout=None):
        captured["params"] = params
        response = MagicMock()
        response.json.return_value = {}
        response.raise_for_status.return_value = None
        return response

    with patch("tooluniverse.biogrid_tool.requests.get", side_effect=fake_get):
        result = tool.run(arguments)
    return result, captured.get("params", {})


def test_a_pubmed_search_without_an_organism_is_not_restricted_to_human():
    # The schema for this tool promises "all organisms" when organism is empty.
    result, params = _run("BioGRID_search_by_pubmed", {"pubmed_ids": ["11283351"]})

    assert result["status"] == "success"
    assert "taxId" not in params


def test_the_tools_that_declare_a_human_default_still_get_it():
    for name, arguments in (
        ("BioGRID_get_interactions", {"gene_names": ["TP53"]}),
        ("BioGRID_get_ptms", {"gene_names": ["TP53"]}),
        ("BioGRID_get_chemical_interactions", {"gene_names": ["TP53"]}),
    ):
        _, params = _run(name, arguments)
        assert str(params.get("taxId")) == "9606", name


def test_a_common_name_becomes_a_taxon_id():
    _, params = _run(
        "BioGRID_get_interactions", {"gene_names": ["TP53"], "organism": "human"}
    )

    assert str(params["taxId"]) == "9606"


def test_a_scientific_name_outside_the_old_three_becomes_a_taxon_id():
    _, params = _run(
        "BioGRID_get_interactions",
        {"gene_names": ["dgt"], "organism": "Drosophila melanogaster"},
    )

    assert str(params["taxId"]) == "7227"


def test_budding_yeast_keeps_the_strain_id_biogrid_files_it_under():
    for spelling in ("yeast", "Saccharomyces cerevisiae"):
        _, params = _run(
            "BioGRID_get_interactions",
            {"gene_names": ["CDC28"], "organism": spelling},
        )
        assert str(params["taxId"]) == "559292", spelling


def test_an_organism_the_species_table_does_not_know_is_refused():
    result, params = _run(
        "BioGRID_get_interactions",
        {"gene_names": ["TP53"], "organism": "Nonesuch organism"},
    )

    assert result["status"] == "error"
    assert "not a species this tool knows by name" in result["error"]
    assert params == {}


def test_a_taxon_id_given_as_a_number_is_not_refused_by_the_schema():
    # The schema said "string", so organism=9606 failed validation before the
    # wrapper ever saw it, even though the description invites a taxonomy ID.
    for name, config in _configs().items():
        schema = config["parameter"]["properties"].get("organism")
        if schema is None:
            continue
        assert "integer" in schema["type"], name
