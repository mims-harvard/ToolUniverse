"""EVA variant queries must not download every study's genotypes by default.

`EVA_get_variants_by_gene` with `limit: 5` answered 544 KB in 150-395 s
(measured live on 2026-12-24, and 395 s / 605 KB in the shipped-example sweep).
97% of that is EVA's `sourceEntries`: one block per study that reported the
variant - 32 of them on BRCA2's first variant - each carrying that study's
per-sample genotypes. Asking EVA to leave the block out returns the same five
variants in 9.6 KB and about 6 s, so it is now requested only on demand, and
the reply says it was left out.
"""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.eva_tool import EVAVariantsTool

pytestmark = pytest.mark.unit

CONFIG = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "eva_tools.json"
)


def _config(name):
    for cfg in json.load(open(CONFIG)):
        if cfg["name"] == name:
            return cfg
    raise AssertionError(f"{name} not in eva_tools.json")


@pytest.mark.parametrize(
    "name", ["EVA_get_variants_by_gene", "EVA_get_variants_by_region"]
)
def test_both_variant_tools_exclude_the_genotype_block_by_default(name):
    tool = EVAVariantsTool(_config(name))
    params = tool._build_params({"gene": "BRCA2", "region": "17:1-2", "limit": 5})
    assert params["exclude"] == "sourceEntries"
    # The flag itself is client-side: EVA answers 400 for a parameter it does
    # not know, so it must never be forwarded.
    assert "include_sample_data" not in params


def test_asking_for_sample_data_sends_no_exclude():
    tool = EVAVariantsTool(_config("EVA_get_variants_by_gene"))
    params = tool._build_params(
        {"gene": "BRCA2", "limit": 5, "include_sample_data": True}
    )
    assert "exclude" not in params
    assert "include_sample_data" not in params


def _fake_response():
    response = MagicMock()
    response.status_code = 200
    response.url = "https://www.ebi.ac.uk/eva/webservices/rest/v1/genes/BRCA2/variants"
    response.headers = {"Content-Type": "application/json"}
    response.text = "{}"
    response.raise_for_status.return_value = None
    response.json.return_value = {
        "response": [{"numResults": 1, "numTotalResults": 10454, "result": [{"id": 1}]}]
    }
    return response


def test_the_answer_says_the_block_was_left_out_and_how_to_get_it():
    tool = EVAVariantsTool(_config("EVA_get_variants_by_gene"))
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_fake_response()
    ):
        result = tool.run({"gene": "BRCA2", "species": "hsapiens_grch38", "limit": 5})
    assert result["status"] != "error", result
    note = result["omitted_fields_note"]
    assert "sourceEntries" in note
    assert "include_sample_data=true" in note


def test_no_such_note_when_the_caller_asked_for_the_block():
    tool = EVAVariantsTool(_config("EVA_get_variants_by_gene"))
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_fake_response()
    ):
        result = tool.run({"gene": "BRCA2", "limit": 1, "include_sample_data": True})
    assert "omitted_fields_note" not in result


def test_the_slow_block_gets_the_time_eva_needs():
    """EVA took up to 92 s with the block; other calls keep the usual limit."""
    tool = EVAVariantsTool(_config("EVA_get_variants_by_gene"))
    with patch(
        "tooluniverse.base_rest_tool.request_with_retry", return_value=_fake_response()
    ) as request:
        tool.run({"gene": "BRCA2", "limit": 1, "include_sample_data": True})
        assert request.call_args.kwargs["timeout"] == 120
        tool.run({"gene": "BRCA2", "limit": 1})
        assert request.call_args.kwargs["timeout"] == 30
