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


def _aggregate(total, label_bytes, dropped=0, fails_at=None):
    """Run the aggregated search over ``total`` labels. Returns (answer, pages)."""
    asked = []

    def page(self, arguments, **_):
        skip, limit = arguments["skip"], arguments["limit"]
        asked.append((skip, limit))
        if skip == fails_at:
            return {"error": {"code": "OVER_RATE_LIMIT", "message": "Slow down"}}
        rows = max(0, min(limit, total - skip))
        O._LAST_ANSWER.size = rows * label_bytes
        return {
            "meta": {"total": total},
            "results": [
                {
                    "openfda.generic_name": [f"DRUG {skip + i}"],
                    "openfda.brand_name": ["Brand"],
                }
                for i in range(max(0, rows - dropped))
            ],
        }

    tool = O.FDADrugLabelGetDrugNamesByIndicationAggregated(
        CONFIGS["FDA_get_drug_names_by_indication_aggregated"]
    )
    with patch.object(O.FDADrugLabelTool, "run", page):
        return tool.run({"indication": "migraine"}), asked


def test_aggregated_names_ask_for_fewer_labels_when_they_are_large():
    result, asked = _aggregate(700, label_bytes=160_000)
    assert result["meta"]["total_generic_names"] == 700
    assert "incomplete" not in result["meta"]
    assert asked == [(0, 100), (100, 250), (350, 250), (600, 250)]


def test_aggregated_names_ask_for_many_labels_when_they_are_small():
    result, asked = _aggregate(2272, label_bytes=10_000)
    assert result["meta"]["total_generic_names"] == 2272
    assert asked == [(0, 100), (100, 1000), (1100, 1000), (2100, 1000)]


def test_a_duplicate_dropped_from_a_page_is_not_the_end_of_the_list():
    result, asked = _aggregate(700, label_bytes=160_000, dropped=1)
    assert len(asked) == 4
    assert result["meta"]["total_records_processed"] == 696


@pytest.mark.parametrize("total,fails_at", [(700, 350), (40_000, None)])
def test_names_from_only_a_part_of_the_labels_say_so(total, fails_at):
    result, _ = _aggregate(total, label_bytes=160_000, fails_at=fails_at)
    read = result["meta"]["total_records_processed"]
    assert 0 < read < total
    assert f"first {read} of {total} matching labels" in result["meta"]["incomplete"]
