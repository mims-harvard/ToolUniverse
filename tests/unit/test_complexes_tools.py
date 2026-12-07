"""Unit tests for the CORUM and hu.MAP 3.0 protein-complex tools.

All network access is mocked so these tests run offline and deterministically.
"""

from unittest.mock import patch

import pytest
import requests

from tooluniverse import corum_tool
from tooluniverse.corum_tool import CORUMTool
from tooluniverse import humap3_tool
from tooluniverse.humap3_tool import HuMAP3Tool

pytestmark = pytest.mark.unit


class _FakeResponse:
    def __init__(self, json_data=None, status_code=200):
        self._json = json_data
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.exceptions.HTTPError(f"HTTP {self.status_code}")
            err.response = self
            raise err

    def json(self):
        return self._json


# --------------------------------------------------------------------------- #
# CORUM
# --------------------------------------------------------------------------- #
def _corum_tool(operation):
    return CORUMTool(
        {"name": "t", "type": "CORUMTool", "fields": {"operation": operation}}
    )


def test_corum_search_success():
    """CORUM search returns the paginated envelope and passes params through."""
    payload = {
        "items": [
            {"complex_id": 964, "complex_name": "BRCA1-RAD50-MRE11-NBS1 complex"}
        ],
        "total": 45,
        "page": 1,
        "size": 3,
        "pages": 15,
    }
    with patch.object(
        corum_tool.requests, "get", return_value=_FakeResponse(payload)
    ) as m:
        out = _corum_tool("search_complexes").run({"query": "BRCA1", "size": 3})
    assert out["status"] == "success"
    assert out["total"] == 45
    assert out["data"][0]["complex_id"] == 964
    # value/page/size are passed through to the public search endpoint
    _, kwargs = m.call_args
    assert kwargs["params"]["value"] == "BRCA1"
    assert kwargs["params"]["size"] == 3


def test_corum_search_missing_query():
    """CORUM search without a query returns an error envelope."""
    out = _corum_tool("search_complexes").run({})
    assert out["status"] == "error"
    assert "query" in out["error"]


def test_corum_get_complex_success():
    """CORUM get_complex returns the full record on success."""
    payload = {
        "complex_id": 964,
        "complex_name": "BRCA1-RAD50-MRE11-NBS1 complex",
        "subunits": [],
    }
    with patch.object(corum_tool.requests, "get", return_value=_FakeResponse(payload)):
        out = _corum_tool("get_complex").run({"complex_id": 964})
    assert out["status"] == "success"
    assert out["data"]["complex_id"] == 964


def test_corum_get_complex_bad_id():
    """CORUM get_complex rejects a non-integer complex_id."""
    out = _corum_tool("get_complex").run({"complex_id": "not-an-int"})
    assert out["status"] == "error"


def test_corum_http_error_returns_envelope():
    """CORUM HTTP errors become an error envelope, not an exception."""
    with patch.object(
        corum_tool.requests, "get", return_value=_FakeResponse(status_code=503)
    ):
        out = _corum_tool("get_complex").run({"complex_id": 964})
    assert out["status"] == "error"
    assert "503" in out["error"]


def test_corum_timeout_returns_envelope():
    """CORUM timeouts become an error envelope, not an exception."""
    with patch.object(
        corum_tool.requests, "get", side_effect=requests.exceptions.Timeout()
    ):
        out = _corum_tool("search_complexes").run({"query": "BRCA1"})
    assert out["status"] == "error"
    assert "Timeout" in out["error"]


def test_corum_unknown_operation():
    """An unknown CORUM operation returns an error envelope."""
    out = _corum_tool("bogus").run({"query": "x"})
    assert out["status"] == "error"
    assert "Unknown operation" in out["error"]


# --------------------------------------------------------------------------- #
# hu.MAP 3.0
# --------------------------------------------------------------------------- #
_FAKE_CSV = (
    "HuMAP3_ID,ComplexConfidence,Uniprot_ACCs,genenames\n"
    "huMAP3_00011.1,1,P00519 Q99759,ABL1 MAP3K3\n"
    "huMAP3_00000.1,1,P20963 Q9NWV4,CD247 CACFD1\n"
)


def _reset_humap_cache():
    humap3_tool._COMPLEXES = None
    humap3_tool._GENE_INDEX = None
    humap3_tool._UNIPROT_INDEX = None


def _humap_tool(operation):
    return HuMAP3Tool(
        {"name": "t", "type": "HuMAP3Tool", "fields": {"operation": operation}}
    )


def _load_fake(monkeypatch_target_written, tmp_path):
    """Write the fake CSV to the module cache path and point the module at it."""
    cache = tmp_path / "humap3.csv"
    cache.write_text(_FAKE_CSV)
    return str(cache)


def test_humap_by_gene_success(tmp_path):
    """hu.MAP by-gene lookup is case-insensitive and returns matching complexes."""
    _reset_humap_cache()
    cache = _load_fake(None, tmp_path)
    with patch.object(humap3_tool, "_CACHE_PATH", cache):
        out = _humap_tool("get_complexes_by_gene").run({"gene": "abl1"})
    assert out["status"] == "success"
    assert out["count"] == 1
    assert out["data"][0]["complex_id"] == "huMAP3_00011.1"
    assert out["data"][0]["genes"] == ["ABL1", "MAP3K3"]
    _reset_humap_cache()


def test_humap_by_protein_success(tmp_path):
    """hu.MAP by-protein lookup returns complexes for a UniProt accession."""
    _reset_humap_cache()
    cache = _load_fake(None, tmp_path)
    with patch.object(humap3_tool, "_CACHE_PATH", cache):
        out = _humap_tool("get_complexes_by_protein").run(
            {"uniprot_accession": "P20963"}
        )
    assert out["status"] == "success"
    assert out["count"] == 1
    assert out["data"][0]["complex_id"] == "huMAP3_00000.1"
    _reset_humap_cache()


def test_humap_get_complex_not_found(tmp_path):
    """hu.MAP get_complex returns an error for an unknown id."""
    _reset_humap_cache()
    cache = _load_fake(None, tmp_path)
    with patch.object(humap3_tool, "_CACHE_PATH", cache):
        out = _humap_tool("get_complex").run({"complex_id": "huMAP3_99999.9"})
    assert out["status"] == "error"
    assert "No hu.MAP" in out["error"]
    _reset_humap_cache()


def test_humap_missing_param():
    """hu.MAP by-gene without a gene returns an error envelope."""
    out = _humap_tool("get_complexes_by_gene").run({})
    assert out["status"] == "error"
    assert "gene" in out["error"]


def test_humap_download_failure_returns_envelope(tmp_path):
    """A hu.MAP download failure becomes an error envelope."""
    _reset_humap_cache()
    missing = str(tmp_path / "does_not_exist.csv")
    with patch.object(humap3_tool, "_CACHE_PATH", missing):
        with patch.object(
            humap3_tool.requests, "get", side_effect=requests.exceptions.Timeout()
        ):
            out = _humap_tool("get_complexes_by_gene").run({"gene": "ABL1"})
    assert out["status"] == "error"
    assert "Timeout" in out["error"]
    _reset_humap_cache()
