"""SciCrunch_resolve_rrid dropped the cross-references it exists to resolve.

The resolver record carries, in ``_source.item``, the cross-reference
identifiers SciCrunch maps the RRID to (``alternateIdentifiers`` -- Cellosaurus/
BTO/CLO/EFO ids for a cell line, repository stock ids for an organism, merged
RRIDs for a tool) and whether the resource can be obtained
(``availability`` -- "Available", "Restricted"). Both were dropped on every
call, and a resolver that returns a name but not what the identifier resolves
to across other registries is not doing the job it is named for.

Mirror/alternate landing pages (``distributions.alternate``) were dropped too:
only ``distributions.current`` was read.

This guard mocks the resolver with a live-shaped HeLa (CVCL_0030) record and
fails on the pre-fix projection, which emitted none of these keys.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.scicrunch_rrid_tool import SciCrunchRRIDTool

pytestmark = pytest.mark.unit

# Shape mirrors the live RRID:CVCL_0030 (HeLa) resolver response, with a
# software-style alternate distribution added to exercise that path.
_SOURCE = {
    "item": {
        "name": "HeLa",
        "description": "Human cervical adenocarcinoma cell line.",
        "types": [{"name": "cell line", "type": "category"}],
        "keywords": [],
        "synonyms": [],
        "alternateIdentifiers": [
            {"curie": "BTO:BTO_0000567"},
            {"curie": "CLO:CLO_0003684"},
            {"curie": "EFO:EFO_0001185"},
            {"identifier": "CVCL_0030"},
        ],
        "availability": [{"description": "Available", "keyword": "Available"}],
    },
    "rrid": {
        "curie": "RRID:CVCL_0030",
        "properCitation": "HeLa (RRID:CVCL_0030)",
    },
    "distributions": {
        "current": [{"type": "landing page", "uri": "https://cellosaurus.org/CVCL_0030"}],
        "alternate": [{"uri": "https://www.atcc.org/products/ccl-2"}],
    },
}

_BODY = {"hits": {"hits": [{"_source": _SOURCE}]}}


def _run():
    tool = SciCrunchRRIDTool({"name": "x", "fields": {"operation": "resolve_rrid"}})
    resp = MagicMock(status_code=200)
    resp.raise_for_status.return_value = None
    resp.json.return_value = _BODY
    with patch("tooluniverse.scicrunch_rrid_tool.requests.get", return_value=resp):
        return tool.run({"rrid": "CVCL_0030"})


def test_alternate_identifiers_are_surfaced():
    """The ontology/registry cross-references the RRID maps to are surfaced."""
    data = _run()["data"]
    assert data["alternate_identifiers"] == [
        "BTO:BTO_0000567",
        "CLO:CLO_0003684",
        "EFO:EFO_0001185",
        "CVCL_0030",
    ]


def test_availability_is_surfaced():
    """Whether the resource can be obtained reaches the caller."""
    assert _run()["data"]["availability"] == ["Available"]


def test_alternate_landing_pages_are_surfaced():
    """Mirror landing pages beside the primary one are not dropped."""
    data = _run()["data"]
    assert data["landing_page_urls"] == ["https://cellosaurus.org/CVCL_0030"]
    assert data["alternate_landing_page_urls"] == [
        "https://www.atcc.org/products/ccl-2"
    ]


def test_existing_fields_undisturbed():
    """The fields the tool already returned are unchanged."""
    data = _run()["data"]
    assert data["name"] == "HeLa"
    assert data["categories"] == ["cell line"]
    assert data["proper_citation"] == "HeLa (RRID:CVCL_0030)"
