"""Guard: VDJdb search rows surface all 22 columns, not the first 16.

VDJdb's ``/api/database/search`` answers 22 columns per row (confirmed live
against ``/api/database/meta``: ``numberOfColumns == 22``). The wrapper's
``COLUMN_NAMES`` list stopped at ``vdjdb.score`` (index 15), so every record
returned by ``search_cdr3`` and ``get_antigen_specificity`` silently dropped
the six trailing columns:

* ``TCR_hash`` -- the deduplication hash.
* ``evidence.validation.same.study`` / ``evidence.validation.independent`` --
  whether the specificity was validated again in the same study or by an
  independent one. This is the experimental evidence a curated database of
  "experimentally verified antigen specificity" exists to carry.
* ``evidence.structure.native`` / ``evidence.structure.contacts`` /
  ``evidence.structure.quality`` -- whether a native or modelled TCR-pMHC
  structure supports the specificity.

The row shape below is copied from the live response for epitope GILGFVFTL;
the test mocks the network so a regression that re-truncates the column list
is caught offline.
"""

import pytest

from tooluniverse.vdjdb_tool import VDJDBTool, COLUMN_NAMES, _parse_row

pytestmark = pytest.mark.unit


# Copied from a live /api/database/search row (epitope GILGFVFTL). 22 entries.
_LIVE_ENTRIES = [
    "TRB",  # gene
    "CASSIRSSYEQYF",  # cdr3
    "TRBV19*01",  # v.segm
    "TRBJ2-7*01",  # j.segm
    "HomoSapiens",  # species
    "HLA-A*02:01",  # mhc.a
    "B2M",  # mhc.b
    "MHCI",  # mhc.class
    "GILGFVFTL",  # antigen.epitope
    "M1",  # antigen.gene
    "InfluenzaA",  # antigen.species
    "PMID:28636589",  # reference.id
    "{}",  # method
    "{}",  # meta
    "{}",  # cdr3fix
    "1",  # vdjdb.score
    "",  # TCR_hash
    "True",  # evidence.validation.same.study
    "True",  # evidence.validation.independent
    "false",  # evidence.structure.native
    "false",  # evidence.structure.contacts
    "false",  # evidence.structure.quality
]

# The six columns that used to be dropped, with a reason each is kept.
_EVIDENCE_COLUMNS = {
    "TCR_hash": "clonotype deduplication key",
    "evidence.validation.same.study": "same-study replication of the specificity",
    "evidence.validation.independent": "independent confirmation of the specificity",
    "evidence.structure.native": "native TCR-pMHC structure support",
    "evidence.structure.contacts": "structural model with resolved contacts",
    "evidence.structure.quality": "good-quality structural model support",
}


def test_column_names_cover_every_upstream_column():
    """COLUMN_NAMES maps all 22 upstream columns, including the evidence ones."""
    # VDJdb answers 22 columns; the mapping must not stop short of them.
    assert len(COLUMN_NAMES) == 22
    for col in _EVIDENCE_COLUMNS:
        assert col in COLUMN_NAMES


def test_parse_row_surfaces_the_evidence_columns():
    """A parsed row carries the six previously-dropped evidence columns."""
    record = _parse_row(_LIVE_ENTRIES, {"pairedID": "0"})
    for col in _EVIDENCE_COLUMNS:
        assert col in record, f"{col} dropped from parsed record"
    assert record["evidence.validation.independent"] == "True"
    assert record["evidence.structure.native"] == "false"


def _mock_search(monkeypatch, entries):
    raw = {
        "page": 0,
        "pageSize": 25,
        "pageCount": 1,
        "recordsFound": 1,
        "rows": [{"entries": entries, "metadata": {"pairedID": "0"}}],
    }

    def fake_post(self, filters, **kwargs):
        return {"ok": True, "data": raw}

    monkeypatch.setattr(VDJDBTool, "_post_search", fake_post)


def test_search_cdr3_record_carries_evidence(monkeypatch):
    """search_cdr3 records surface the evidence columns."""
    _mock_search(monkeypatch, _LIVE_ENTRIES)
    tool = VDJDBTool({"name": "VDJDB_search_cdr3", "type": "VDJDBTool"})
    out = tool.run(
        {"operation": "search_cdr3", "cdr3": "CASSIRSSYEQYF", "page_size": 25}
    )
    assert out["status"] == "success"
    rec = out["data"]["records"][0]
    for col in _EVIDENCE_COLUMNS:
        assert col in rec, f"{col} missing from search_cdr3 record"


def test_get_antigen_specificity_record_carries_evidence(monkeypatch):
    """get_antigen_specificity records surface the evidence columns."""
    _mock_search(monkeypatch, _LIVE_ENTRIES)
    tool = VDJDBTool({"name": "VDJDB_get_antigen_specificity", "type": "VDJDBTool"})
    out = tool.run(
        {"operation": "get_antigen_specificity", "epitope": "GILGFVFTL", "page_size": 25}
    )
    assert out["status"] == "success"
    rec = out["data"]["records"][0]
    for col in _EVIDENCE_COLUMNS:
        assert col in rec, f"{col} missing from get_antigen_specificity record"
