"""Guard: IUPred3 surfaces information the API answered but the wrapper dropped.

Measured live on 2026-12-12 against https://iupred3.elte.hu for P04637, before
the fix:

* redox mode answers TWO per-residue score series, ``iupred2_redox_minus``
  (reduced) and ``iupred2_redox_plus`` (oxidised), that differ on 370 of 393
  residues (mean 0.6746 reduced vs 0.5692 oxidised). The wrapper read only the
  reduced series as ``disorder_score`` and discarded the oxidised one, so the
  caller could neither see the oxidised state nor tell which state they had --
  the oxidised/reduced comparison is the entire point of redox mode.
* every non-redox mode answers ``exp_dis``, IUPred3's own per-residue disorder
  call ('1' disordered / '0' ordered / '?' undetermined), which the wrapper
  never surfaced.

These assert the dropped substance by key, and fail against the pre-fix module.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.iupred3_tool import IUPred3Tool

pytestmark = pytest.mark.unit


def _urlopen_returning(payload):
    """Patch target that makes urllib.request.urlopen yield this JSON body."""
    body = json.dumps(payload).encode("utf-8")

    def _factory(*_args, **_kwargs):
        cm = MagicMock()
        resp = MagicMock()
        resp.read.return_value = body
        cm.__enter__.return_value = resp
        cm.__exit__.return_value = False
        return cm

    return _factory


def test_redox_surfaces_both_oxidised_and_reduced_states():
    # Reduced and oxidised diverge on residues 2 and 3.
    payload = {
        "sequence": "MEEP",
        "type": "long",
        "iupred2_redox_minus": [0.90, 0.80, 0.20, 0.10],
        "iupred2_redox_plus": [0.90, 0.40, 0.60, 0.10],
        "redox_sensitive_regions": [[2, 3]],
    }
    with patch(
        "tooluniverse.iupred3_tool.urllib.request.urlopen",
        side_effect=_urlopen_returning(payload),
    ):
        result = IUPred3Tool({}).run({"accession": "P04637", "iupred_type": "redox"})

    data = result["data"]
    # The oxidised-state series must reach the caller, per residue...
    ox = [r.get("disorder_score_oxidized") for r in data["per_residue"]]
    assert ox == [0.9, 0.4, 0.6, 0.1]
    # ...and the primary disorder_score stays the reduced state.
    reduced = [r["disorder_score"] for r in data["per_residue"]]
    assert reduced == [0.9, 0.8, 0.2, 0.1]
    # ...and as a summary and its own regions, plus a disclosure of which is which.
    assert data["mean_disorder_score_oxidized"] == pytest.approx(0.5)
    assert data["disordered_regions_oxidized"] == [
        {"start": 1, "end": 1, "length": 1},
        {"start": 3, "end": 3, "length": 1},
    ]
    assert "redox_scores_note" in data and "oxidised" in data["redox_scores_note"]


def test_non_redox_surfaces_the_apis_own_per_residue_disorder_call():
    payload = {
        "sequence": "MEEP",
        "type": "long",
        "iupred2": [0.90, 0.80, 0.20, 0.10],
        "exp_dis": ["1", "1", "0", "?"],
    }
    with patch(
        "tooluniverse.iupred3_tool.urllib.request.urlopen",
        side_effect=_urlopen_returning(payload),
    ):
        result = IUPred3Tool({}).run({"accession": "P04637"})

    calls = [r.get("predicted_disorder") for r in result["data"]["per_residue"]]
    assert calls == ["1", "1", "0", "?"]
