"""Regression: UniParc_get_entry carries the per-cross-reference provenance
the archive answers.

Each active cross-reference the UniParc API returns describes one database
record that shares the sequence. Alongside the database and accession the
record carries the sequence version in that database, UniParc's own
cross-reference version, when the record was created and last updated, the
NCBI GI, the PDB chain and the reference-proteome membership. The wrapper
returned only database/id/active/gene/protein/organism, so a caller tracking a
sequence across databases -- the one thing this tool is for -- could not tell
which revision of a record carried it, when it appeared, or which proteome it
belongs to.

Each field below is asserted against the exact shape the live API sends for
UPI000002ED67 (TP53). The test fails on the pre-fix handler, which never read
these keys.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.uniparc_tool import UniParcTool

pytestmark = pytest.mark.unit


def _tool():
    return UniParcTool(
        {
            "name": "UniParc_get_entry",
            "fields": {"endpoint": "get_entry"},
            "parameter": {"properties": {}},
        }
    )


def test_get_entry_carries_cross_reference_provenance(monkeypatch):
    """Active cross-references carry version, dates, GI and proteome membership."""
    payload = {
        "uniParcId": "UPI000002ED67",
        "sequence": {"value": "MEEP", "length": 4, "molWeight": 1, "crc64": "x"},
        "uniParcCrossReferences": [
            {
                "database": "UniProtKB/Swiss-Prot",
                "id": "P04637",
                "versionI": 4,
                "version": 4,
                "active": True,
                "created": "2009-11-24",
                "lastUpdated": "2026-11-04",
                "geneName": "TP53",
                "proteinName": "Cellular tumor antigen p53",
                "organism": {"scientificName": "Homo sapiens", "taxonId": 9606},
                "ncbiGi": "269849759",
                "proteomes": [{"id": "UP000005640", "component": "Chromosome 17"}],
            },
            # An inactive record is still filtered out by the active-only rule.
            {"database": "EMBL", "id": "OLD", "active": False},
        ],
        "sequenceFeatures": [],
    }
    response = Mock(headers={})
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    monkeypatch.setattr(
        "tooluniverse.uniparc_tool.requests.get", lambda *a, **k: response
    )

    result = _tool().run({"upi": "UPI000002ED67"})
    xrefs = result["data"]["cross_references"]
    assert len(xrefs) == 1  # active-only filter unchanged
    xr = xrefs[0]

    # The provenance that was dropped, each measured from the live record.
    assert xr["version"] == 4
    assert xr["version_i"] == 4
    assert xr["created"] == "2009-11-24"
    assert xr["last_updated"] == "2026-11-04"
    assert xr["ncbi_gi"] == "269849759"
    assert xr["proteomes"] == [{"id": "UP000005640", "component": "Chromosome 17"}]

    # The fields it always carried are untouched.
    assert xr["database"] == "UniProtKB/Swiss-Prot"
    assert xr["id"] == "P04637"
    assert xr["taxon_id"] == 9606
