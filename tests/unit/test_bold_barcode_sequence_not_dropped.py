"""Regression guard: BOLDSystems tools dropped the DNA barcode sequence.

BOLD is a DNA barcode repository; the barcode nucleotide sequence (`nuc`,
mostly COI-5P) is the primary datum every record exists to carry -- it is
what species identification, BIN assignment and alignment are computed from.

The wrapper's `_RECORD_FIELDS` selection kept `nuc_basecount` (the *length*
of the sequence) and `marker_code` (which marker) but not `nuc` (the sequence
itself), so every record came back describing a barcode it never showed.
Confirmed live: process_id ABRMM002-06 carries a 643 bp COI-5P `nuc` string
(657 chars incl. gaps) that the tool dropped while reporting
`nuc_basecount: 643`.

All three operations share `_summarize`, so the drop was uniform across
get_record, search_by_bin and search_by_taxon.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse import bold_systems_tool
from tooluniverse.bold_systems_tool import BOLDSystemsTool, _RECORD_FIELDS

pytestmark = pytest.mark.unit

_CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "bold_systems_tools.json"
)

# A realistic BOLD record (abridged) with the barcode sequence present.
_FAKE_RECORD = {
    "processid": "ABRMM002-06",
    "bin_uri": "BOLD:AAD6819",
    "species": "Panthera leo",
    "marker_code": "COI-5P",
    "nuc_basecount": 643,
    "nuc": "ACTCTTTACCTTCTATTTGGTGCCTGGGCTGGTATGGTGGGGACTGCTCTCAGTCTCTAA",
    "insdc_acs": "JF444381",
}


def _tool(name):
    cfg = next(c for c in json.loads(_CONFIG.read_text()) if c["name"] == name)
    return BOLDSystemsTool(cfg)


def test_record_fields_selects_the_sequence():
    assert "nuc" in _RECORD_FIELDS, (
        "nuc is the barcode sequence itself -- the substance of a DNA barcode "
        "record. nuc_basecount (its length) is no substitute."
    )


@pytest.mark.parametrize(
    "name,args",
    [
        ("BOLDSystems_get_record", {"process_id": "ABRMM002-06"}),
        ("BOLDSystems_search_by_bin", {"bin_id": "BOLD:AAD6819"}),
        ("BOLDSystems_search_by_taxon", {"taxon_name": "Panthera", "rank": "genus"}),
    ],
)
def test_tool_surfaces_the_barcode_sequence(name, args):
    payload = {"data": [dict(_FAKE_RECORD)], "recordsTotal": 1}
    with patch.object(bold_systems_tool, "_run_query", return_value=(payload, None)):
        out = _tool(name).run(args)

    assert out["status"] == "success"
    data = out["data"]
    record = data[0] if isinstance(data, list) else data
    assert record.get("nuc") == _FAKE_RECORD["nuc"], (
        f"{name} dropped the barcode sequence 'nuc' it was handed"
    )


@pytest.mark.parametrize(
    "name",
    [
        "BOLDSystems_get_record",
        "BOLDSystems_search_by_bin",
        "BOLDSystems_search_by_taxon",
    ],
)
def test_return_schema_declares_the_sequence(name):
    cfg = next(c for c in json.loads(_CONFIG.read_text()) if c["name"] == name)
    success_schema = cfg["return_schema"]["oneOf"][0]
    props = success_schema.get("properties") or success_schema["items"]["properties"]
    assert "nuc" in props, (
        f"{name}'s return_schema must declare nuc so the agent knows the "
        "barcode sequence is available"
    )
