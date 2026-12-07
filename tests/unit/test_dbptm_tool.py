"""Unit tests for the dbPTM post-translational modification site tool.

All network access is mocked; no live HTTP is performed.
"""

import io
import tarfile
from unittest.mock import patch, MagicMock

import pytest
import requests

from tooluniverse.dbptm_tool import DbPTMTool

pytestmark = pytest.mark.unit


_DOWNLOAD_HTML = """
<html><body>
<a href="download/experiment/Phosphorylation.gz">Phosphorylation</a>
<a href="download/experiment/S-nitrosylation.gz">S-nitrosylation</a>
<a href="download/experiment/N-linked Glycosylation.gz">N-linked Glycosylation</a>
<a href="download/benchmark/Acetylation.tgz">benchmark (ignored)</a>
<a href="download/pdcData/PDC000109.csv">pdc (ignored)</a>
</body></html>
"""

# Two S-nitrosylation rows for DNM1L_HUMAN / O00429 plus one unrelated row.
_SNITRO_TSV = (
    "DNM1L_HUMAN\tO00429\t644\tS-nitrosylation\t19342591\tRKLSAREQRDCEVIERLIKSY\n"
    "DNM1L_HUMAN\tO00429\t367\tS-nitrosylation\t22178444;19101475\tTSELCGGARICYIFHETFGRT\n"
    "IKKB_HUMAN\tO14920\t179\tS-nitrosylation\t15184672\tYAKELDQGSLCTSFVGTLQYL\n"
)


def _tar_gz_bytes(member_name: str, text: str) -> bytes:
    """Build a gzipped tar archive holding one text member, like dbPTM ships."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        data = text.encode("utf-8")
        info = tarfile.TarInfo(name=member_name)
        info.size = len(data)
        tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def _resp(*, text=None, content=None, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.text = text if text is not None else ""
    resp.content = content if content is not None else b""
    resp.raise_for_status = MagicMock()
    return resp


@pytest.fixture(autouse=True)
def _clear_caches():
    """dbPTM caches at class level; reset between tests."""
    DbPTMTool._TYPES_CACHE = None
    DbPTMTool._TYPE_ROWS_CACHE = {}
    yield
    DbPTMTool._TYPES_CACHE = None
    DbPTMTool._TYPE_ROWS_CACHE = {}


def _tool(operation):
    return DbPTMTool(
        {
            "name": f"dbPTM_{operation}",
            "type": "DbPTMTool",
            "fields": {"operation": operation},
        }
    )


def test_list_ptm_types_parses_experiment_links_only():
    """Only experiment/ links become PTM types; benchmark/pdc are ignored."""
    tool = _tool("list_ptm_types")
    with patch(
        "tooluniverse.dbptm_tool.requests.get",
        return_value=_resp(text=_DOWNLOAD_HTML),
    ):
        out = tool.run({})
    assert out["status"] == "success"
    # benchmark/ and pdcData/ links must be excluded; experiment names kept.
    assert out["data"] == [
        "N-linked Glycosylation",
        "Phosphorylation",
        "S-nitrosylation",
    ]
    assert out["metadata"]["num_ptm_types"] == 3


def test_get_sites_by_accession_returns_sites_with_pmids_and_residue():
    """Accession lookup returns matching sites with PMIDs and centre residue."""
    tool = _tool("get_protein_ptm_sites")
    tar = _tar_gz_bytes("S-nitrosylation", _SNITRO_TSV)

    def fake_get(url, **kwargs):
        if url.endswith("download.php"):
            return _resp(text=_DOWNLOAD_HTML)
        return _resp(content=tar)

    with patch("tooluniverse.dbptm_tool.requests.get", side_effect=fake_get):
        out = tool.run({"ptm_type": "s-nitrosylation", "uniprot_accession": "O00429"})

    assert out["status"] == "success"
    assert out["metadata"]["total_matching"] == 2
    positions = {row["position"] for row in out["data"]}
    assert positions == {"644", "367"}
    first = out["data"][0]
    assert first["residue"] == "C"  # 21-mer centre
    assert first["pmids"] == ["19342591"]
    # The unrelated IKKB row must not leak in.
    assert all(r["uniprot_accession"] == "O00429" for r in out["data"])


def test_get_sites_by_protein_id_and_pagination():
    """protein_id lookup works and pagination metadata is emitted."""
    tool = _tool("get_protein_ptm_sites")
    tar = _tar_gz_bytes("S-nitrosylation", _SNITRO_TSV)

    def fake_get(url, **kwargs):
        if url.endswith("download.php"):
            return _resp(text=_DOWNLOAD_HTML)
        return _resp(content=tar)

    with patch("tooluniverse.dbptm_tool.requests.get", side_effect=fake_get):
        out = tool.run(
            {
                "ptm_type": "S-nitrosylation",
                "protein_id": "DNM1L_HUMAN",
                "limit": 1,
            }
        )

    assert out["status"] == "success"
    assert out["metadata"]["total_matching"] == 2
    assert out["metadata"]["returned"] == 1
    assert out["metadata"]["has_more"] is True
    assert out["metadata"]["next_offset"] == 1


def test_missing_ptm_type_is_error():
    """A query without ptm_type is reported as an error."""
    tool = _tool("get_protein_ptm_sites")
    out = tool.run({"uniprot_accession": "O00429"})
    assert out["status"] == "error"
    assert "ptm_type" in out["error"]


def test_missing_identifier_is_error():
    """A query without any protein identifier is reported as an error."""
    tool = _tool("get_protein_ptm_sites")
    with patch(
        "tooluniverse.dbptm_tool.requests.get",
        return_value=_resp(text=_DOWNLOAD_HTML),
    ):
        out = tool.run({"ptm_type": "S-nitrosylation"})
    assert out["status"] == "error"
    assert "uniprot_accession" in out["error"]


def test_unknown_ptm_type_is_error():
    """An unrecognised ptm_type is reported as an error, not a crash."""
    tool = _tool("get_protein_ptm_sites")
    with patch(
        "tooluniverse.dbptm_tool.requests.get",
        return_value=_resp(text=_DOWNLOAD_HTML),
    ):
        out = tool.run({"ptm_type": "NotAModification", "uniprot_accession": "O00429"})
    assert out["status"] == "error"
    assert "Unknown ptm_type" in out["error"]


def test_timeout_returns_error_dict_not_raise():
    """A network timeout returns an error dict instead of propagating."""
    tool = _tool("list_ptm_types")
    with patch(
        "tooluniverse.dbptm_tool.requests.get",
        side_effect=requests.exceptions.Timeout(),
    ):
        out = tool.run({})
    assert out["status"] == "error"
    assert "timed out" in out["error"]
