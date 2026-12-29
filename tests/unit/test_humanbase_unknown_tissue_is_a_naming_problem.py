"""A HumanBase context it does not have was reported as a possible outage.

HumanBase answers an unrecognised context slug with HTTP 404. The tool knew it
was a 404 -- ``metadata.network_error`` said so -- and still told the caller
"The API may be temporarily unavailable or the tissue '<x>' may not be
supported", which is an outage and a misspelling in one sentence, with nothing
to try next. HumanBase publishes its vocabulary: measured live on 2026-12-29,
``/api/integrations/?giant_version=v1`` lists 625 contexts, and the asked-for
names that 404 are mostly near-misses -- 'liver tissue' for 'liver', 'mammary'
for 'mammary-gland'.

No network: the 404 and the catalogue are faked.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import response_cache
from tooluniverse.humanbase_tool import HumanBaseTool

pytestmark = pytest.mark.unit


CATALOGUE = [
    {"slug": "brain"},
    {"slug": "liver"},
    {"slug": "liver-v3"},
    {"slug": "mammary-gland"},
    {"slug": "mammary-gland-v3"},
    {"slug": "kidney-cortex"},
    {"slug": "blood"},
]


def _tool():
    return HumanBaseTool(
        {"name": "humanbase_ppi_analysis", "type": "HumanBaseTool", "parameter": {}}
    )


def _not_found():
    response = MagicMock()
    response.status_code = 404
    return response


def _catalogue():
    response = MagicMock()
    response.status_code = 200
    response.text = __import__("json").dumps(CATALOGUE)
    response.raise_for_status.return_value = None
    return response


@pytest.fixture(autouse=True)
def _no_kept_catalogue():
    response_cache.clear()
    yield
    response_cache.clear()


def _run(tissue):
    tool = _tool()
    with (
        patch.object(tool, "get_entrez_ids", return_value=["7157"]),
        patch(
            "tooluniverse.humanbase_tool.requests.get",
            side_effect=[_not_found(), _catalogue()],
        ),
    ):
        return tool.run({"gene_list": ["TP53"], "tissue": tissue, "max_node": 2})


def test_a_404_says_the_name_is_wrong_not_that_the_service_might_be_down():
    result = _run("liver tissue")

    assert result["status"] == "error"
    error = result["error"]
    # The sentence origin/main returned instead.
    assert "may be temporarily unavailable" not in error
    assert "no integrated network for 'liver-tissue'" in error
    assert "not that the service is down" in error
    # HumanBase's own vocabulary, and the name that was almost certainly meant.
    assert "7 contexts" in error
    assert "liver" in error
    assert result["metadata"]["network_status_code"] == 404
    assert "liver" in result["metadata"]["context_suggestions"]
    assert result["metadata"]["context_count"] == 7


def test_a_name_resembling_nothing_says_so_rather_than_guessing():
    result = _run("notacontext")

    assert result["status"] == "error"
    assert "None of HumanBase's 7 context names" in result["error"]
    assert "context_suggestions" not in result["metadata"]


def test_an_unreadable_catalogue_does_not_turn_the_404_into_an_outage():
    import requests

    tool = _tool()
    with (
        patch.object(tool, "get_entrez_ids", return_value=["7157"]),
        patch(
            "tooluniverse.humanbase_tool.requests.get",
            side_effect=[
                _not_found(),
                requests.exceptions.ConnectionError("no route"),
            ],
        ),
    ):
        result = tool.run({"gene_list": ["TP53"], "tissue": "nope", "max_node": 2})

    assert result["status"] == "error"
    assert "no integrated network for 'nope'" in result["error"]
    assert "could not be read" in result["error"]
    assert result["metadata"]["context_catalogue"] == "not retrieved"


def test_an_empty_answer_for_a_context_that_exists_is_not_called_unsupported():
    """HTTP 200 with no edges is a different answer from a 404."""
    tool = _tool()
    empty = MagicMock()
    empty.status_code = 200
    empty.json.return_value = {"genes": [], "edges": []}
    empty.raise_for_status.return_value = None
    processes = MagicMock()
    processes.status_code = 200
    processes.json.return_value = []
    processes.raise_for_status.return_value = None
    with (
        patch.object(tool, "get_entrez_ids", return_value=["7157"]),
        patch(
            "tooluniverse.humanbase_tool.requests.get",
            side_effect=[empty, processes],
        ),
    ):
        result = tool.run({"gene_list": ["TP53"], "tissue": "brain", "max_node": 2})

    assert result["status"] == "error"
    assert "The context exists" in result["error"]
    assert "may not be supported" not in result["error"]


def test_similar_contexts_puts_the_nearest_name_first():
    from tooluniverse.humanbase_tool import similar_contexts

    assert similar_contexts("mammary", [c["slug"] for c in CATALOGUE])[0] == (
        "mammary-gland"
    )
