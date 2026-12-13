"""Guard: EnsemblSeq_get_id_sequence must surface the sequence version.

Measured live against https://rest.ensembl.org/sequence/id/<id>?type=...: the
id endpoint answers {id, seq, molecule, desc, version, query}. The returned
`id` is the unversioned stable id, and the wrapper dropped `version`, so the
exact versioned accession (e.g. ENSP00000269305.4) -- the thing that pins a
sequence to a specific Ensembl release -- could not be recovered from the
output. Surface `version` and the composed `versioned_id`.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.ensembl_sequence_tool import EnsemblSequenceTool

pytestmark = pytest.mark.unit


# Faithful slice of a real id-sequence response, exact upstream key spellings.
ID_RESPONSE = {
    "id": "ENSP00000269305",
    "version": 4,
    "molecule": "protein",
    "desc": None,
    "query": "ENSP00000269305",
    "seq": "MEEPQSDPSVEPPLSQ",
}


class _Resp:
    def raise_for_status(self):
        pass

    def json(self):
        return ID_RESPONSE


def _run(monkeypatch):
    tool = EnsemblSequenceTool(
        {"name": "EnsemblSeq_get_id_sequence", "fields": {"endpoint": "id_sequence"}}
    )
    monkeypatch.setattr(
        "tooluniverse.ensembl_sequence_tool.requests.get",
        lambda *a, **k: _Resp(),
    )
    return tool.run({"ensembl_id": "ENSP00000269305", "type": "protein"})


def test_version_is_surfaced(monkeypatch):
    data = _run(monkeypatch)["data"]
    # RED on origin/main: `version` was never a key of the output.
    assert data["version"] == 4
    assert data["versioned_id"] == "ENSP00000269305.4"


def test_versioned_id_falls_back_when_version_absent(monkeypatch):
    tool = EnsemblSequenceTool(
        {"name": "EnsemblSeq_get_id_sequence", "fields": {"endpoint": "id_sequence"}}
    )
    no_version = {k: v for k, v in ID_RESPONSE.items() if k != "version"}

    class _R:
        def raise_for_status(self):
            pass

        def json(self):
            return no_version

    monkeypatch.setattr(
        "tooluniverse.ensembl_sequence_tool.requests.get", lambda *a, **k: _R()
    )
    data = tool.run({"ensembl_id": "ENSP00000269305", "type": "protein"})["data"]
    assert data["version"] is None
    assert data["versioned_id"] == "ENSP00000269305"
