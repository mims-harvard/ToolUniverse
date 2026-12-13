"""Regression guard: PANTHER_enrichment discloses genes it could not map.

PANTHER's enrich/overrep endpoint silently drops any submitted gene it cannot
map and runs the overrepresentation test on the rest. The response carries
`results.input_list` with `mapped_count`, `mapped_ids`, `unmapped_count` and
`unmapped_ids`, but the tool returned only the enriched terms -- so a caller
who submitted ten genes and had three dropped got a confident result over
seven, with nothing saying three were discarded. This is the g:Profiler
`failed` pattern: the enrichment statistic is only interpretable against the
gene set it was actually computed over.

Confirmed live before the fix: gene_list "TP53,BRCA1,NOTAGENE123" returned
input_list {mapped_count: 2, unmapped_ids: "NOTAGENE123", unmapped_count: 1},
and the tool's data had no key mentioning mapped/unmapped genes.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.panther_tool import PANTHERTool

pytestmark = pytest.mark.unit


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    r.json.return_value = payload
    return r


# Trimmed from the real enrich/overrep response for
# geneInputList=TP53,BRCA1,NOTAGENE123.
_PAYLOAD = {
    "results": {
        "input_list": {
            "organism": "Homo sapiens",
            "mapped_ids": "BRCA1,TP53",
            "mapped_count": 2,
            "unmapped_ids": "NOTAGENE123",
            "unmapped_count": 1,
        },
        "result": [
            {
                "number_in_list": 2,
                "number_in_reference": 50,
                "expected": 0.1,
                "fold_enrichment": 20.0,
                "fdr": 0.001,
                "pValue": 1e-05,
                "plus_minus": "+",
                "term": {"id": "GO:0043069", "label": "negative regulation of cell death"},
            }
        ],
    }
}


def _run():
    tool = PANTHERTool({"fields": {"endpoint_type": "enrichment"}})
    with patch(
        "tooluniverse.panther_tool.requests.get", return_value=_resp(_PAYLOAD)
    ):
        return tool.run(
            {
                "gene_list": "TP53,BRCA1,NOTAGENE123",
                "organism": 9606,
                "annotation_dataset": "GO:0008150",
            }
        )


def test_unmapped_genes_are_disclosed():
    data = _run()["data"]
    assert data.get("unmapped_genes") == ["NOTAGENE123"]
    assert data.get("unmapped_count") == 1


def test_mapped_genes_are_disclosed():
    data = _run()["data"]
    assert sorted(data.get("mapped_genes", [])) == ["BRCA1", "TP53"]
    assert data.get("mapped_count") == 2
