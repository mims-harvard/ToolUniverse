"""Guard: UniProt subcellular-location records surface references and links.

The UniProt locations REST record carries, besides the fields the wrapper
already parsed, two provenance lists that `_parse_location` dropped:

* ``references`` -- literature citations for the location, formatted
  ``PubMed=15738951`` / ``DOI=10.1038/nrmicro1097``. Measured live over the
  full vocabulary (568 locations, 2026-12): present on 20 of them, e.g.
  SL-0002 Acidocalcisome.
* ``links`` -- external resource URLs for the location. Present on 15, e.g.
  SL-0036 Cell envelope.

Dropping them left a detail tool returning a location's definition with no way
to cite where that definition came from. The shapes below are copied from the
live SL-0002 and SL-0036 records; the network is mocked so a regression that
re-drops the fields is caught offline.
"""

import pytest

from tooluniverse.uniprot_locations_tool import UniProtLocationsTool

pytestmark = pytest.mark.unit


# Copied from the live record for SL-0002 (references) with a links field
# added from SL-0036 so one record exercises both.
_LIVE_LOCATION = {
    "id": "SL-0002",
    "name": "Acidocalcisome",
    "definition": "An acidic calcium store found in many organisms.",
    "content": "Acidocalcisome",
    "category": "Cellular component",
    "statistics": {"reviewedProteinCount": 12, "unreviewedProteinCount": 34},
    "references": ["PubMed=15738951", " DOI=10.1038/nrmicro1097"],
    "links": ["http://www.cf.ac.uk/biosi/staff/ehrmann/tools/ecce/ecce.htm"],
}


def _tool(endpoint):
    return UniProtLocationsTool(
        {
            "name": "UniProtLocations_" + endpoint,
            "type": "UniProtLocationsTool",
            "fields": {"endpoint": endpoint},
        }
    )


def test_parse_location_surfaces_references_and_links():
    """_parse_location carries the references and links provenance lists."""
    parsed = _tool("get_location")._parse_location(_LIVE_LOCATION)
    assert parsed["references"] == ["PubMed=15738951", " DOI=10.1038/nrmicro1097"]
    assert parsed["links"] == [
        "http://www.cf.ac.uk/biosi/staff/ehrmann/tools/ecce/ecce.htm"
    ]


def test_parse_location_defaults_empty_when_absent():
    """A location without references/links yields empty lists, not missing keys."""
    bare = {"id": "SL-0091", "name": "Cytosol"}
    parsed = _tool("get_location")._parse_location(bare)
    assert parsed["references"] == []
    assert parsed["links"] == []


def test_get_location_output_carries_provenance(monkeypatch):
    """get_location run() output carries references and links."""

    class _Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return _LIVE_LOCATION

    monkeypatch.setattr(
        "tooluniverse.uniprot_locations_tool.requests.get",
        lambda *a, **k: _Resp(),
    )
    out = _tool("get_location").run({"location_id": "SL-0002"})
    assert out["status"] == "success"
    assert out["data"]["references"] == [
        "PubMed=15738951",
        " DOI=10.1038/nrmicro1097",
    ]
    assert out["data"]["links"]
