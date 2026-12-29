"""Bioregistry names the reason it refused a reference; the tool dropped it.

Live on 2026-12-29, /api/reference/chebi:CHEBI:15377 answers 404 with
{"detail": "invalid prefix: chebi:CHEBI"} and /api/reference/chebi:notanid with
{"detail": "invalid identifier: chebi:notanid for pattern ^\\d+$"}. Those are
two different repairs -- the identifier already carried its prefix, versus the
identifier belongs to another namespace -- and both arrived as the same bare
"HTTP 404: Could not resolve ...".

ChEBI, GO, DOID and the other prefixes that write themselves into the
identifier also need the repeated prefix dropped: chebi:15377 resolves and
chebi:CHEBI:15377 does not, so a caller holding the standard CURIE
'CHEBI:15377' could not resolve it at all.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

from tooluniverse.bioregistry_tool import BioregistryTool


_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/bioregistry_tools.json"
)


def _config(name):
    configs = json.loads(_CONFIG_PATH.read_text())
    return next(config for config in configs if config["name"] == name)


def _refusal(detail):
    response = Mock()
    response.status_code = 404
    response.json.return_value = {"detail": detail}
    return response


def _resolved():
    response = Mock()
    response.status_code = 200
    response.json.return_value = {
        "query": {"prefix": "chebi", "identifier": "15377"},
        "providers": {"default": "http://purl.obolibrary.org/obo/CHEBI_15377"},
    }
    return response


def test_the_refusal_reason_reaches_the_caller():
    tool = BioregistryTool(_config("Bioregistry_resolve_reference"))
    with patch(
        "tooluniverse.bioregistry_tool.requests.get",
        return_value=_refusal("invalid identifier: chebi:notanid for pattern ^\\d+$"),
    ):
        result = tool.run({"prefix": "chebi", "identifier": "notanid"})

    assert result["status"] == "error"
    assert result["detail"] == "invalid identifier: chebi:notanid for pattern ^\\d+$"
    assert "pattern" in result["error"]


def test_a_curie_whose_prefix_repeats_the_namespace_still_resolves():
    tool = BioregistryTool(_config("Bioregistry_resolve_reference"))
    with patch(
        "tooluniverse.bioregistry_tool.requests.get", return_value=_resolved()
    ) as request:
        result = tool.run({"prefix": "chebi", "identifier": "CHEBI:15377"})

    assert request.call_args.args[0] == (
        "https://bioregistry.io/api/reference/chebi:15377"
    )
    assert result["status"] == "success"
    assert result["data"]["provider_count"] == 1
