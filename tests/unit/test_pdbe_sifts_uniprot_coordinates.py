"""Guard: PDBe SIFTS reports true UniProt coordinates, not PDB numbering.

The best_structures endpoint answers both `unp_start`/`unp_end` (UniProt
sequence numbering) and `start`/`end` (the PDB entry's observed-residue
numbering). The wrapper used to report `start`/`end` under the `uniprot_start`/
`uniprot_end` names and drop the real `unp_*` pair, so a UniProt-coverage claim
was off by the chain's offset on every row -- 1tup's TP53 DBD, UniProt 94-312,
was reported as UniProt 1-219. Each case below is a field that is the substance
of what the tool's own description promises ("UniProt sequence coverage").
"""

from unittest.mock import Mock

import pytest

from tooluniverse.pdbe_sifts_tool import PDBeSIFTSTool

pytestmark = pytest.mark.unit

# unp_* is the UniProt range (94-312); start/end is the PDB observed numbering
# (1-219). The two must not be confused.
_BEST = {
    "P04637": [
        {
            "pdb_id": "1tup",
            "chain_id": "A",
            "unp_start": 94,
            "unp_end": 312,
            "start": 1,
            "end": 219,
            "coverage": 0.557,
            "resolution": 2.2,
            "experimental_method": "X-ray diffraction",
            "tax_id": 9606,
        }
    ]
}


def _patch(monkeypatch, payload):
    response = Mock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    monkeypatch.setattr(
        "tooluniverse.pdbe_sifts_tool.requests.get",
        lambda *args, **kwargs: response,
    )


def _tool(endpoint, name):
    return PDBeSIFTSTool(
        {"name": name, "fields": {"endpoint": endpoint}, "parameter": {"properties": {}}}
    )


def test_best_structures_uses_uniprot_numbering(monkeypatch):
    _patch(monkeypatch, _BEST)
    s = _tool("best_structures", "PDBeSIFTS_get_best_structures").run(
        {"uniprot_accession": "P04637"}
    )["data"]["structures"][0]
    # The UniProt coordinates are unp_start/unp_end, not start/end.
    assert s["uniprot_start"] == 94
    assert s["uniprot_end"] == 312
    # The PDB observed numbering is disclosed under its own name.
    assert s["pdb_start"] == 1
    assert s["pdb_end"] == 219


def test_all_structures_uses_uniprot_numbering(monkeypatch):
    _patch(monkeypatch, _BEST)
    chain = _tool("uniprot_to_pdb", "PDBeSIFTS_get_all_structures").run(
        {"uniprot_accession": "P04637"}
    )["data"]["pdb_entries"][0]["chains"][0]
    assert chain["uniprot_start"] == 94
    assert chain["uniprot_end"] == 312
    assert chain["pdb_start"] == 1
    assert chain["pdb_end"] == 219


def test_pdb_to_uniprot_carries_mapping_confidence(monkeypatch):
    _patch(
        monkeypatch,
        {
            "1tup": {
                "UniProt": {
                    "P04637": {
                        "identifier": "P53_HUMAN",
                        "mappings": [
                            {
                                "chain_id": "A",
                                "start": {"residue_number": 1, "author_residue_number": 94},
                                "end": {"residue_number": 219, "author_residue_number": 312},
                                "unp_start": 94,
                                "unp_end": 312,
                                "coverage": 0.557,
                                "identity": 1.0,
                            }
                        ],
                    }
                }
            }
        },
    )
    m = _tool("pdb_to_uniprot", "PDBeSIFTS_get_pdb_to_uniprot").run({"pdb_id": "1tup"})[
        "data"
    ]["proteins"][0]["chain_mappings"][0]
    # coverage and identity are the SIFTS mapping confidence, dropped before.
    assert m["coverage"] == 0.557
    assert m["identity"] == 1.0
    assert m["uniprot_start"] == 94
    assert m["pdb_start_author"] == 94
