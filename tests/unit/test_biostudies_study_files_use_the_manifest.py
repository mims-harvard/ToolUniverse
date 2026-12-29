"""biostudies_get_study_files reported "no files" for studies full of files.

The tool read the file entries out of the study record's section tree. A
BioStudies study whose files are described by a *file list* carries no file
entries in its sections at all -- its Study Component subsection holds a
``File List`` attribute naming a separate manifest file instead -- so the tool
returned ``{"data": [], "count": 0, "status": "success"}``.

Measured live on 2026-12-28 (study record vs /studies/{acc}/info):

===============  ==================  ==========
accession        files from sections  real files
===============  ==================  ==========
S-BIAD144        0                   223
S-BIAD570        0                   118
S-BIAD1024       0                    52
S-BIAD843        0                     8
===============  ==================  ==========

Every BioImage Archive S-BIAD study is in that shape. /files/{accession} is the
archive's own manifest endpoint, carries recordsTotal, and covers the
section-file studies too (E-GEOD-26319: 4 files from either route).

The fake replays both routes from the live records, so the old code still finds
its empty section tree.
"""

import pytest

pytestmark = pytest.mark.unit


# The live S-BIAD144 study record, trimmed: no `files` anywhere, the file
# manifest named only by a `File List` attribute.
STUDY_RECORD = {
    "accno": "S-BIAD144",
    "section": {
        "type": "Study",
        "attributes": [{"name": "Title", "value": "Sphingolipid labelling"}],
        "subsections": [
            {
                "type": "Author",
                "attributes": [{"name": "Name", "value": "A. N. Other"}],
            },
            {
                "type": "Study Component",
                "attributes": [
                    {"name": "Name", "value": "Experiment A"},
                    {"name": "File List", "value": "experimentA.json"},
                ],
                "subsections": [{"type": "Protocols"}],
            },
        ],
    },
}

MANIFEST_ROWS = [
    {
        "treatment": "20 \u00b5M PDMP",
        "Channel_2": "Lamp1",
        "Size": 1577024,
        "staining": "click chemistry and IF",
        "type": "file",
        "Section": "StudyComponent-1",
        "Name": "experimentA_01_WT_PDMP.czi",
        "path": "experiments/experimentA_01_WT_PDMP.czi",
        "file_position": "1",
        "cells": "WT",
        "file_type": "file",
        "isDirectory": "false",
    },
    {
        "treatment": "20 \u00b5M PDMP",
        "Size": 1572768,
        "type": "file",
        "Section": "StudyComponent-1",
        "Name": "experimentA_02_WT_PDMP.czi",
        "path": "experiments/experimentA_02_WT_PDMP.czi",
        "file_position": "2",
        "cells": "WT",
        "file_type": "file",
        "isDirectory": "false",
    },
]


class _Response:
    def __init__(self, payload, url):
        self._payload = payload
        self.url = url
        self.status_code = 200
        self.headers = {"content-type": "application/json"}

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


def _tool(monkeypatch):
    from tooluniverse.biostudies_tool import BioStudiesRESTTool

    tool = BioStudiesRESTTool({"name": "biostudies_get_study_files"})
    calls = []

    def get(url, params=None, timeout=None):
        calls.append((url, dict(params or {})))
        if "/files/" in url:
            start = (params or {}).get("start", 0)
            length = (params or {}).get("length", 100)
            return _Response(
                {
                    "recordsTotal": 223,
                    "recordsFiltered": 223,
                    "draw": 1,
                    "data": MANIFEST_ROWS[start : start + length],
                },
                url,
            )
        if url.endswith("/info"):
            return _Response({"files": 223}, url)
        return _Response(STUDY_RECORD, url)

    monkeypatch.setattr(tool.session, "get", get)
    return tool, calls


def test_file_list_study_returns_its_files_not_an_empty_list(monkeypatch):
    tool, _ = _tool(monkeypatch)

    result = tool.run({"accession": "S-BIAD144", "limit": 2})

    assert result["status"] == "success"
    assert [f["path"] for f in result["data"]] == [
        "experiments/experimentA_01_WT_PDMP.czi",
        "experiments/experimentA_02_WT_PDMP.czi",
    ]
    assert result["count"] == 2
    assert result["data"][0]["size"] == 1577024
    assert result["data"][0]["section"] == "StudyComponent-1"


def test_partial_listing_is_disclosed_with_the_real_total(monkeypatch):
    tool, _ = _tool(monkeypatch)

    result = tool.run({"accession": "S-BIAD144", "limit": 2})

    metadata = result["metadata"]
    assert metadata["records_total"] == 223
    assert metadata["returned"] == 2
    assert metadata["has_more"] is True
    assert metadata["truncated"] is True
    assert metadata["next_offset"] == 2


def test_per_file_annotations_are_carried_through(monkeypatch):
    tool, _ = _tool(monkeypatch)

    result = tool.run({"accession": "S-BIAD144", "limit": 1})

    attributes = {a["name"]: a["value"] for a in result["data"][0]["attributes"]}
    assert attributes["staining"] == "click chemistry and IF"
    assert attributes["cells"] == "WT"
    assert attributes["Channel_2"] == "Lamp1"


def test_offset_pages_through_the_manifest(monkeypatch):
    tool, calls = _tool(monkeypatch)

    result = tool.run({"accession": "S-BIAD144", "limit": 1, "offset": 1})

    assert [f["name"] for f in result["data"]] == ["experimentA_02_WT_PDMP.czi"]
    assert calls[0][1] == {"start": 1, "length": 1}


def test_an_unknown_accession_is_not_reported_as_a_study_without_files(monkeypatch):
    from tooluniverse.biostudies_tool import BioStudiesRESTTool

    tool = BioStudiesRESTTool({"name": "biostudies_get_study_files"})

    def get(url, params=None, timeout=None):
        if "/files/" in url:
            return _Response(
                {"recordsTotal": 0, "recordsFiltered": 0, "draw": 1, "data": []}, url
            )
        # BioStudies answers /studies/<unknown>/info with an empty object.
        return _Response({}, url)

    monkeypatch.setattr(tool.session, "get", get)
    result = tool.run({"accession": "NOPE-123"})

    assert result["status"] == "error"
    assert "NOPE-123" in result["error"]
