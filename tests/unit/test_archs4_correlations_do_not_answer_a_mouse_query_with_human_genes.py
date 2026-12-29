"""ARCHS4's co-expression endpoint is human-only, and said so nowhere.

ARCHS4 holds a human and a mouse matrix, and ARCHS4_get_gene_expression reads
either. The endpoint behind ARCHS4_get_gene_correlations,
``POST maayanlab.cloud/matrixapi/coltop``, reads the human matrix alone.
Measured live:

* ``{"id": "TP53", "count": 3, "species": "mouse"}`` -> the human TP53
  correlations; the service ignores ``species``.
* ``{"id": "Pax6", "count": 3}`` -> ``{"error": "Pax6 not in colids"}``.

The wrapper retried an unknown symbol in upper case, so the mouse symbol
``Pax6`` became human ``PAX6`` and its correlations came back as a success
whose metadata held ``query_gene: "PAX6"`` and no species at all. A caller
who asked about mouse Pax6 was answered about human PAX6.
"""

import json
import pathlib

import pytest

from tooluniverse.archs4_tool import ARCHS4Tool

DATA = (
    pathlib.Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "archs4_tools.json"
)

HUMAN_PAX6 = {
    "index": [0, 1, 2],
    "column": "PAX6",
    "rowids": ["PAX6", "SOX2", "NES"],
    "values": [1.0, 0.41, 0.39],
}


class _Response:
    def __init__(self, payload):
        self._payload = payload
        self.status_code = 200

    def json(self):
        return self._payload


class _Session:
    """Answers the way coltop does: unknown symbols are refused, upper-case
    human symbols are served."""

    def __init__(self):
        self.posts = []

    def post(self, url, json=None, timeout=None):
        self.posts.append(json)
        gene = (json or {}).get("id")
        if gene in ("PAX6",):
            return _Response(HUMAN_PAX6)
        return _Response({"error": f"{gene} not in colids"})


def _tool():
    for cfg in json.loads(DATA.read_text()):
        if cfg["name"] == "ARCHS4_get_gene_correlations":
            tool = ARCHS4Tool(cfg)
            tool.session = _Session()
            return tool, cfg
    raise AssertionError("ARCHS4_get_gene_correlations is not in archs4_tools.json")


@pytest.mark.parametrize("species", ["mouse", "Mus musculus", 10090])
def test_a_mouse_correlation_query_is_refused_not_answered_about_the_human_gene(
    species,
):
    tool, _ = _tool()

    result = tool.run({"gene": "Pax6", "count": 3, "species": species})

    assert result["status"] == "error"
    assert "human" in result["error"]
    assert "ARCHS4_get_gene_expression" in result["error"]
    # Nothing about the human gene may be returned under a mouse question.
    assert "data" not in result


def test_the_answer_names_the_species_and_the_symbol_archs4_was_asked_for():
    tool, _ = _tool()

    result = tool.run({"gene": "Pax6", "count": 3})

    assert result["status"] == "success"
    metadata = result["metadata"]
    # The case-folding retry asked ARCHS4 about a different string than the
    # caller gave, which is exactly how a mouse symbol becomes a human gene.
    assert metadata["requested_gene"] == "Pax6"
    assert metadata["query_gene"] == "PAX6"
    assert metadata["species"] == "human"
    assert "symbol_normalized" in metadata
    assert "human" in metadata["note"]


def test_the_species_parameter_is_declared_so_a_caller_can_see_the_limit():
    _, cfg = _tool()
    species = cfg["parameter"]["properties"]["species"]
    assert "human" in species["description"].lower()
