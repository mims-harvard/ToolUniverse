"""GTEx V11 is served by the portal API; three analyses exist for V8 only.

Live, ERAP2: /association/fineMapping, /independentEqtl and /metasoft have 149,
54 and 1230 rows in gtex_v8 and none for any gene in gtex_v10 or gtex_v11.
"""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse import gtex_v2_tool
from tooluniverse.gtex_v2_tool import GTExV2Tool

pytestmark = pytest.mark.unit

CONFIGS = json.loads(
    (Path(gtex_v2_tool.__file__).parent / "data/gtex_v2_tools.json").read_text()
)


def _tool(name):
    return GTExV2Tool(next(c for c in CONFIGS if c["name"] == name))


class _Response:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def test_a_gene_is_resolved_against_v11s_gencode_release():
    asked = []

    def get(url, params=None, timeout=None):
        asked.append((url.rsplit("/", 1)[1], params))
        return _Response({"data": [{"gencodeId": "ENSG00000141510.19", "median": 1}]})

    with patch.object(gtex_v2_tool.requests, "get", get):
        out = _tool("GTEx_get_median_gene_expression").run(
            {
                "gencode_id": "TP53",
                "dataset_id": "gtex_v11",
                "tissue_site_detail_id": ["Liver"],
            }
        )
    assert out["status"] == "success"
    assert asked[0][1]["gencodeVersion"] == "v47"
    assert asked[1][1]["gencodeId"] == ["ENSG00000141510.19"]


def test_every_tool_with_a_dataset_offers_v11():
    for config in CONFIGS:
        dataset = config["parameter"]["properties"].get("dataset_id", {})
        if "enum" in dataset:
            assert "gtex_v11" in dataset["enum"], config["name"]


@pytest.mark.parametrize("dataset", ["gtex_v10", "gtex_v11"])
@pytest.mark.parametrize(
    "name,only",
    [
        ("GTEx_get_multi_tissue_eqtls", "gtex_v8"),
        ("GTEx_get_finemapping_and_independent_eqtl", "gtex_v8"),
        ("GTEx_get_single_nucleus_expression", "gtex_snrnaseq_pilot"),
    ],
)
def test_results_the_release_lacks_are_not_an_empty_success(name, only, dataset):
    with patch.object(gtex_v2_tool.requests, "get", side_effect=AssertionError):
        out = _tool(name).run({"gencode_id": "ERAP2", "dataset_id": dataset})
    assert out["status"] == "error"
    assert f"dataset_id='{only}'" in out["error"]
