"""The PharmVar tools send what https://www.pharmvar.org/v3/api-docs describes.

Read from that file on 2026-12-28: the key travels in the header "Api-Key",
/api-service/alleles has no gene filter, and /api-service/genes/{symbol} answers
a gene whose "alleles" are its allele definitions. No key was available, so the
answer below follows the file's Gene and Allele schemas and is not a recording.
"""

import json
from pathlib import Path

import pytest
import requests

from tooluniverse.base_rest_tool import BaseRESTTool

pytestmark = pytest.mark.unit

CONFIGS = {
    tool["name"]: tool
    for tool in json.loads(
        (
            Path(__file__).parents[2] / "src/tooluniverse/data/pharmvar_tools.json"
        ).read_text()
    )
}
GENE = {
    "geneSymbol": "CYP2D6",
    "hgncId": "2625",
    "alleles": [
        {
            "alleleName": "CYP2D6*1",
            "geneSymbol": "CYP2D6",
            "function": "normal function",
        },
        {"alleleName": "CYP2D6*4", "geneSymbol": "CYP2D6", "function": "no function"},
    ],
}


def _run(monkeypatch, name, arguments, status, body):
    monkeypatch.setenv("PHARMVAR_API_KEY", "synthetic")
    sent = []

    def request(self, method, url, **kwargs):
        sent.append((url, kwargs))
        response = requests.Response()
        response.status_code = status
        response.url = url
        response._content = json.dumps(body).encode()
        response.headers["Content-Type"] = "application/json"
        return response

    monkeypatch.setattr(requests.Session, "request", request)
    result = BaseRESTTool(CONFIGS[name]).run(arguments)
    return result, *sent[0]


def test_alleles_are_read_from_the_gene_record(monkeypatch):
    result, url, sent = _run(
        monkeypatch, "PharmVar_get_alleles", {"gene": "CYP2D6"}, 200, GENE
    )
    assert url == "https://www.pharmvar.org/api-service/genes/CYP2D6"
    assert not sent.get("params")
    assert sent["headers"]["Api-Key"] == "synthetic"
    assert result["status"] == "success"
    assert result["data"] == GENE["alleles"]


def test_gene_list_sends_the_documented_header(monkeypatch):
    result, url, sent = _run(monkeypatch, "PharmVar_list_genes", {}, 200, [GENE])
    assert url == "https://www.pharmvar.org/api-service/genes"
    assert sent["headers"]["Api-Key"] == "synthetic"
    assert result["data"] == [GENE]


def test_a_refused_key_is_an_error(monkeypatch):
    refusal = {"errorMessage": "API Key is invalid or missing.", "errorCode": 401}
    result, _, _ = _run(
        monkeypatch, "PharmVar_get_alleles", {"gene": "CYP2D6"}, 401, refusal
    )
    assert result["status"] == "error"
