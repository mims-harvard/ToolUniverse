"""Regression guard: PANTHER_ortholog rows carry the input id they answer for.

PANTHER's ortholog/matchortho endpoint echoes, on every row, the identifier
the caller typed as `id` ("ABCB1"). On a multi-gene query PANTHER does not
preserve input order and gives `gene` as "HUMAN|HGNC=40|UniProtKB=P08183", so
`id` is the only field that attributes a row to an input. The tool dropped it,
leaving a multi-gene caller unable to say which input a row belongs to without
decoding the pipe-delimited string -- the same attribution gap that
`_gene_info` already closes with `input_id`.

Confirmed live before the fix: gene_id "ABCB1,TP53" (human -> mouse) returned
two rows whose `id` fields were "ABCB1" and "TP53", and the tool's mapping rows
carried no input identifier at all.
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


# Trimmed from the real matchortho response for geneInputList=ABCB1,TP53.
_ABCB1 = {
    "id": "ABCB1",
    "gene": "HUMAN|HGNC=40|UniProtKB=P08183",
    "target_gene": "MOUSE|MGI=MGI=97570|UniProtKB=P21447",
    "target_gene_symbol": "Abcb1a",
    "ortholog": "LDO",
    "persistent_id": "PTN002516972",
    "target_persistent_id": "PTN000657251",
}
_TP53 = {
    "id": "TP53",
    "gene": "HUMAN|HGNC=11998|UniProtKB=P04637",
    "target_gene": "MOUSE|MGI=MGI=98834|UniProtKB=P02340",
    "target_gene_symbol": "Tp53",
    "ortholog": "LDO",
    "persistent_id": "PTN000312345",
    "target_persistent_id": "PTN000312346",
}


def _run():
    tool = PANTHERTool({"fields": {"endpoint_type": "ortholog"}})
    payload = {"search": {"mapping": {"mapped": [_ABCB1, _TP53]}}}
    with patch(
        "tooluniverse.panther_tool.requests.get", return_value=_resp(payload)
    ):
        return tool.run(
            {
                "gene_id": "ABCB1,TP53",
                "organism": 9606,
                "target_organism": 10090,
                "ortholog_type": "LDO",
            }
        )


def test_each_row_carries_its_input_id():
    rows = _run()["data"]["mappings"]
    by_target = {r["target_gene_symbol"]: r for r in rows}
    assert by_target["Abcb1a"]["input_id"] == "ABCB1"
    assert by_target["Tp53"]["input_id"] == "TP53"
