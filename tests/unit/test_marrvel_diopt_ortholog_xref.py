"""Guard: MARRVEL DIOPT orthologs surface the model-organism database IDs.

DIOPT answers each ortholog's ``gene2`` with the identifiers that address it
in its own resource -- ``gene2.xref`` (``ensemblId``; ``mgiId`` for mouse and
``zfinId`` / ``rgdId`` etc. for the other organisms) and ``flyBaseId`` for fly.
The wrapper used to keep only symbol / Entrez / UniProt, so an ortholog it
proposed as a model could not be opened in MGI, FlyBase or Ensembl -- the step
the tool's own description ("pick a model organism") is for. These assertions
go red on origin/main, which dropped the whole xref.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.marrvel_tool import MARRVELDioptOrthologTool

pytestmark = pytest.mark.unit


def _response(payload, status=200):
    response = MagicMock(status_code=status)
    response.json.return_value = payload
    return response


# Two orthologs as MARRVEL's /diopt/ortholog endpoint answers them: a mouse hit
# carrying an MGI id and an Ensembl id, and a fly hit carrying a FlyBase id.
_DIOPT_PAYLOAD = [
    {
        "entrezId1": 7157,
        "taxonId1": 9606,
        "entrezId2": 22059,
        "taxonId2": 10090,
        "score": 12,
        "confidence": "high",
        "bestScore": True,
        "bestScoreRev": True,
        "gene1": {"symbol": "TP53", "entrezId": 7157},
        "gene2": {
            "symbol": "Trp53",
            "entrezId": 22059,
            "uniprotKBId": "P02340",
            "locusType": "gene with protein product",
            "xref": {"mgiId": "MGI:98834", "ensemblId": "ENSMUSG00000059552"},
        },
    },
    {
        "entrezId1": 7157,
        "taxonId1": 9606,
        "entrezId2": 2768677,
        "taxonId2": 7227,
        "score": 7,
        "confidence": "moderate",
        "bestScore": True,
        "bestScoreRev": False,
        "gene1": {"symbol": "TP53", "entrezId": 7157},
        "gene2": {
            "symbol": "p53",
            "entrezId": 2768677,
            "uniprotKBId": "A0A0B4K7P1",
            "flyBaseId": "FBgn0039044",
            "locusType": "Dmel_CG33336",
            "xref": {},
        },
    },
]


def _run_with_payload():
    with patch("tooluniverse.marrvel_tool.requests.get") as get:
        get.return_value = _response(_DIOPT_PAYLOAD)
        # entrez_id path skips symbol resolution, so the only GET is the DIOPT call.
        return MARRVELDioptOrthologTool({}).run({"entrez_id": 7157})


def test_diopt_ortholog_surfaces_mouse_mgi_and_ensembl_ids():
    result = _run_with_payload()
    assert result["status"] == "success"
    orthologs = {o["ortholog_symbol"]: o for o in result["data"]["orthologs"]}

    mouse = orthologs["Trp53"]
    assert mouse["ortholog_mgi_id"] == "MGI:98834"
    assert mouse["ortholog_ensembl_id"] == "ENSMUSG00000059552"
    assert mouse["ortholog_xref"] == {
        "mgiId": "MGI:98834",
        "ensemblId": "ENSMUSG00000059552",
    }


def test_diopt_ortholog_surfaces_fly_flybase_id_and_locus_type():
    result = _run_with_payload()
    orthologs = {o["ortholog_symbol"]: o for o in result["data"]["orthologs"]}

    fly = orthologs["p53"]
    assert fly["ortholog_flybase_id"] == "FBgn0039044"
    assert fly["ortholog_locus_type"] == "Dmel_CG33336"
