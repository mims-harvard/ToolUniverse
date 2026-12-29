"""DailyMed_search_spls: an 11-digit NDC returned success with no records.

DailyMed matches only the hyphenated NDC as printed on the package. The
zero-padded 11-digit form that RxNorm, openFDA and Medicaid NADAC all hand back
matches nothing, and the tool reported that as an ordinary empty result set --
indistinguishable from an NDC DailyMed does not hold. Measured live on
2026-12-29 against Lipitor's SPL a60cc18b-0631-4cf0-b021-9f52224ece65:

    ndc=58151-155-77     -> total_elements 1
    ndc=58151-155        -> total_elements 1
    ndc=58151015577      -> total_elements 0
    ndc=58151-0155-77    -> total_elements 0

The padding cannot be undone in the wrapper (00071015523 is both 0071-0155-23
and 00071-0155-23), so the empty answer carries the required form instead.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.dailymed_tool import SearchSPLTool

    return SearchSPLTool({"name": "DailyMed_search_spls", "type": "SearchSPLTool"})


def _resp(records):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {
        "data": records,
        "metadata": {
            "total_elements": len(records),
            "current_page": 1,
            "elements_per_page": 2,
            "next_page": "null",
            "next_page_url": "null",
        },
    }
    return r


class TestNDCFormatIsDisclosed(unittest.TestCase):
    def _run(self, ndc, records):
        with patch("tooluniverse.dailymed_tool.requests.get") as get:
            get.return_value = _resp(records)
            answer = _tool().run({"ndc": ndc, "limit": 2})
        self.assertEqual(answer["status"], "success", answer)
        return answer

    def test_a_digits_only_ndc_that_matches_nothing_names_the_required_form(self):
        answer = self._run("58151015577", [])
        note = answer["metadata"]["ndc_format_note"]
        self.assertIn("58151015577", note)
        self.assertIn("hyphenated", note)
        self.assertIn("RxNorm_get_ndc_properties", note)

    def test_a_zero_padded_hyphenated_ndc_is_told_about_the_padding(self):
        note = self._run("58151-0155-77", [])["metadata"]["ndc_format_note"]
        self.assertIn("zero padding", note)
        self.assertIn("58151-155-77", note)

    def test_a_matching_ndc_carries_no_note(self):
        answer = self._run("58151-155-77", [{"setid": "a60cc18b", "title": "LIPITOR"}])
        self.assertNotIn("ndc_format_note", answer["metadata"])

    def test_an_empty_drug_name_search_carries_no_ndc_note(self):
        with patch("tooluniverse.dailymed_tool.requests.get") as get:
            get.return_value = _resp([])
            answer = _tool().run({"drug_name": "zzzznotadrug", "limit": 2})
        self.assertNotIn("ndc_format_note", answer["metadata"])


if __name__ == "__main__":
    unittest.main()
