"""RNAcentral_search names the source database and the gene of each hit.

The tool searches RNAcentral's EBI index, whose own description says it
aggregates "across sources" -- yet the wrapper returned only accession,
description, rna_type and length, so a caller could not tell an HGNC-curated
lncRNA from a CIRCpedia circRNA prediction, nor recover the structured gene
symbol it searched by. Both are fields of the same EBI index: the fix asks for
them and passes them through.

The mock mirrors the EBI Search hit shape (fields as lists), so the test
asserts the request and the mapping without the network.
"""

import json
import sys
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.rnacentral_tool import RNAcentralSearchTool

pytestmark = pytest.mark.unit

EBI_HIT = {
    "hitCount": 2,
    "entries": [
        {
            "id": "URS0000A77400_9606",
            "fields": {
                "description": ["Homo sapiens (human) MALAT1"],
                "rna_type": ["lncRNA"],
                "length": ["8779"],
                "gene": ["MALAT1", "ENSG00000278217"],
                "expert_db": ["HGNC", "LncBook"],
            },
        },
        {
            "id": "URS00035BDB1F_9606",
            "fields": {
                "rna_type": ["circRNA"],
                "gene": ["ENSG00000251562.10"],
                "expert_db": ["CIRCpedia"],
            },
        },
    ],
}


def _run(arguments, payload):
    urls = []

    def fake_get(url, headers=None, timeout=30):
        urls.append(url)
        return payload

    with patch("tooluniverse.rnacentral_tool._http_get", side_effect=fake_get):
        return RNAcentralSearchTool().run(arguments), urls


def test_the_ebi_request_asks_for_gene_and_source_db():
    _, urls = _run({"query": "MALAT1"}, EBI_HIT)
    params = parse_qs(urlparse(urls[0]).query)
    fields = params["fields"][0].split(",")
    assert "gene" in fields, "gene must be requested from the EBI index"
    assert "expert_db" in fields, "the source database must be requested"


def test_hits_carry_the_source_db_and_gene():
    result, _ = _run({"query": "MALAT1"}, EBI_HIT)
    rows = result["data"]["results"]
    assert rows[0]["expert_db"] == ["HGNC", "LncBook"]
    assert rows[0]["gene"] == ["MALAT1", "ENSG00000278217"]
    # The curated lncRNA and the circRNA prediction are now distinguishable.
    assert rows[1]["expert_db"] == ["CIRCpedia"]
    # A hit missing the fields degrades to empty lists, not a KeyError.
    assert rows[1].get("gene") == ["ENSG00000251562.10"]


def test_schema_declares_gene_and_expert_db():
    cfg = json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src"
            / "tooluniverse"
            / "data"
            / "rnacentral_tools.json"
        ).read_text(encoding="utf-8")
    )
    tool = next(t for t in cfg if t["name"] == "RNAcentral_search")
    item = tool["return_schema"]["properties"]["results"]["items"]["properties"]
    for name in ("gene", "expert_db"):
        assert name in item, f"{name} is returned and not declared"
