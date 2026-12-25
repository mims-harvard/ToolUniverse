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

from tooluniverse import biomodels_tool, dbfetch_tool, hgnc_tool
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


def test_biomodels_describes_a_download_without_fetching_38_mb():
    tool = BioModelsRESTTool(config("biomodels_tools.json", "BioModels_download_model"))
    bodies = []

    def head(url, params=None, allow_redirects=None, timeout=None):
        assert allow_redirects is True
        return Reply(
            status=200,
            headers={
                "Content-Length": "38405007",
                "Content-Type": "application/octet-stream",
                "Content-Disposition": "attachment; filename=MODEL1707110000.3.omex",
            },
            url="https://www.biomodels.org/services/download/get-files/x.omex",
        )

    def get(*args, **kwargs):
        bodies.append(args)
        raise AssertionError("the archive must not be downloaded")

    with (
        patch.object(biomodels_tool.requests, "head", head),
        patch.object(biomodels_tool.requests, "get", get),
    ):
        out = tool.run({"model_id": "MODEL1707110000"})
    assert out["status"] == "success"
    assert out["data"]["size_bytes"] == 38405007
    assert out["data"]["download_url"].endswith(".omex")
    assert bodies == []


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
