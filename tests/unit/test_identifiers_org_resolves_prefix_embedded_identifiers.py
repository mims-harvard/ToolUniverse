"""46 Identifiers.org namespaces write the prefix into the local identifier.

Measured against resolver.api.identifiers.org on 2026-12-29:

    chebi:CHEBI:15377  HTTP 400      chebi/CHEBI:15377  HTTP 200
    chebi:15377        HTTP 400      go/GO:0006915      HTTP 200
    go:0006915         HTTP 400      uniprot/P04637     HTTP 200
    go:GO:0006915      HTTP 400

``IdentifiersOrg_resolve`` built ``{namespace}:{local_id}`` and percent-encoded
the colon, so no ChEBI, GO, DOID, MGI, CL, SO or other prefix-embedding
namespace could be resolved at all -- including '0006915' for go, the example
in the tool's own parameter documentation and the registry's own sampleId.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

from tooluniverse.identifiers_org_tool import IdentifiersOrgResolveTool


_CONFIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "src/tooluniverse/data/identifiers_org_tools.json"
)


def _config():
    configs = json.loads(_CONFIG_PATH.read_text())
    return next(c for c in configs if c["name"] == "IdentifiersOrg_resolve")


def _resolved():
    response = Mock()
    response.status_code = 200
    response.headers = {"Content-Type": "application/json"}
    response.json.return_value = {
        "apiVersion": "1.0",
        "errorMessage": None,
        "payload": {
            "resolvedResources": [
                {"providerCode": "ebi", "compactIdentifierResolvedUrl": "https://x"}
            ]
        },
    }
    response.text = "{}"
    return response


def _pattern_rejection(pattern):
    response = Mock()
    response.status_code = 400
    response.headers = {"Content-Type": "application/json"}
    body = {
        "apiVersion": "1.0",
        "errorMessage": (
            "Resolution request is NOT A NAMESPACE; provided local ID DOES NOT "
            f"MATCH local IDs definition pattern '{pattern}'"
        ),
        "payload": {"resolvedResources": None},
    }
    response.json.return_value = body
    response.text = json.dumps(body)
    return response


def _urls(request):
    # request_with_retry(session, method, url, ...)
    return [call.args[2] for call in request.call_args_list]


def test_a_colon_in_the_local_id_reaches_the_resolver_unencoded():
    tool = IdentifiersOrgResolveTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_resolved()
    ) as request:
        result = tool.run({"namespace": "chebi", "local_id": "CHEBI:15377"})

    assert result["status"] == "success"
    assert _urls(request) == ["https://resolver.api.identifiers.org/chebi/CHEBI:15377"]


def test_a_plain_namespace_still_resolves():
    tool = IdentifiersOrgResolveTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_resolved()
    ) as request:
        result = tool.run({"namespace": "uniprot", "local_id": "P04637"})

    assert result["status"] == "success"
    assert _urls(request) == ["https://resolver.api.identifiers.org/uniprot/P04637"]


def test_a_bare_local_id_is_retried_with_the_embedded_prefix():
    tool = IdentifiersOrgResolveTool(_config())
    answers = [_pattern_rejection(r"^GO:\d{7}$"), _resolved()]
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", side_effect=answers
    ) as request:
        result = tool.run({"namespace": "go", "local_id": "0006915"})

    assert result["status"] == "success"
    assert result["resolved_local_id"] == "GO:0006915"
    assert _urls(request) == [
        "https://resolver.api.identifiers.org/go/0006915",
        "https://resolver.api.identifiers.org/go/GO:0006915",
    ]


def test_a_lower_case_curie_is_respelled_the_way_the_pattern_wants():
    tool = IdentifiersOrgResolveTool(_config())
    answers = [_pattern_rejection(r"^CHEBI:\d+$"), _resolved()]
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", side_effect=answers
    ) as request:
        result = tool.run({"namespace": "chebi", "local_id": "chebi:15377"})

    assert result["status"] == "success"
    assert _urls(request) == [
        "https://resolver.api.identifiers.org/chebi/chebi:15377",
        "https://resolver.api.identifiers.org/chebi/CHEBI:15377",
    ]


def test_a_namespace_repeated_in_the_local_id_is_dropped():
    tool = IdentifiersOrgResolveTool(_config())
    answers = [
        _pattern_rejection(r"^([OPQ]\d[A-Z0-9]{3}\d)$"),
        _resolved(),
    ]
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", side_effect=answers
    ) as request:
        result = tool.run({"namespace": "uniprot", "local_id": "uniprot:P04637"})

    assert result["status"] == "success"
    assert _urls(request)[-1] == ("https://resolver.api.identifiers.org/uniprot/P04637")


def test_an_identifier_from_another_namespace_is_refused_not_guessed():
    tool = IdentifiersOrgResolveTool(_config())
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry",
        return_value=_pattern_rejection(r"^CHEBI:\d+$"),
    ):
        result = tool.run({"namespace": "chebi", "local_id": "notanid"})

    assert result["status"] == "error"
    assert "CHEBI" in result["error"]
