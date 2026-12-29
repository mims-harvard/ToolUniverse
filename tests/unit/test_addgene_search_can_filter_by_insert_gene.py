"""Addgene_search_plasmids promised a gene search it could not run.

The tool's description said it searches "by name, gene, species, or vector
type", but the only text input was ``query``, which the wrapper sent as the
catalog's ``name`` filter -- the plasmid's own name. A caller asking for TP53
plasmids therefore got only the plasmids whose *name* contains "TP53", not the
plasmids whose insert is TP53, and nothing said so.

Addgene's own OpenAPI schema (served by the service at
https://docs.developers.addgene.org/docs/schema/, read 2026-12-29) declares both
a ``genes`` filter and a ``q`` free-text relevance search on
``GET /catalog/plasmid/``, beside the ``name``, ``species``, ``vector_types``,
``pis``, ``page`` and ``page_size`` the wrapper already used. They are now
exposed as ``gene`` and ``keyword``.

Both ``test_search_forwards_*`` fail on current origin/main: the wrapper never
reads ``gene`` or ``keyword``, so ``params`` contains neither ``genes`` nor
``q`` -- and because ``query`` was the only declared text input and was
required, a gene-only search was not expressible at all.

The live effect of the two filters was not measured: no ADDGENE_API_KEY is
available to the loader in this environment, and every route of
api.developers.addgene.org answers 401 without a token.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.addgene_tool import AddgeneTool

pytestmark = pytest.mark.unit


def _tool():
    tool = AddgeneTool(
        {
            "name": "Addgene_search_plasmids",
            "type": "AddgeneTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    tool.credential = lambda name, fallback=None: "test-token"
    return tool


def _response(payload):
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    return response


PAYLOAD = {"count": 2, "next": None, "results": [{"id": 1}, {"id": 2}]}


def test_search_forwards_the_insert_gene_as_the_genes_filter():
    with patch(
        "tooluniverse.addgene_tool.requests.get", return_value=_response(PAYLOAD)
    ) as get:
        result = _tool().run({"operation": "search_plasmids", "gene": "TP53"})

    params = get.call_args.kwargs["params"]
    assert params["genes"] == "TP53"
    # A gene search must not be turned into a plasmid-name search.
    assert "name" not in params
    assert result["metadata"]["filters_sent"] == {"genes": "TP53"}


def test_search_forwards_a_keyword_as_the_free_text_q_parameter():
    with patch(
        "tooluniverse.addgene_tool.requests.get", return_value=_response(PAYLOAD)
    ) as get:
        _tool().run({"operation": "search_plasmids", "keyword": "lentiviral GFP"})

    params = get.call_args.kwargs["params"]
    assert params["q"] == "lentiviral GFP"
    assert "name" not in params


def test_query_still_means_the_plasmid_name_filter():
    with patch(
        "tooluniverse.addgene_tool.requests.get", return_value=_response(PAYLOAD)
    ) as get:
        _tool().run({"operation": "search_plasmids", "query": "pSpCas9"})

    params = get.call_args.kwargs["params"]
    assert params["name"] == "pSpCas9"
    assert "genes" not in params and "q" not in params


def test_search_with_no_filter_at_all_is_refused_without_a_request():
    with patch("tooluniverse.addgene_tool.requests.get") as get:
        result = _tool().run({"operation": "search_plasmids"})
    assert result["status"] == "error"
    assert "gene" in result["error"]
    get.assert_not_called()
