"""Rfam: large families page, JSON regions parse, gzip and xml really work.

rfam.org was rewritten in 2026: it ignores the Accept header, answers 413 for the
regions of a large family, and has a paginated /sequences endpoint.
"""

import gzip
import json
from unittest.mock import patch

import pytest

from tooluniverse.rfam_tool import RfamTool

pytestmark = pytest.mark.unit

REGIONS = (
    "# Rfam regions for family x (RF00360)\n"
    "HG417167.1\t138.2\t29571481\t29571365\tOryza rufipogon chr03\tOryza rufipogon\t4529\n"
)
ROW = {
    "rfamseq_acc": "AAAA02036851.1",
    "bit_score": "106.7",
    "seq_start": "1",
    "seq_end": "118",
    "species": "Oryza sativa Indica Group",
    "ncbi_id": "",
}


class _Response:
    def __init__(self, body, status=200):
        self.status_code = status
        self.content = body if isinstance(body, bytes) else body.encode()
        self.text = self.content.decode("utf-8", errors="replace")

    def json(self):
        return json.loads(self.text)


def _server(url, headers=None, params=None, timeout=None):
    """rfam.org as measured on 2026-12-24."""
    params = params or {}
    xml = params.get("content-type") == "text/xml"
    if url.endswith("/sequences"):
        size = min(params["page_size"], 200)
        body = {"sequences": [ROW] * size, "total": 594866, "page": params["page"]}
        return _Response(json.dumps(body))
    if url.endswith("/RF00001/regions"):
        return _Response("too many to return in a single response", 413)
    if url.endswith("/regions"):
        return _Response("<regions/>" if xml else REGIONS)
    if "gzip=1" in url:
        return _Response(gzip.compress(b"# STOCKHOLM 1.0\n"))
    if url.endswith("/structures"):
        if not params:
            return _Response("<html>Server Error</html>", 500)
        row = {"pdb_id": "4v5z", "chain": "B1", "resolution": None}
        return _Response("<x/>" if xml else json.dumps({"mapping": [row]}))
    return _Response("<rfam/>" if xml else '{"rfam": {"acc": "RF00360"}}')


def _run(operation, **arguments):
    tool = RfamTool({"name": "r", "parameter": {}, "fields": {}})
    with patch("tooluniverse.rfam_tool.requests.get", _server):
        return tool.run({"operation": operation, **arguments})


def test_a_large_family_is_returned_in_pages():
    """RF00001 has 594,866 regions; asking for them was only an error."""
    data = _run("get_sequence_regions", family_id="RF00001")["data"]
    assert len(data["regions"]) == 100
    assert data["total_regions"] == 594866
    assert data["next_page"] == 2
    assert data["regions"][0]["start"] == 1
    assert data["regions"][0]["ncbi_taxid"] is None


def test_page_arguments_page_any_family():
    """page/page_size are honoured and capped at what the server gives."""
    data = _run("get_sequence_regions", family_id="RF00360", page=3, page_size=500)
    assert (data["data"]["page"], len(data["data"]["regions"])) == (3, 200)


def test_json_regions_are_records():
    """The server has no JSON form, so this failed with a parse error."""
    result = _run("get_sequence_regions", family_id="RF00360", format="json")
    assert result["status"] == "success"
    (row,) = result["data"]["regions"]
    assert (row["bit_score"], row["start"], row["end"]) == (138.2, 29571481, 29571365)
    assert row["ncbi_taxid"] == "4529"


def test_text_regions_are_unchanged():
    """The default answer keeps its form."""
    data = _run("get_sequence_regions", family_id="RF00360")["data"]
    assert data["regions"] == REGIONS


def test_xml_is_xml():
    """The Accept header alone returned JSON or text, labelled xml."""
    family = _run("get_family", family_id="RF00360", format="xml")
    assert family["data"] == "<rfam/>"
    regions = _run("get_sequence_regions", family_id="RF00360", format="xml")
    assert regions["data"]["regions"] == "<regions/>"


def test_a_compressed_alignment_is_readable():
    """gzip=true returned compressed bytes decoded as text."""
    data = _run("get_alignment", family_id="RF00360", gzip=True)["data"]
    assert data["alignment"] == "# STOCKHOLM 1.0\n"


def test_structures_as_text():
    """format=text was sent without the parameter the address needs: HTTP 500."""
    result = _run("get_structure_mapping", family_id="RF00002", format="text")
    assert result["structures"] == "pdb_id\tchain\tresolution\n4v5z\tB1\t"


def test_a_gateway_timeout_is_repeated_once_and_then_said_plainly():
    """Pages of tRNA take 30 s and sometimes answer 504 with an HTML page."""
    calls = []

    def slow(failures):
        def get(url, headers=None, params=None, timeout=None):
            calls.append(url)
            if url.endswith("/sequences") and calls.count(url) <= failures:
                return _Response("<html>504 Gateway Time-out</html>", 504)
            return _server(url, headers, params, timeout)

        return get

    tool = RfamTool({"name": "r", "parameter": {}, "fields": {}})
    arguments = {"operation": "get_sequence_regions", "family_id": "RF00001"}
    with patch("tooluniverse.rfam_tool.requests.get", slow(1)):
        assert tool.run(arguments)["status"] == "success"
    calls.clear()
    with patch("tooluniverse.rfam_tool.requests.get", slow(9)):
        answer = tool.run(arguments)
    assert sum(url.endswith("/sequences") for url in calls) == 2
    assert answer["status"] == "error" and answer["retryable"] is True
    assert "504" in answer["error"] and "Rfam.full_region.gz" in answer["error"]
    assert "<html" not in json.dumps(answer)


@pytest.mark.parametrize(
    "operation",
    [
        "get_family_accession",
        "get_family_id",
        "get_covariance_model",
        "get_alignment",
        "get_tree_data",
        "get_sequence_regions",
    ],
)
def test_a_web_page_is_not_returned_as_data(operation):
    page = _Response("<!DOCTYPE html><html>Down</html>")
    tool = RfamTool({"name": "r", "parameter": {}, "fields": {}})
    with patch("tooluniverse.rfam_tool.requests.get", return_value=page):
        answer = tool.run({"operation": operation, "family_id": "RF00360"})
    assert answer["status"] == "error"


def test_the_paged_total_says_that_it_includes_seed_rows():
    data = _run("get_sequence_regions", family_id="RF00001")["data"]
    assert "seed" in data["note"]
