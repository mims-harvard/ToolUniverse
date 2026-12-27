"""Three calls that fetched far more than they returned.

Dbfetch's 16 kB metadata document (26 s on a good measure, past a 120 s read
timeout on a bad one) was fetched again for every call. BioModels' download
tool returns a URL and headers, and downloaded the 38 MB archive to produce
them. HGNC's search endpoint has no paging, so a broad query answered with
every match -- 13,735 records, 842 kB -- and all of it was returned.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest
import requests

from tooluniverse import dbfetch_tool, hgnc_tool
from tooluniverse.biomodels_tool import BioModelsRESTTool
from tooluniverse.dbfetch_tool import DbfetchRESTTool
from tooluniverse.hgnc_tool import HGNCTool

DATA = Path(__file__).parents[2] / "src/tooluniverse/data"


def config(filename, name):
    for entry in json.loads((DATA / filename).read_text()):
        if entry["name"] == name:
            return entry
    raise AssertionError(name)


DATABASES = """<?xml version="1.0" encoding="UTF-8"?>
<databaseInfoList xmlns="http://www.ebi.ac.uk/Tools/dbfetch/schema/DbfetchInformation">
 <databaseInfo>
  <name>uniprotkb</name>
  <displayName>UniProtKB</displayName>
  <description>Protein knowledgebase</description>
  <defaultFormat>default</defaultFormat>
  <formatInfoList>
   <formatInfo><name>default</name></formatInfo>
   <formatInfo><name>fasta</name></formatInfo>
  </formatInfoList>
  <aliasList><alias>uniprot</alias></aliasList>
 </databaseInfo>
</databaseInfoList>
"""


class Reply:
    def __init__(self, text="", status=200, headers=None, url=""):
        self.text, self.status_code = text, status
        self.headers = headers or {}
        self.url = url

    def raise_for_status(self):
        assert self.status_code < 400, self.status_code

    def json(self):
        return json.loads(self.text)


@pytest.fixture(autouse=True)
def _empty_dbfetch_cache():
    dbfetch_tool._database_info_cache.update({"fetched_at": 0.0, "databases": None})
    yield
    dbfetch_tool._database_info_cache.update({"fetched_at": 0.0, "databases": None})


def test_dbfetch_reads_its_metadata_document_once_for_many_calls():
    calls = []

    def get(url, timeout=None, **kwargs):
        calls.append(url)
        return Reply(DATABASES)

    listing = DbfetchRESTTool(config("dbfetch_tools.json", "dbfetch_list_databases"))
    formats = DbfetchRESTTool(config("dbfetch_tools.json", "dbfetch_list_formats"))
    with (
        patch.object(listing.session, "get", get),
        patch.object(formats.session, "get", get),
    ):
        first = listing.run({})
        second = formats.run({"db": "uniprotkb"})
        third = formats.run({"db": "uniprot"})
    assert len(calls) == 1, calls
    assert first["count"] == 1
    assert first["metadata"]["served_from_cache"] is False
    assert second["formats"] == ["default", "fasta"]
    assert second["metadata"]["served_from_cache"] is True
    assert third["db"] == "uniprotkb"


def test_a_dbfetch_timeout_says_the_answer_is_reused_once_it_arrives():
    tool = DbfetchRESTTool(config("dbfetch_tools.json", "dbfetch_list_databases"))

    def timeout(*args, **kwargs):
        raise dbfetch_tool.requests.exceptions.Timeout("read timed out")

    with patch.object(tool.session, "get", timeout):
        out = tool.run({})
    assert out["status"] == "error"
    assert "retry" in out["error"] and "hour" in out["error"]


def test_a_changed_answer_does_not_change_the_shared_dbfetch_copy():
    listing = DbfetchRESTTool(config("dbfetch_tools.json", "dbfetch_list_databases"))
    with patch.object(listing.session, "get", lambda *a, **k: Reply(DATABASES)):
        for _ in range(3):
            databases = listing.run({})["databases"]
            assert databases[0]["formats"] == ["default", "fasta"]
            databases[0]["formats"].clear()


def test_a_dbfetch_document_without_databases_is_not_kept():
    listing = DbfetchRESTTool(config("dbfetch_tools.json", "dbfetch_list_databases"))
    empty = DATABASES[: DATABASES.index(" <databaseInfo>")] + "</databaseInfoList>"
    replies = [Reply(empty), Reply(DATABASES)]
    with patch.object(listing.session, "get", lambda *a, **k: replies.pop(0)):
        assert listing.run({})["count"] == 0
        assert listing.run({})["count"] == 1


def test_an_entry_timeout_says_nothing_about_the_metadata_document():
    tool = DbfetchRESTTool(config("dbfetch_tools.json", "dbfetch_fetch_entry"))
    timeout = dbfetch_tool.requests.exceptions.Timeout("read timed out")
    with patch.object(tool.session, "get", side_effect=timeout):
        out = tool.run({"db": "uniprotkb", "id": "P04637"})
    assert out["status"] == "error"
    assert "hour" not in out["error"]


def _biomodels(answers, arguments):
    """Run the download tool; ``answers`` maps a method to its response."""
    asked = []

    def request(method, url, params=None, **_):
        asked.append((method, dict(params or {})))
        answer = answers[method]
        if isinstance(answer, Exception):
            raise answer
        return answer

    tool = BioModelsRESTTool(config("biomodels_tools.json", "BioModels_download_model"))
    with patch.object(tool.session, "request", request), patch("time.sleep"):
        return tool.run(arguments), asked


def _http(status, url, body=b"", **headers):
    response = requests.Response()
    response.status_code, response.url, response._content = status, url, body
    response.headers.update({k.replace("_", "-"): v for k, v in headers.items()})
    return response


def test_biomodels_describes_a_download_without_fetching_38_mb():
    archive = _http(
        200,
        "https://www.biomodels.org/services/download/get-files/x.omex",
        Content_Length="38405007",
        Content_Type="application/octet-stream",
        Content_Disposition="attachment; filename=MODEL1707110000.3.omex",
    )
    first = "https://www.ebi.ac.uk/biomodels/model/download/MODEL1707110000"
    archive.history = [_http(302, first)]
    out, asked = _biomodels({"HEAD": archive}, {"model_id": "MODEL1707110000"})

    assert asked == [("HEAD", {})]
    assert out["status"] == "success"
    assert out["data"] == {
        "download_url": archive.url,
        "requested_url": first,
        "filename": "attachment; filename=MODEL1707110000.3.omex",
        "content_type": "application/octet-stream",
        "size_bytes": 38405007,
    }


def test_biomodels_still_says_why_a_file_is_refused():
    """The reason is in the body, which a HEAD does not carry."""
    url = "https://www.biomodels.org/model/download/BIOMD0000000469?filename=nope.xml"
    reason = b"Cannot find file nope.xml belonging to model BIOMD0000000469"
    out, asked = _biomodels(
        {"HEAD": _http(400, url), "GET": _http(400, url, reason)},
        {"model_id": "BIOMD0000000469", "filename": "nope.xml"},
    )
    assert out["status"] == "error"
    assert "Cannot find file nope.xml" in out["error"]
    assert asked == [
        ("HEAD", {"filename": "nope.xml"}),
        ("GET", {"filename": "nope.xml"}),
    ]


@pytest.mark.parametrize(
    "head", [_http(502, "x"), requests.exceptions.ConnectionError("reset")]
)
def test_biomodels_falls_back_when_only_the_head_fails(head):
    body = _http(200, "x", b"<sbml/>", Content_Type="application/xml")
    out, asked = _biomodels({"HEAD": head, "GET": body}, {"model_id": "M1"})
    assert out["status"] == "success"
    assert out["data"]["content_type"] == "application/xml"
    assert [method for method, _ in asked] == ["HEAD", "GET"]


def test_hgnc_search_pages_a_broad_query():
    docs = [{"hgnc_id": f"HGNC:{i}", "symbol": f"GENE{i}"} for i in range(1, 251)]
    payload = json.dumps({"response": {"numFound": 250, "start": 0, "docs": docs}})
    tool = HGNCTool(config("hgnc_tools.json", "HGNC_search_genes"))

    def get(url, headers=None, timeout=None):
        return Reply(payload)

    with patch.object(hgnc_tool.requests, "get", get):
        first = tool.run({"query": "tumor protein", "search_field": "name"})
        later = tool.run(
            {
                "query": "tumor protein",
                "search_field": "name",
                "limit": 5,
                "offset": 245,
            }
        )
    assert len(first["data"]) == 100
    assert first["metadata"]["total_results"] == 250
    assert (first["metadata"]["has_more"], first["metadata"]["next_offset"]) == (
        True,
        100,
    )
    assert first["metadata"]["result_set_complete"] is False
    assert [doc["symbol"] for doc in later["data"]] == [
        f"GENE{i}" for i in range(246, 251)
    ]
    assert later["metadata"]["has_more"] is False


def test_a_band_lookup_still_returns_every_gene_by_default():
    docs = [{"hgnc_id": f"HGNC:{i}", "symbol": f"GENE{i}"} for i in range(1, 251)]
    payload = json.dumps({"response": {"numFound": 250, "start": 0, "docs": docs}})
    tool = HGNCTool(config("hgnc_tools.json", "HGNC_search_by_location"))
    with patch.object(hgnc_tool.requests, "get", lambda *a, **k: Reply(payload)):
        out = tool.run({"location": "17p13.1"})
        cut = tool.run({"location": "17p13.1", "limit": 10})
    assert len(out["data"]) == 250
    assert out["metadata"]["result_set_complete"] is True
    assert len(cut["data"]) == 10
    assert cut["metadata"]["result_set_complete"] is False


def _genes(name, count, arguments):
    docs = [{"hgnc_id": f"HGNC:{i}", "symbol": f"GENE{i}"} for i in range(count)]
    body = json.dumps({"response": {"numFound": count, "start": 0, "docs": docs}})
    tool = HGNCTool(config("hgnc_tools.json", name))
    with patch.object(hgnc_tool.requests, "get", lambda *a, **k: Reply(body)):
        return tool.run(arguments)


def test_a_location_with_more_than_5000_genes_is_returned_whole():
    """'1*' has 18,248 of them, and the description promises every gene."""
    out = _genes("HGNC_search_by_location", 6001, {"location": "1*"})
    assert len(out["data"]) == 6001
    assert out["metadata"]["result_set_complete"] is True


@pytest.mark.parametrize(
    "name, argument",
    [("HGNC_search_genes", "query"), ("HGNC_search_by_location", "location")],
)
def test_a_page_past_the_last_gene_is_not_no_match(name, argument):
    metadata = _genes(name, 5, {argument: "BRCA*", "offset": 5})["metadata"]
    assert metadata["total_results"] == 5
    assert "past the last of the 5 matching genes" in metadata["past_end_note"]
    assert "no_results_note" not in metadata

    metadata = _genes(name, 0, {argument: "BRCA*", "offset": 5})["metadata"]
    assert "no_results_note" in metadata
    assert "past_end_note" not in metadata
