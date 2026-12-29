"""EMDB_search_structures asked EBI Search for a field the domain does not have.

The tool requested ``fields=name,description,resolution,organism``. The EBI
Search ``emdb`` domain has no field called ``organism`` -- it serves
``scispeciesname`` (the source organism) and ``sciname`` (the names of the
sample components) -- so every hit came back with ``"organism": []`` and the
caller read that empty list as "EMDB does not record the organism".
Confirmed live on 2026-12-28: ``organism`` is empty for every entry of every
query, while EMD-28686 has scispeciesname, method, depositiondate, authors,
titlepublication, PDB (8eyg), UNIPROTKB (P0DTC2) and TAXONOMY indexed and
retrievable -- none of which the tool asked for.

The fake below replays that behaviour: it answers with exactly the field names
the tool requested, filled from the live EMD-28686 record where the domain has
a value and empty where it does not.
"""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from tooluniverse.emdb_tool import EMDBRESTTool

pytestmark = pytest.mark.unit


# Live values for EMD-28686, read from
# https://www.ebi.ac.uk/ebisearch/ws/rest/emdb?query=spike+protein&format=json
_EMD_28686 = {
    "name": ["SARS-CoV-2 spike protein complexed with two nanobodies"],
    "description": [
        "SARS-CoV-2 spike protein trimer with two spike protein-targeting "
        "nanobodies attached on RBD domains."
    ],
    "resolution": ["3.73"],
    "scispeciesname": [
        "Severe acute respiratory syndrome coronavirus 2",
        "Severe acute respiratory syndrome coronavirus 2",
        "Lama glama",
    ],
    "sciname": [
        "SARS-CoV-2 spike protein trimer with two spike protein-targeting "
        "nanobodies attached on RBD domains."
    ],
    "method": ["single-particle reconstruction"],
    "depositiondate": ["20221027"],
    "headerreleasedate": ["20231101"],
    "authors": ["Laughlin ZT, Patel A, Ortlund EA"],
    "titlepublication": ["SARS-CoV-2 spike protein bound with nanobodies"],
    "PDB": ["8eyg"],
    "UNIPROTKB": ["P0DTC2"],
    "TAXONOMY": ["2697049", "9844"],
}


def _config():
    path = Path(__file__).parents[2] / "src/tooluniverse/data/emdb_tools.json"
    return next(
        item
        for item in json.loads(path.read_text())
        if item["name"] == "EMDB_search_structures"
    )


def _run(monkeypatch):
    """Run the tool against a replay of the EBI Search emdb domain."""
    requested = {}

    def request(session, method, url, **kwargs):
        params = kwargs["params"]
        requested["fields"] = [
            name for name in params["fields"].split(",") if name.strip()
        ]
        response = Mock(status_code=200, text="")
        response.json.return_value = {
            "hitCount": 1094,
            # EBI Search echoes back exactly the field names it was asked for,
            # empty for any name it does not hold.
            "entries": [
                {
                    "id": "EMD-28686",
                    "source": "emdb",
                    "fields": {
                        name: _EMD_28686.get(name, []) for name in requested["fields"]
                    },
                }
            ],
            "facets": [],
        }
        return response

    monkeypatch.setattr("tooluniverse.emdb_tool.request_with_retry", request)
    result = EMDBRESTTool(_config()).run({"query": "spike protein", "rows": 1})
    return requested, result


def test_search_asks_for_the_source_organism_field_the_domain_serves(monkeypatch):
    requested, result = _run(monkeypatch)

    assert "organism" not in requested["fields"], (
        "the emdb domain has no 'organism' field; asking for it returns an "
        "empty list for every entry"
    )
    fields = result["data"]["entries"][0]["fields"]
    assert fields["scispeciesname"] == [
        "Severe acute respiratory syndrome coronavirus 2",
        "Severe acute respiratory syndrome coronavirus 2",
        "Lama glama",
    ]
    assert fields["TAXONOMY"] == ["2697049", "9844"]


def test_search_asks_for_method_dates_authors_and_cross_references(monkeypatch):
    _, result = _run(monkeypatch)

    fields = result["data"]["entries"][0]["fields"]
    assert fields["method"] == ["single-particle reconstruction"]
    assert fields["depositiondate"] == ["20221027"]
    assert fields["authors"] == ["Laughlin ZT, Patel A, Ortlund EA"]
    assert fields["titlepublication"] == [
        "SARS-CoV-2 spike protein bound with nanobodies"
    ]
    # The fitted model and the sequence the map belongs to: the two links a
    # structural biologist needs to go from a map to a usable structure.
    assert fields["PDB"] == ["8eyg"]
    assert fields["UNIPROTKB"] == ["P0DTC2"]
