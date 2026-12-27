"""Guard: L1000FWD_sig_search must disclose the /result/topn row cap.

The L1000FWD /result/topn endpoint returns only the top-ranked signatures per
direction (50 in practice). The wrapper sliced that list to n_results and
reported n_results as the length it actually got, so a caller asking for 200
hits received 50 with nothing to say whether 50 was all there was or a ceiling
the endpoint imposed -- a silent row-axis cap. The fix adds a metadata block
(requested / returned / available_in_direction / truncated / note). Restoring
the old return (no metadata key) turns the truncation assertions red.
"""

from typing import Any

from tooluniverse.l1000fwd_tool import L1000FWDTool

_HIT_KEYS = ("sig_id", "scores", "combined_scores", "zscores", "pvals", "qvals")


def _hits(prefix: str, n: int) -> list[dict[str, Any]]:
    return [
        {
            "sig_id": f"{prefix}_{i}",
            "scores": 1.0,
            "combined_scores": float(n - i),
            "zscores": -1.0,
            "pvals": 1e-6,
            "qvals": 1e-3,
        }
        for i in range(n)
    ]


# /result/topn exposes 50 per direction regardless of how many were requested.
_TOPN = {"similar": _hits("S", 50), "opposite": _hits("O", 50)}


class _PostResponse:
    status_code = 200

    def json(self) -> dict[str, Any]:
        return {"result_id": "deadbeef"}


class _GetResponse:
    status_code = 200
    text = ""

    def json(self) -> dict[str, Any]:
        return _TOPN


def _patch(monkeypatch) -> None:
    monkeypatch.setattr(
        "tooluniverse.l1000fwd_tool.requests.post",
        lambda *a, **k: _PostResponse(),
    )
    monkeypatch.setattr(
        "tooluniverse.l1000fwd_tool.requests.get",
        lambda *a, **k: _GetResponse(),
    )


def test_request_above_ceiling_is_disclosed_not_silent(monkeypatch) -> None:
    _patch(monkeypatch)
    out = L1000FWDTool({"parameter": {}}).run(
        {
            "operation": "sig_search",
            "up_genes": ["MYC"],
            "down_genes": ["CDKN1A"],
            "n_results": 200,
            "mode": "similar",
        }
    )
    assert out["status"] == "success"
    meta = out["metadata"]
    assert meta["requested"] == 200
    assert meta["returned"] == len(out["data"]) == 50
    assert meta["available_in_direction"] == 50
    assert meta["truncated"] is True
    assert meta["opposite_direction_available"] == 50
    assert "top 50" in meta["note"]


def test_request_within_ceiling_is_not_flagged_truncated(monkeypatch) -> None:
    _patch(monkeypatch)
    out = L1000FWDTool({"parameter": {}}).run(
        {
            "operation": "sig_search",
            "up_genes": ["MYC"],
            "down_genes": ["CDKN1A"],
            "n_results": 5,
            "mode": "similar",
        }
    )
    meta = out["metadata"]
    assert meta["returned"] == 5
    assert meta["truncated"] is False
    assert "note" not in meta
