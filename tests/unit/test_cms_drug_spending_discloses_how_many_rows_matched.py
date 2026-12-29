"""CMS drug spending: a page of rows was served as if it were the whole answer.

``Medicare_get_partd_drug_spending`` and its two siblings cap a page at 100 rows
(default 20) and used to return only ``rows_returned``: no total, no has_more,
no next_offset. 'metformin' matches 128 Part D rows, so the default call handed
back 20 of 128 and said nothing about the other 108.

    $ curl 'https://data.cms.gov/data-api/v1/dataset/\
7e0b4365-fd63-4a29-8f5e-e0ac9f66a81b/data/stats?keyword=metformin'
    {"found_rows":128,"total_rows":14536}

Measured live on 2026-12-29; the same stats endpoint answers for Part B
(found_rows 0 for metformin) and Medicaid (124).
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool(program="part_d"):
    from tooluniverse.drug_pricing_tool import CMSDrugSpendingTool

    return CMSDrugSpendingTool(
        {
            "name": "Medicare_get_partd_drug_spending",
            "type": "CMSDrugSpendingTool",
            "program": program,
        }
    )


def _resp(body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = body
    return r


def _transport(found_rows, rows):
    """Answer the data endpoint with ``rows`` and the stats endpoint with a count."""

    def get(url, **kwargs):
        if url.endswith("/data/stats"):
            return _resp({"found_rows": found_rows, "total_rows": 14536})
        return _resp(rows)

    return get


_ROW = {"Brnd_Name": "Glucophage", "Gnrc_Name": "Metformin HCl"}


class TestSpendingPageIsDisclosed(unittest.TestCase):
    def test_the_matching_row_total_is_reported(self):
        with patch("tooluniverse.drug_pricing_tool.requests.get") as get:
            get.side_effect = _transport(128, [_ROW] * 20)
            answer = _tool().run({"drug": "metformin", "limit": 20})
        meta = answer["metadata"]
        self.assertEqual(answer["status"], "success", answer)
        self.assertEqual(meta["total_matching_rows"], 128)
        self.assertTrue(meta["total_matching_rows_is_exact"])

    def test_a_cut_result_set_says_so_and_names_the_next_offset(self):
        with patch("tooluniverse.drug_pricing_tool.requests.get") as get:
            get.side_effect = _transport(128, [_ROW] * 20)
            answer = _tool().run({"drug": "metformin", "limit": 20})
        meta = answer["metadata"]
        self.assertIs(meta["has_more"], True)
        self.assertEqual(meta["next_offset"], 20)
        self.assertIs(meta["truncated"], True)
        self.assertIs(meta["result_set_complete"], False)

    def test_a_complete_result_set_says_so(self):
        with patch("tooluniverse.drug_pricing_tool.requests.get") as get:
            get.side_effect = _transport(2, [_ROW] * 2)
            answer = _tool().run({"drug": "metformin", "limit": 20})
        meta = answer["metadata"]
        self.assertIs(meta["has_more"], False)
        self.assertIsNone(meta["next_offset"])
        self.assertIs(meta["result_set_complete"], True)

    def test_an_offset_past_the_last_row_is_distinguished_from_no_match(self):
        with patch("tooluniverse.drug_pricing_tool.requests.get") as get:
            get.side_effect = _transport(128, [])
            answer = _tool().run({"drug": "metformin", "limit": 20, "offset": 500})
        meta = answer["metadata"]
        self.assertEqual(answer["status"], "success", answer)
        self.assertEqual(meta["total_matching_rows"], 128)
        self.assertIn("past the last", meta["note"])

    def test_an_unanswered_count_is_reported_as_unknown_not_guessed(self):
        def get(url, **kwargs):
            if url.endswith("/data/stats"):
                r = MagicMock()
                r.status_code = 503
                return r
            return _resp([_ROW] * 20)

        with patch("tooluniverse.drug_pricing_tool.requests.get") as patched:
            patched.side_effect = get
            answer = _tool().run({"drug": "metformin", "limit": 20})
        meta = answer["metadata"]
        self.assertEqual(answer["status"], "success", answer)
        self.assertIsNone(meta["total_matching_rows"])
        self.assertIs(meta["total_matching_rows_is_exact"], False)
        self.assertIn("unknown", meta["note_on_total"])


if __name__ == "__main__":
    unittest.main()
