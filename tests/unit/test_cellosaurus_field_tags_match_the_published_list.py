"""Cellosaurus refused the field tags its own documentation publishes.

Both Cellosaurus tools tell the caller to "See https://api.cellosaurus.org/
api-fields" for the ``fields`` parameter. That page's primary column is "Field
tag" and a second column holds a "Short name"; 25 of the 60 tags have both,
e.g. ``genome-ancestry``/``anc`` and ``characteristics``/``char``. The
allowlist held only the abbreviations, so an agent that used the page's primary
column was refused:

    {"accession": "CVCL_0030", "format": "txt",
     "fields": ["id", "genome-ancestry"]}
    -> {"status": "error", "error": "Invalid fields: ['genome-ancestry']"}

The service accepts all 25 long names and answers identically to the short form
(verified live 2026-12-29: ``?fields=id,genome-ancestry`` and
``?fields=id,anc`` return byte-identical txt for CVCL_0030).

The ``format`` enum had the opposite problem: ``fasta`` was declared and the
service answers 422 for it on every accession ("Input should be 'json','xml',
'txt' or 'tsv'"), while ``tsv`` -- which works and is the most compact
representation -- was declared nowhere.

On current origin/main every test below fails: the 25 long tags are missing
from ``CELLOSAURUS_FIELDS``, ``fasta`` is in both the enum and the wrapper's
``valid_formats``, and ``tsv`` is in neither.
"""

import json
from pathlib import Path

import pytest

from tooluniverse.cellosaurus_tool import (
    CELLOSAURUS_FIELDS,
    CellosaurusGetCellLineInfoTool,
)

pytestmark = pytest.mark.unit

_CONFIG = (
    Path(__file__).parent.parent.parent
    / "src"
    / "tooluniverse"
    / "data"
    / "cellosaurus_tools.json"
)

# The "Field tag" column of https://api.cellosaurus.org/api-fields for the 25
# fields that also carry a "Short name", read from the page on 2026-12-29.
_PUBLISHED_LONG_TAGS = [
    "anecdotal",
    "biotechnology",
    "cell-type",
    "characteristics",
    "derived-from-site",
    "discontinued",
    "donor-info",
    "doubling-time",
    "genome-ancestry",
    "integrated",
    "karyotype",
    "knockout",
    "mab-isotype",
    "mab-target",
    "miscellaneous",
    "misspelling",
    "part-of",
    "population",
    "problematic",
    "registration",
    "resistance",
    "senescence",
    "sequence-variation",
    "transformant",
    "virology",
]


def _tool(name):
    tools = json.loads(_CONFIG.read_text(encoding="utf-8"))
    return next(t for t in tools if t["name"] == name)


def test_every_published_field_tag_is_accepted():
    missing = [tag for tag in _PUBLISHED_LONG_TAGS if tag not in CELLOSAURUS_FIELDS]
    assert missing == []


def test_the_abbreviations_are_still_accepted():
    for short in ("anc", "char", "var", "id", "ac", "ref"):
        assert short in CELLOSAURUS_FIELDS


def test_the_declared_formats_are_the_ones_the_service_accepts():
    declared = _tool("cellosaurus_get_cell_line_info")["parameter"]["properties"][
        "format"
    ]["enum"]
    assert sorted(declared) == ["json", "tsv", "txt", "xml"]


def test_the_wrapper_refuses_fasta_and_allows_tsv_without_a_request():
    tool = CellosaurusGetCellLineInfoTool(
        {
            "name": "cellosaurus_get_cell_line_info",
            "type": "CellosaurusGetCellLineInfoTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    refused = tool.run({"accession": "CVCL_0030", "format": "fasta"})
    assert refused["status"] == "error"
    assert "fasta" not in refused["error"]
    assert "tsv" in refused["error"]


def test_an_unknown_field_error_lists_what_is_accepted():
    """The get tool's error named no accepted value, so a caller could not recover."""
    tool = CellosaurusGetCellLineInfoTool(
        {
            "name": "cellosaurus_get_cell_line_info",
            "type": "CellosaurusGetCellLineInfoTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    result = tool.run({"accession": "CVCL_0030", "fields": ["id", "not-a-field"]})
    assert result["status"] == "error"
    assert "not-a-field" in result["error"]
    assert "genome-ancestry" in result["error"]
