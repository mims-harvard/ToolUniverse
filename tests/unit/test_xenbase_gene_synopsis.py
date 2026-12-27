"""Xenbase_get_gene advertised a synopsis it always returned null.

The tool read ``geneSynopsis`` and ``automatedGeneSynopsis`` off the Alliance
gene record, but the current record carries neither key; the functional
description sits in ``relatedNotes[].freeText`` keyed by
``noteType.name == "automated_gene_description"`` -- the same text the search
endpoint returns as ``automatedGeneDescription``. So ``automated_gene_synopsis``
came back null for every gene while the description was in the payload the tool
had already fetched. The record below is trimmed from the live response for
pax6 (XB-GENE-484088).
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.xenbase_tool import XenbaseTool

pytestmark = pytest.mark.unit

SYNOPSIS = (
    "Predicted to enable DNA-binding transcription factor activity. "
    "Is expressed in nervous system and visual system. Orthologous to "
    "human PAX6 (paired box 6)."
)

PAYLOAD = {
    "gene": {
        "primaryExternalId": "Xenbase:XB-GENE-484088",
        "geneSymbol": {"displayText": "pax6"},
        "geneFullName": {"displayText": "paired box 6"},
        "geneType": {"name": "gene"},
        "taxon": {"curie": "NCBITaxon:8364", "name": "Xenopus tropicalis"},
        "relatedNotes": [
            {
                "freeText": SYNOPSIS,
                "noteType": {"name": "automated_gene_description"},
            }
        ],
    }
}


def _get_gene():
    response = MagicMock(status_code=200)
    response.json.return_value = PAYLOAD
    tool = XenbaseTool(
        {"name": "Xenbase_get_gene", "fields": {"endpoint_type": "get_gene"}}
    )
    with patch("tooluniverse.xenbase_tool.requests.get", return_value=response):
        return tool.run({"gene_id": "XB-GENE-484088"})["data"]


def test_automated_synopsis_is_read_from_related_notes():
    data = _get_gene()
    assert data["automated_gene_synopsis"] == SYNOPSIS


def test_curated_synopsis_key_still_wins_when_present():
    payload = {
        "gene": {
            **PAYLOAD["gene"],
            "geneSynopsis": "A curated description.",
            "relatedNotes": [
                {
                    "freeText": "Curated synopsis text.",
                    "noteType": {"name": "gene_description"},
                },
                {
                    "freeText": SYNOPSIS,
                    "noteType": {"name": "automated_gene_description"},
                },
            ],
        }
    }
    response = MagicMock(status_code=200)
    response.json.return_value = payload
    tool = XenbaseTool(
        {"name": "Xenbase_get_gene", "fields": {"endpoint_type": "get_gene"}}
    )
    with patch("tooluniverse.xenbase_tool.requests.get", return_value=response):
        data = tool.run({"gene_id": "XB-GENE-484088"})["data"]
    assert data["gene_synopsis"] == "A curated description."
    assert data["automated_gene_synopsis"] == SYNOPSIS
