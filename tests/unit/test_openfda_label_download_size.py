"""openFDA sends whole labels, so the label tools ask only for what they use."""

import json
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest

from tooluniverse import openfda_tool as O

pytestmark = pytest.mark.unit

CONFIGS = {
    tool["name"]: tool
    for tool in json.loads(
        (
            Path(__file__).resolve().parents[2]
            / "src/tooluniverse/data/fda_drug_labeling_tools.json"
        ).read_text()
    )
}


def _asked_limit(name, arguments):
    urls = []

    def get(url, timeout=None):
        urls.append(url)
        # A row, because a miss goes on to build spelling suggestions, which
        # reads a large name list.
        row = {
            "openfda": {"brand_name": ["Advil"], "generic_name": ["IBUPROFEN"]},
            "boxed_warning": ["suicidal ideation"],
            "warnings": ["Stomach bleeding warning"],
        }
        return {"meta": {"results": {"total": 1}}, "results": [row]}

    with patch.object(O, "_openfda_get", side_effect=get):
        O.FDADrugLabelTool(CONFIGS[name]).run(dict(arguments))
    return int(parse_qs(urlparse(urls[0]).query)["limit"][0])


def test_a_search_by_text_fetches_a_few_windows():
    name = "FDA_get_drug_names_by_boxed_warning"
    assert _asked_limit(name, {"warning_text": "suicidal"}) == O.TEXT_SEARCH_FETCH
    assert O.TEXT_SEARCH_FETCH > O.DEFAULT_LABEL_WINDOW


def test_a_search_by_drug_name_still_fetches_enough_to_filter():
    name = "FDA_get_warnings_by_drug_name"
    assert _asked_limit(name, {"drug_name": "ibuprofen"}) == 100


def test_the_callers_limit_is_used():
    name = "FDA_get_drug_names_by_boxed_warning"
    assert _asked_limit(name, {"warning_text": "suicidal", "limit": 60}) == 60


def test_aggregated_names_read_every_label_in_small_batches():
    asked = []

    def page(self, arguments, **_):
        asked.append((arguments["skip"], arguments["limit"]))
        rows = max(0, min(arguments["limit"], 600 - arguments["skip"]))
        return {
            "meta": {"total": 600},
            "results": [
                {
                    "openfda.generic_name": [f"DRUG {arguments['skip'] + i}"],
                    "openfda.brand_name": ["Brand"],
                }
                for i in range(rows)
            ],
        }

    tool = O.FDADrugLabelGetDrugNamesByIndicationAggregated(
        CONFIGS["FDA_get_drug_names_by_indication_aggregated"]
    )
    with patch.object(O.FDADrugLabelTool, "run", page):
        result = tool.run({"indication": "migraine"})
    assert result["meta"]["total_generic_names"] == 600
    assert asked == [(0, 250), (250, 250), (500, 250)]
