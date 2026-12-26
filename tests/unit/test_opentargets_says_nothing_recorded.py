"""Open Targets answers name the fields that have nothing on record.

Empty fields are taken out of the answer, so the safety profile of PCSK9 was
its id and symbol: no safety field, and no word that none is recorded.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.graphql_tool import OpentargetTool

pytestmark = pytest.mark.unit


def _tool(query, parameter):
    return OpentargetTool(
        {
            "name": "OpenTargets_test",
            "query_schema": query,
            "parameter": {"properties": {parameter: {"type": "string"}}},
        }
    )


def _reply(data):
    reply = MagicMock(ok=True)
    reply.json.return_value = {"data": data}
    return reply


def test_an_empty_field_is_named():
    tool = _tool("query ($ensemblId: String!) {target}", "ensemblId")
    target = {"id": "ENSG00000169174", "safetyLiabilities": []}
    with patch("tooluniverse.graphql_tool.requests.post") as post:
        post.return_value = _reply({"target": target})
        result = tool.run({"ensemblId": "ENSG00000169174"})
    assert result["metadata"]["fields_without_data"] == ["target.safetyLiabilities"]


def test_an_answer_with_every_field_says_nothing_extra():
    tool = _tool("query ($ensemblId: String!) {target}", "ensemblId")
    with patch("tooluniverse.graphql_tool.requests.post") as post:
        post.return_value = _reply({"target": {"id": "ENSG00000169174"}})
        result = tool.run({"ensemblId": "ENSG00000169174"})
    assert "metadata" not in result


def test_a_drug_name_in_the_id_parameter_is_looked_up():
    tool = _tool("query ($chemblId: String!) {drug}", "chemblId")
    imatinib = {
        "id": "CHEMBL941",
        "name": "IMATINIB",
        "object": {"tradeNames": [{"label": "Gleevec"}]},
    }
    with patch("tooluniverse.graphql_tool.requests.post") as post:
        post.side_effect = [
            _reply({"search": {"hits": [imatinib]}}),
            _reply({"drug": {"id": "CHEMBL941"}}),
        ]
        result = tool.run({"chemblId": "gleevec"})
    assert post.call_args.kwargs["json"]["variables"]["chemblId"] == "CHEMBL941"
    assert "CHEMBL941 (IMATINIB)" in result["metadata"]["name_lookup_note"]


def test_a_search_hit_that_only_mentions_the_text_is_not_used():
    """TP53's Entrez id 7157 finds MIR7157: another gene, not an answer."""
    tool = _tool("query ($ensemblId: String!) {target}", "ensemblId")
    mir = {
        "id": "ENSG00000283506",
        "name": "MIR7157",
        "object": {"synonyms": [{"label": "hsa-mir-7157"}]},
    }
    with patch("tooluniverse.graphql_tool.requests.post") as post:
        post.side_effect = [
            _reply({"search": {"hits": [mir]}}),
            _reply({"target": None}),
        ]
        result = tool.run({"ensemblId": "7157"})
    assert result["status"] == "error"
    assert post.call_args.kwargs["json"]["variables"]["ensemblId"] == "7157"


def test_an_unknown_drug_is_not_explained_as_a_disease_id():
    tool = _tool("query ($chemblId: String!) {drug}", "chemblId")
    with patch("tooluniverse.graphql_tool.requests.post") as post:
        post.return_value = _reply({"drug": None})
        result = tool.run({"chemblId": "CHEMBL999999999"})
    assert "ChEMBL ID" in result["error"]
    assert "MONDO" not in result["error"]
