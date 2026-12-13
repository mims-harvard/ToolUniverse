"""EnsemblMap_translate_coordinates dropped the assembly of its own output.

The handler mapped protein/cDNA positions to genomic coordinates and returned
``seq_region_name``, ``start``, ``end``, ``strand`` and ``coord_system`` per
segment -- but not ``assembly_name``, which the Ensembl ``/map`` response
carries on every mapping. A chromosomal position with no assembly is ambiguous
(the same number is a different base in GRCh37 vs GRCh38), and producing
genomic coordinates is the tool's entire purpose, so every result came back
uninterpretable against a reference with nothing saying so.

Two more per-segment fields were dropped. When the range crosses exon
boundaries the response is several ordered segments: ``rank`` is that order
(the description promises coordinates "across 3 exons") and ``gap`` marks a
segment that maps to a gap rather than aligned sequence. Without ``rank`` the
segments are an unordered set; without ``gap`` a gap looks like real sequence.

Payload shape captured live from
``/map/translation/ENSP00000269305/100..200`` (three exon segments).
"""

from unittest.mock import patch

import pytest

from tooluniverse.ensembl_map_tool import EnsemblMapTool

pytestmark = pytest.mark.unit


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        return None


# Three ordered genomic segments, as Ensembl returns for a protein range that
# spans exon boundaries. Every segment carries assembly_name, rank and gap.
_LIVE_MAPPINGS = {
    "mappings": [
        {
            "rank": 0,
            "start": 7673535,
            "end": 7673608,
            "strand": -1,
            "assembly_name": "GRCh38",
            "coord_system": "chromosome",
            "seq_region_name": "17",
            "gap": 0,
        },
        {
            "rank": 1,
            "start": 7674181,
            "end": 7674290,
            "strand": -1,
            "assembly_name": "GRCh38",
            "coord_system": "chromosome",
            "seq_region_name": "17",
            "gap": 0,
        },
        {
            "rank": 2,
            "start": 7675994,
            "end": 7676272,
            "strand": -1,
            "assembly_name": "GRCh38",
            "coord_system": "chromosome",
            "seq_region_name": "17",
            "gap": 0,
        },
    ]
}


def _run(arguments):
    cfg = {
        "name": "EnsemblMap_translate_coordinates",
        "type": "EnsemblMapTool",
        "fields": {"endpoint": "translate_coords"},
        "parameter": {"type": "object", "properties": {}},
    }
    tool = EnsemblMapTool(cfg)
    with patch(
        "tooluniverse.ensembl_map_tool.requests.get",
        return_value=_FakeResponse(_LIVE_MAPPINGS),
    ):
        return tool.run(arguments)


_ARGS = {"ensembl_id": "ENSP00000269305", "start": 100, "end": 200}


def test_every_segment_carries_the_assembly_it_is_in():
    """assembly_name reaches the caller on every mapped segment."""
    mappings = _run(dict(_ARGS))["data"]["mappings"]
    assert len(mappings) == 3
    # Without an assembly the coordinate cannot be read against a reference.
    assert all(m["assembly_name"] == "GRCh38" for m in mappings)


def test_segments_carry_their_exon_order_and_gap_flag():
    """rank orders multi-exon segments and gap marks a gap segment."""
    mappings = _run(dict(_ARGS))["data"]["mappings"]
    assert [m["rank"] for m in mappings] == [0, 1, 2]
    assert all(m["gap"] == 0 for m in mappings)


def test_original_coordinate_fields_are_still_present():
    """The five fields the handler already returned are unchanged."""
    mappings = _run(dict(_ARGS))["data"]["mappings"]
    first = mappings[0]
    assert first["seq_region_name"] == "17"
    assert first["start"] == 7673535
    assert first["end"] == 7673608
    assert first["strand"] == -1
    assert first["coord_system"] == "chromosome"
