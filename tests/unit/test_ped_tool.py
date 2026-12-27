"""Unit tests for the PED (Protein Ensemble Database) tool.

All network access is mocked; no live HTTP is performed.
"""

from unittest.mock import MagicMock, patch

import pytest
import requests

from tooluniverse.ped_tool import PEDTool

pytestmark = pytest.mark.unit


# A PED entry payload resembling /v1/entries/PED00001, including the stray
# non-dict element the live API returns inside the chains list.
_ENTRY = {
    "entry_id": "PED00001",
    "version": 1,
    "creation_date": "2023-01-30T09:11:42",
    "description": {
        "title": "Structural ensemble of pSic1 (1-90)",
        "authors": [{"name": "Tanja Mittag"}],
    },
    "construct_chains": [{"chain_name": "A", "fragments": [{"uniprot_acc": "P38634"}]}],
    "ensembles_type": None,
    "ensembles": [
        {
            "ensemble_id": "e001",
            "models": 11,
            "ensemble_details": {
                "only_CA": False,
                "chains": [
                    {
                        "chain_name": "A",
                        "chain_type": "protein",
                        "sequence": "GSMTP",
                        "residues": [
                            {"res_num": 1, "res_name": "GLY", "res_aa": "G"},
                            {"res_num": 2, "res_name": "SER", "res_aa": "S"},
                        ],
                    },
                    "input_ensemble",
                ],
            },
        },
        {"ensemble_id": "e002", "models": 5, "ensemble_details": {"chains": []}},
    ],
}

_SEARCH = {
    "count": 29,
    "limit": 3,
    "offset": 0,
    "result": [
        {
            "entry_id": "PED00037",
            "description": {
                "title": "Solution Structure of p53-TAD::Cbp-TAZ1",
                "publication_identifier": None,
            },
        }
    ],
}


def _resp(json_data=None, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json = MagicMock(return_value=json_data)
    err = requests.exceptions.HTTPError()
    err.response = MagicMock(status_code=status)
    resp.raise_for_status = MagicMock(side_effect=None if status < 400 else err)
    return resp


def _tool(operation):
    return PEDTool(
        {
            "name": f"PED_{operation}",
            "type": "PEDTool",
            "fields": {"operation": operation},
        }
    )


def test_search_entries_passes_uniprot_filter_and_maps_rows():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_SEARCH)) as g:
        out = _tool("search_entries").run({"uniprot_acc": "P04637", "limit": 3})
    assert out["status"] == "success"
    assert out["uniprot_acc"] == "P04637"
    assert out["count"] == 29
    assert out["returned"] == 1
    assert out["data"][0]["entry_id"] == "PED00037"
    # the uniprot_acc filter must be forwarded to the API call
    assert g.call_args.kwargs["params"]["uniprot_acc"] == "P04637"


def test_search_entries_clamps_limit():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_SEARCH)) as g:
        _tool("search_entries").run({"limit": 9999})
    assert g.call_args.kwargs["params"]["limit"] == 100


def test_get_entry_summarises_ensembles_and_skips_stray_chain():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_ENTRY)):
        out = _tool("get_entry").run({"ped_id": "ped00001"})
    assert out["status"] == "success"
    data = out["data"]
    assert data["entry_id"] == "PED00001"
    assert data["num_ensembles"] == 2
    # construct_chains kept in full (UniProt mapping preserved)
    assert data["construct_chains"][0]["fragments"][0]["uniprot_acc"] == "P38634"
    e0 = data["ensembles"][0]
    assert e0["ensemble_id"] == "e001"
    # the stray 'input_ensemble' string is skipped, leaving one real chain
    assert len(e0["chains"]) == 1
    assert e0["chains"][0]["num_residues"] == 2
    # per-residue arrays are not inlined in the entry summary
    assert "residues" not in e0["chains"][0]
    assert e0["ensemble_pdb_url"].endswith(
        "/entries/PED00001/ensembles/e001/ensemble-pdb"
    )


def test_get_entry_requires_ped_id():
    out = _tool("get_entry").run({})
    assert out["status"] == "error"
    assert "ped_id" in out["error"]


def test_get_ensemble_returns_residues_and_skips_stray_chain():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_ENTRY)):
        out = _tool("get_ensemble").run({"ped_id": "PED00001", "ensemble_id": "e001"})
    assert out["status"] == "success"
    data = out["data"]
    assert data["models"] == 11
    assert len(data["chains"]) == 1
    assert len(data["chains"][0]["residues"]) == 2


def test_get_ensemble_unknown_id_lists_available():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_ENTRY)):
        out = _tool("get_ensemble").run({"ped_id": "PED00001", "ensemble_id": "zzz"})
    assert out["status"] == "error"
    assert "e001" in out["error"] and "e002" in out["error"]


def test_http_404_maps_to_not_found():
    with patch(
        "tooluniverse.ped_tool.requests.get", return_value=_resp(None, status=404)
    ):
        out = _tool("get_entry").run({"ped_id": "PED99999"})
    assert out["status"] == "error"
    assert out["error"] == "Not found in PED"


def test_timeout_is_caught():
    with patch(
        "tooluniverse.ped_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        out = _tool("get_entry").run({"ped_id": "PED00001"})
    assert out["status"] == "error"
    assert "Timeout" in out["error"]


def test_unknown_operation():
    out = _tool("bogus").run({})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]
