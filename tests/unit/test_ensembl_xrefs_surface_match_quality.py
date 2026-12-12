"""Guard: Ensembl_get_cross_references surfaces the full xref record.

The handler used to return a 7-field subset of each Ensembl xref
(dbname, db_display_name, primary_id, display_id, description, info_type,
synonyms), silently dropping every field that qualifies HOW good a
cross-reference is and HOW it was established. For a SEQUENCE_MATCH xref the
alignment-quality block (``ensembl_identity`` / ``xref_identity`` /
``cigar_line`` / ``score`` / ``evalue`` and the start/end coordinates) is the
substance of the mapping -- a UniProt or RefSeq xref at 85% identity is a
weaker claim than one at 100% -- and it was all gone. ``info_text`` (the
provenance string, e.g. "Generated via ensembl_manual") and ``linkage_types``
(GO evidence linkage) were dropped too.

Each entry below names the field and why it is part of the cross-reference,
not decoration. The payload mirrors what rest.ensembl.org returns for an
ENSP translation id: a plain DIRECT xref plus a SEQUENCE_MATCH alignment.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import jsonschema
import pytest

from tooluniverse.ensembl_xrefs_tool import EnsemblXrefsTool

pytestmark = pytest.mark.unit
_ROOT = Path(__file__).parents[2]

# field -> why it is the substance of a cross-reference and not decoration
_REQUIRED_XREF_FIELDS = {
    "info_text": "provenance: how Ensembl established the xref",
    "version": "xref version carried by Ensembl on every record",
    "linkage_types": "GO evidence linkage on ontology cross-references",
    "ensembl_identity": "percent identity (Ensembl side) of a SEQUENCE_MATCH",
    "xref_identity": "percent identity (external side) of a SEQUENCE_MATCH",
    "cigar_line": "alignment CIGAR of a SEQUENCE_MATCH xref",
    "score": "alignment score qualifying the mapping",
    "evalue": "alignment e-value qualifying the mapping",
    "ensembl_start": "alignment start (Ensembl side)",
    "ensembl_end": "alignment end (Ensembl side)",
    "xref_start": "alignment start (external side)",
    "xref_end": "alignment end (external side)",
}


def _config(name):
    configs = json.loads(
        (_ROOT / "src/tooluniverse/data/ensembl_xrefs_tools.json").read_text()
    )
    return next(config for config in configs if config["name"] == name)


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    return response


def _payload():
    return [
        {
            "dbname": "HGNC",
            "db_display_name": "HGNC Symbol",
            "primary_id": "HGNC:1101",
            "display_id": "BRCA2",
            "description": "BRCA2 DNA repair associated",
            "info_type": "DIRECT",
            "info_text": "Generated via ensembl_manual",
            "version": "0",
            "synonyms": [],
        },
        {
            "dbname": "RefSeq_peptide",
            "db_display_name": "RefSeq peptide",
            "primary_id": "NP_000050",
            "display_id": "NP_000050.3",
            "description": None,
            "info_type": "SEQUENCE_MATCH",
            "info_text": "Generated via otherfeatures",
            "version": "3",
            "synonyms": [],
            "linkage_types": None,
            "ensembl_identity": 98,
            "xref_identity": 97,
            "cigar_line": "3418M",
            "score": 17670,
            "evalue": None,
            "ensembl_start": 1,
            "ensembl_end": 3418,
            "xref_start": 1,
            "xref_end": 3418,
        },
    ]


def test_cross_references_surface_match_quality_and_provenance():
    tool = EnsemblXrefsTool(_config("Ensembl_get_cross_references"))
    with patch(
        "tooluniverse.ensembl_xrefs_tool.requests.get",
        return_value=_response(_payload()),
    ):
        result = tool.run({"ensembl_id": "ENSP00000369497", "limit": 100})

    xrefs = result["data"]["xrefs"]
    by_db = {x["dbname"]: x for x in xrefs}

    missing = [f for f in _REQUIRED_XREF_FIELDS if f not in by_db["RefSeq_peptide"]]
    assert not missing, f"dropped xref fields: {missing}"

    # The alignment block must carry the real values, not be present-and-null.
    seqmatch = by_db["RefSeq_peptide"]
    assert seqmatch["xref_identity"] == 97
    assert seqmatch["ensembl_identity"] == 98
    assert seqmatch["cigar_line"] == "3418M"
    assert seqmatch["score"] == 17670
    assert seqmatch["ensembl_end"] == 3418

    # Provenance survives on the DIRECT xref.
    assert by_db["HGNC"]["info_text"] == "Generated via ensembl_manual"

    jsonschema.validate(
        result["data"], _config("Ensembl_get_cross_references")["return_schema"]
    )
