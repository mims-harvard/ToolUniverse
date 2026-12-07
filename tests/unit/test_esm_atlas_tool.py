"""Unit tests for the ESM Metagenomic Atlas tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.esm_atlas_tool import ESMAtlasTool

pytestmark = pytest.mark.unit

_PDB_TEXT = "HEADER    ESMFOLD\nATOM      1  N   MET A   1\nTER\nEND\n"
_CONF = {"ptm": 0.897, "plddt": [90.0, 80.0, 70.0], "pae": [[0, 1], [1, 0]]}
_SEQ = {"sequence": "MNRMRSR"}


def _resp(*, text=None, json_data=None, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text if text is not None else ""
    if json_data is not None:
        resp.json = MagicMock(return_value=json_data)
    else:
        resp.json = MagicMock(side_effect=ValueError("no json"))
    err = requests.exceptions.HTTPError()
    err.response = MagicMock(status_code=status)
    resp.raise_for_status = MagicMock(side_effect=None if status < 400 else err)
    return resp


def _tool(operation):
    return ESMAtlasTool(
        {
            "name": f"ESMAtlas_{operation}",
            "type": "ESMAtlasTool",
            "fields": {"operation": operation},
        }
    )


def test_get_structure_pdb():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        return_value=_resp(text=_PDB_TEXT),
    ) as g:
        out = _tool("get_structure").run({"mgnify_id": "MGYP000911143359"})
    assert out["status"] == "success"
    assert out["format"] == "pdb"
    assert out["structure"] == _PDB_TEXT
    assert g.call_args.args[0].endswith("/fetchPredictedStructure/MGYP000911143359")


def test_get_structure_mmcif_uses_cif_suffix():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        return_value=_resp(text="loop_\n"),
    ) as g:
        out = _tool("get_structure").run(
            {"mgnify_id": "MGYP000911143359", "format": "mmcif"}
        )
    assert out["format"] == "mmcif"
    assert g.call_args.args[0].endswith("MGYP000911143359.cif")


def test_get_structure_rejects_bad_format():
    out = _tool("get_structure").run({"mgnify_id": "MGYP1", "format": "xyz"})
    assert out["status"] == "error"
    assert "format" in out["error"]


def test_get_confidence_computes_mean_and_omits_pae_by_default():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        return_value=_resp(json_data=_CONF),
    ):
        out = _tool("get_confidence").run({"mgnify_id": "MGYP000911143359"})
    assert out["status"] == "success"
    data = out["data"]
    assert data["ptm"] == 0.897
    assert data["mean_plddt"] == 80.0
    assert data["num_residues"] == 3
    assert "pae" not in data


def test_get_confidence_includes_pae_when_requested():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        return_value=_resp(json_data=_CONF),
    ):
        out = _tool("get_confidence").run(
            {"mgnify_id": "MGYP000911143359", "include_pae": True}
        )
    assert out["data"]["pae"] == [[0, 1], [1, 0]]


def test_get_sequence():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        return_value=_resp(json_data=_SEQ),
    ):
        out = _tool("get_sequence").run({"mgnify_id": "MGYP000911143359"})
    assert out["status"] == "success"
    assert out["sequence"] == "MNRMRSR"
    assert out["length"] == 7


def test_404_uses_reason_body():
    resp = _resp(json_data={"reason": "FOO not found."}, status=404)
    with patch("tooluniverse.esm_atlas_tool.requests.get", return_value=resp):
        out = _tool("get_sequence").run({"mgnify_id": "FOO"})
    assert out["status"] == "error"
    assert out["error"] == "FOO not found."


def test_missing_id():
    out = _tool("get_structure").run({})
    assert out["status"] == "error"
    assert "mgnify_id" in out["error"]


def test_timeout():
    with patch(
        "tooluniverse.esm_atlas_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        out = _tool("get_sequence").run({"mgnify_id": "MGYP1"})
    assert out["status"] == "error"
    assert "Timeout" in out["error"]


def test_unknown_operation():
    out = _tool("bogus").run({})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]
