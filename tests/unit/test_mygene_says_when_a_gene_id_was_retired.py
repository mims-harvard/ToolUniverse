"""A retired Entrez gene id was answered with another gene's record, silently.

MyGene serves a retired id's replacement: live on 2026-12-29,
/gene/100507961?fields=symbol,entrezgene answers _id 100506465, entrezgene
100506465, symbol LINC01234 -- and carries `retired: 100507961` only when that
field is asked for, which the wrapper did not do. 14,623 human MyGene records
hold a retired id, so the caller was told a dead id is LINC01234's current one.

The batch endpoint behaves differently (it answers notfound for the same id), so
this is specific to the single-gene lookup.
"""

import json
from pathlib import Path
from unittest.mock import Mock, patch

from tooluniverse.mygene_tool import MyGeneTool


_CONFIG_PATH = (
    Path(__file__).resolve().parents[2] / "src/tooluniverse/data/biothings_tools.json"
)


def _config():
    configs = json.loads(_CONFIG_PATH.read_text())
    return next(c for c in configs if c["name"] == "MyGene_get_gene_annotation")


def _record(body):
    response = Mock()
    response.status_code = 200
    response.raise_for_status.return_value = None
    response.json.return_value = body
    return response


_RETIRED = {
    "_id": "100506465",
    "entrezgene": "100506465",
    "retired": 100507961,
    "symbol": "LINC01234",
    "ensembl": {"gene": "ENSG00000249550"},
}
_CURRENT = {
    "_id": "1017",
    "entrezgene": "1017",
    "symbol": "CDK2",
    "ensembl": {"gene": "ENSG00000123374"},
}


def test_a_retired_id_is_named_as_retired():
    tool = MyGeneTool(_config())
    with patch("tooluniverse.mygene_tool.requests.get", return_value=_record(_RETIRED)):
        result = tool.run({"gene_id": "100507961", "fields": "symbol"})

    metadata = result["metadata"]
    assert metadata["requested_id"] == "100507961"
    assert metadata["returned_id"] == "100506465"
    assert metadata["requested_id_is_current"] is False
    assert metadata["resolution_relation"] == "retired"
    assert "100506465" in metadata["id_resolution_note"]


def test_the_retired_field_is_always_asked_for():
    tool = MyGeneTool(_config())
    with patch(
        "tooluniverse.mygene_tool.requests.get", return_value=_record(_RETIRED)
    ) as request:
        tool.run({"gene_id": "100507961", "fields": "symbol"})

    sent = request.call_args.kwargs["params"]["fields"].split(",")
    assert "retired" in sent


def test_a_current_id_is_not_flagged():
    tool = MyGeneTool(_config())
    with patch("tooluniverse.mygene_tool.requests.get", return_value=_record(_CURRENT)):
        result = tool.run({"gene_id": "1017", "fields": "symbol"})

    assert result["metadata"]["requested_id_is_current"] is True
    assert "id_resolution_note" not in result["metadata"]


def test_an_ensembl_id_is_recognised_as_current():
    tool = MyGeneTool(_config())
    with patch("tooluniverse.mygene_tool.requests.get", return_value=_record(_CURRENT)):
        result = tool.run({"gene_id": "ENSG00000123374", "fields": "symbol"})

    assert result["metadata"]["requested_id_is_current"] is True
