import json
from pathlib import Path
from unittest.mock import Mock

import pytest
from requests import Response

from tooluniverse.ratgtex_tool import RatGTExTool


@pytest.fixture(scope="module")
def configs():
    path = (
        Path(__file__).resolve().parents[2] / "src/tooluniverse/data/ratgtex_tools.json"
    )
    return {config["name"]: config for config in json.loads(path.read_text())}


def mock_response(monkeypatch, tool, status_code, data):
    response = Response()
    response.status_code = status_code
    response._content = json.dumps(data).encode()
    request = Mock(return_value=response)
    monkeypatch.setattr(tool.session, "request", request)
    return request


def test_expression_request_serializes_lists_and_bool(configs, monkeypatch):
    tool = RatGTExTool(configs["RatGTEx_get_gene_expression"])
    data = {"geneExpression": [], "notFound": ["MissingGene"]}
    request = mock_response(monkeypatch, tool, 200, data)

    result = tool.run(
        {
            "gene_ids": ["Eno1", "MissingGene"],
            "tissue_ids": ["Liver", "Brain"],
            "include_sample_ids": True,
        }
    )

    assert request.call_count == 1
    assert request.call_args.kwargs["params"] == {
        "geneId": "Eno1,MissingGene",
        "tissueId": "Liver,Brain",
        "expressionScale": "tpm",
        "includeSampleIds": "true",
    }
    assert result["status"] == "success"
    assert result["data"] == data


def test_independent_eqtls_preserve_pagination(configs, monkeypatch):
    tool = RatGTExTool(configs["RatGTEx_get_independent_eqtls"])
    data = {
        "eqtl": [{"geneId": "Cd300lf", "variantId": "chr10:100826333"}],
        "pagination": {"total": 13, "limit": 1, "offset": 2},
    }
    request = mock_response(monkeypatch, tool, 200, data)

    result = tool.run({"gene_id": "Cd300lf", "limit": 1, "offset": 2})

    assert request.call_args.kwargs["params"] == {
        "geneId": "Cd300lf",
        "limit": 1,
        "offset": 2,
    }
    assert result["data"] == data


def test_missing_gene_preserves_upstream_error(configs, monkeypatch):
    tool = RatGTExTool(configs["RatGTEx_get_independent_eqtls"])
    mock_response(monkeypatch, tool, 404, {"error": "Gene not found."})

    result = tool.run({"gene_id": "MissingGene"})

    assert result["status"] == "error"
    assert result["status_code"] == 404
    assert "Gene not found." in result["error"]
