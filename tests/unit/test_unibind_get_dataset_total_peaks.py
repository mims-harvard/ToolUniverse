"""Guard: UniBind get_dataset surfaces total_peaks.

The UniBind dataset detail record carries ``total_peaks`` -- the number of
ChIP-seq peaks underlying the experiment -- on every dataset (confirmed live
on 8/8 sampled datasets, and it is also returned by UniBind_search_datasets
rows). ``_get_dataset`` built its output dict without it, so a caller who
drilled into one dataset's binding-site detail lost the size of the experiment
it came from while the call reported success.

The record shape below is copied from the live
EXP059548...ABD-A dataset; the network is mocked so a regression that re-drops
the field is caught offline.
"""

import pytest

from tooluniverse.unibind_tool import UniBindRESTTool

pytestmark = pytest.mark.unit


# Trimmed from the live detail record for
# EXP059548.KC167_developmental_stage_6-12h_embryo.ABD-A.
_LIVE_DETAIL = {
    "tf_id": "EXP059548.KC167_developmental_stage_6-12h_embryo.ABD-A",
    "tf_name": "ABD-A",
    "total_peaks": "9180",
    "cell_line": ["KC167 (developmental stage: 6-12h embryo)"],
    "biological_condition": ["Genotype: pMT-eGFP-AbdA;"],
    "identifier": ["EXP059548", "GSE122574"],
    "jaspar_id": ["MA0206.1"],
    "prediction_models": ["DAMO"],
    "tfbs": [
        {
            "DAMO": [
                {
                    "jaspar_id": "MA0206",
                    "jaspar_version": "1",
                    "total_tfbs": "79",
                    "score_threshold": "94.1",
                    "distance_threshold": "14",
                    "adj_centrimo_pvalue": 0.0,
                    "bed_url": "https://unibind.uio.no/x.bed",
                    "fasta_url": "https://unibind.uio.no/x.fa",
                    "summary_plot_url": "https://unibind.uio.no/x.png",
                }
            ]
        }
    ],
}


class _Resp:
    status_code = 200

    def raise_for_status(self):
        pass

    def json(self):
        return _LIVE_DETAIL


def _tool():
    return UniBindRESTTool(
        {
            "name": "UniBind_get_dataset",
            "type": "UniBindRESTTool",
            "fields": {"operation": "get_dataset"},
        }
    )


def test_get_dataset_surfaces_total_peaks(monkeypatch):
    """get_dataset output carries total_peaks from the detail record."""
    tool = _tool()
    monkeypatch.setattr(tool.session, "get", lambda *a, **k: _Resp())
    out = tool.run(
        {
            "operation": "get_dataset",
            "dataset_id": "EXP059548.KC167_developmental_stage_6-12h_embryo.ABD-A",
        }
    )
    assert out["status"] == "success"
    assert "total_peaks" in out["data"], "total_peaks dropped from get_dataset"
    assert out["data"]["total_peaks"] == "9180"
