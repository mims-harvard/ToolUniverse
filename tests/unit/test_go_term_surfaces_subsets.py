"""Guard: GOAPI_get_term must surface the GO-slim subsets the API answers.

Measured live against https://api.geneontology.org/api/ontology/term/<id>: the
term record answers `subsets` (the GO-slim subsets a term belongs to, e.g.
goslim_generic, goslim_plant), populated for most terms -- GO:0005634 (nucleus)
has 13 -- plus a curator `comment` and a `creation_date`. The wrapper selected
go_id/label/definition/synonyms/xrefs/alternative_ids and dropped all three, so
a term lookup could not say which GO slims the term is placed in.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.go_api_tool import GOAPITool

pytestmark = pytest.mark.unit


# A faithful slice of a real ontology/term response, exact upstream spellings.
TERM = {
    "goid": "GO:0005634",
    "label": "nucleus",
    "definition": "A membrane-bounded organelle of eukaryotic cells.",
    "synonyms": ["cell nucleus"],
    "relatedSynonyms": [],
    "alternativeIds": ["GO:0005637"],
    "xrefs": ["Wikipedia:Cell_nucleus"],
    "subsets": ["goslim_generic", "goslim_mouse", "goslim_plant"],
    "comment": "Note that the nuclear envelope is not part of the nucleus.",
    "creation_date": "2010-01-01T00:00:00Z",
}


class _Resp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


def _run(monkeypatch):
    tool = GOAPITool({"name": "GOAPI_get_term", "fields": {"endpoint": "term"}})
    monkeypatch.setattr(
        "tooluniverse.go_api_tool.requests.get",
        lambda *a, **k: _Resp(TERM),
    )
    return tool.run({"go_id": "GO:0005634"})


def test_subsets_are_surfaced(monkeypatch):
    data = _run(monkeypatch)["data"]
    # RED on origin/main: `subsets` was never a key of the output.
    assert "subsets" in data, "GO-slim subsets dropped"
    assert data["subsets"] == ["goslim_generic", "goslim_mouse", "goslim_plant"]


def test_comment_and_creation_date_surface(monkeypatch):
    data = _run(monkeypatch)["data"]
    assert data["comment"] and "nuclear envelope" in data["comment"]
    assert data["creation_date"] == "2010-01-01T00:00:00Z"


def test_empty_curatorial_fields_are_null_not_blank(monkeypatch):
    tool = GOAPITool({"name": "GOAPI_get_term", "fields": {"endpoint": "term"}})
    bare = dict(TERM, comment="", creation_date="", subsets=[])
    monkeypatch.setattr(
        "tooluniverse.go_api_tool.requests.get", lambda *a, **k: _Resp(bare)
    )
    data = tool.run({"go_id": "GO:0005634"})["data"]
    assert data["comment"] is None and data["creation_date"] is None
    assert data["subsets"] == []
