"""Guard: PDBe validation surfaces every percentile metric and residue detail.

The global-percentiles endpoint returns a variable metric set depending on the
experimental method. The wrapper used to read only three (Ramachandran, rotamer,
clashscore) and silently drop the rest -- notably `percent-RSRZ-outliers`
(real-space electron-density fit, the headline X-ray reliability metric),
`DCC_Rfree` and `RNAsuiteness`. An RNA entry such as 1EHZ has neither
Ramachandran nor rotamer scores, so the old wrapper returned clashscore alone.

The residue-level outlier summary carries `model_id`, `author_insertion_code`
and `alt_code`, which locate an outlier uniquely; dropping them collapsed e.g.
52 and 52A and merged a multi-model (NMR) entry's models into one list.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.pdbe_validation_tool import PDBeValidationTool

pytestmark = pytest.mark.unit


def _patch(monkeypatch, payload):
    response = Mock()
    response.json.return_value = payload
    response.raise_for_status.return_value = None
    monkeypatch.setattr(
        "tooluniverse.pdbe_validation_tool.requests.get",
        lambda *args, **kwargs: response,
    )


def _tool(endpoint, name):
    return PDBeValidationTool(
        {"name": name, "fields": {"endpoint": endpoint}, "parameter": {"properties": {}}}
    )


def _metric(raw):
    return {"rawvalue": raw, "absolute": 50.0, "relative": 50.0}


def test_quality_scores_surface_rsrz_and_dcc(monkeypatch):
    # An X-ray entry (1cbs-shaped) carries five metrics.
    _patch(
        monkeypatch,
        {
            "1cbs": {
                "percent-RSRZ-outliers": _metric(0.0),
                "percent-rama-outliers": _metric(0.0),
                "percent-rota-outliers": _metric(2.44),
                "DCC_Rfree": _metric(0.1871),
                "clashscore": _metric(4.01),
            }
        },
    )
    m = _tool("quality_scores", "PDBeValidation_get_quality_scores").run(
        {"pdb_id": "1cbs"}
    )["data"]["quality_metrics"]
    # RSRZ (density fit) and DCC_Rfree were dropped by the old three-metric read.
    assert "rsrz_outliers" in m
    assert m["rsrz_outliers"]["raw_value"] == 0.0
    assert "dcc_rfree" in m
    assert m["dcc_rfree"]["raw_value"] == 0.1871
    assert set(m) >= {"ramachandran_outliers", "rotamer_outliers", "clashscore"}


def test_quality_scores_surface_rna_metrics(monkeypatch):
    # An RNA entry (1ehz-shaped) has no Ramachandran/rotamer at all.
    _patch(
        monkeypatch,
        {
            "1ehz": {
                "percent-RSRZ-outliers": _metric(8.06),
                "RNAsuiteness": _metric(0.71),
                "clashscore": _metric(12.71),
            }
        },
    )
    m = _tool("quality_scores", "PDBeValidation_get_quality_scores").run(
        {"pdb_id": "1ehz"}
    )["data"]["quality_metrics"]
    # Both RNA-relevant metrics were dropped; only clashscore used to survive.
    assert m["rna_suiteness"]["raw_value"] == 0.71
    assert m["rsrz_outliers"]["raw_value"] == 8.06


def test_outlier_residues_carry_model_and_altloc(monkeypatch):
    _patch(
        monkeypatch,
        {
            "6xyz": {
                "molecules": [
                    {
                        "entity_id": 1,
                        "chains": [
                            {
                                "chain_id": "A",
                                "struct_asym_id": "A",
                                "models": [
                                    {
                                        "model_id": 5,
                                        "residues": [
                                            {
                                                "residue_number": 52,
                                                "author_residue_number": 52,
                                                "author_insertion_code": "A",
                                                "alt_code": "B",
                                                "outlier_types": ["ramachandran"],
                                            }
                                        ],
                                    }
                                ],
                            }
                        ],
                    }
                ]
            }
        },
    )
    chain = _tool("outlier_residues", "PDBeValidation_get_outlier_residues").run(
        {"pdb_id": "6xyz"}
    )["data"]["molecules"][0]["chains"][0]
    assert chain["struct_asym_id"] == "A"
    res = chain["outlier_residues"][0]
    assert res["model_id"] == 5
    assert res["author_insertion_code"] == "A"
    assert res["alt_code"] == "B"
