"""Regression guard: OMA_get_protein surfaces the protein's description.

The OMA Browser `/protein/{id}/` record carries a human-readable `description`
-- for P04637 it is
"tumor protein p53 [Source:HGNC Symbol;Acc:HGNC:11998]; transcript_id=...".
It is the one field that says what the entry IS, and the tool, whose own
description promises "protein details", returned every surrounding id and
coordinate while dropping it. No sibling OMA tool exposes it (the other
endpoints return entry summaries from a different route that carry no
description), so the field was simply unavailable through ToolUniverse.

Measured live through the tool before the fix: OMA_get_protein("P04637")
returned 15 keys, none of them `description`.

(The record's `xref`/`domains`/`sequence` fields are deliberately NOT added:
`xref` and `domains` are URLs to their own sub-endpoints, and `sequence` is a
bulk payload -- none is record data the way `description` is.)
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.oma_tool import OMATool

pytestmark = pytest.mark.unit


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    r.json.return_value = payload
    return r


# Trimmed from the real live /protein/P04637/ response.
_P04637 = {
    "entry_nr": 24438216,
    "omaid": "HUMAN31534",
    "canonicalid": "P53_HUMAN",
    "description": (
        "tumor protein p53 [Source:HGNC Symbol;Acc:HGNC:11998]; "
        "transcript_id=ENST00000445888.6"
    ),
    "sequence_length": 393,
    "oma_group": 1458663,
    "oma_hog_id": "HOG:F0782425.2c.7a",
    "chromosome": "17",
    "is_main_isoform": True,
    "roothog_id": 782425,
    "species": {"code": "HUMAN", "species": "Homo sapiens", "taxon_id": 9606},
    "locus": {"start": 7668402, "end": 7687550, "strand": -1},
    # Fields that must stay dropped -- URLs / bulk payloads, not record data.
    "xref": "https://omabrowser.org/api/protein/24438216/xref/",
    "domains": "https://omabrowser.org/api/protein/24438216/domains/",
    "sequence": "MEEPQSDPSV" * 39,
}


def _run():
    tool = OMATool({"fields": {"endpoint": "protein"}})
    with patch("tooluniverse.oma_tool.requests.get", return_value=_resp(_P04637)):
        return tool.run({"protein_id": "P04637"})


def test_description_is_surfaced():
    data = _run()["data"]
    assert "description" in data, "the protein's description must reach the caller"
    assert data["description"].startswith("tumor protein p53")


def test_navigation_urls_and_bulk_payload_stay_out():
    # Guard the judgement: we added the record field, not the link fields.
    data = _run()["data"]
    assert "xref" not in data
    assert "domains" not in data
    assert "sequence" not in data
