"""DailyMed media/history: 'no next page' arrived as the string "null".

DailyMed serializes an absent pagination link as the JSON string "null", not as
a real null, so ``if metadata["next_page_url"]:`` reads a single-page answer as
having more pages. DailyMed_search_spls normalized this (Fix-R6A-2); the media
and history sub-resources returned the upstream metadata block untouched:

    $ curl '.../spls/a60cc18b-0631-4cf0-b021-9f52224ece65/history.json'
    {"metadata":{..."next_page_url":"null","previous_page":"null",
     "total_elements":7,"next_page":"null"}, ...}

Measured live on 2026-12-29. The same call through the tool reported
next_page_url == "null" and said nothing about whether the 7 entries were all
of them.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool(resource):
    from tooluniverse.dailymed_tool import GetSPLBySetIDTool

    return GetSPLBySetIDTool(
        {
            "name": f"DailyMed_get_spl_{resource}",
            "type": "GetSPLBySetIDTool",
            "fields": {"resource": resource},
        }
    )


def _resp(body):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = body
    return r


_SETID = "a60cc18b-0631-4cf0-b021-9f52224ece65"

_HISTORY = {
    "data": {
        "spl": {"setid": _SETID, "title": "LIPITOR"},
        "history": [{"spl_version": 8, "published_date": "Jul 15, 2026"}],
    },
    "metadata": {
        "elements_per_page": 100,
        "next_page_url": "null",
        "previous_page": "null",
        "previous_page_url": "null",
        "next_page": "null",
        "total_elements": 1,
        "total_pages": 1,
        "current_page": 1,
    },
}

_MEDIA = {
    "data": {
        "setid": _SETID,
        "title": "LIPITOR",
        "spl_version": 8,
        "published_date": "Jul 15, 2026",
        "media": [{"name": "image-01.jpg", "mime_type": "image/jpeg", "url": "u"}],
    },
    "metadata": dict(_HISTORY["metadata"]),
}


class TestAbsentPagesAreRealNulls(unittest.TestCase):
    def _meta(self, resource, body):
        with patch("tooluniverse.dailymed_tool.requests.get") as get:
            get.return_value = _resp(body)
            answer = _tool(resource).run({"setid": _SETID})
        self.assertEqual(answer["status"], "success", answer)
        return answer["metadata"]

    def test_history_absent_links_are_none(self):
        meta = self._meta("history", _HISTORY)
        self.assertIsNone(meta["next_page_url"])
        self.assertIsNone(meta["previous_page"])
        self.assertIsNone(meta["previous_page_url"])
        self.assertIsNone(meta["next_page"])

    def test_media_absent_links_are_none(self):
        meta = self._meta("media", _MEDIA)
        self.assertIsNone(meta["next_page_url"])
        self.assertIsNone(meta["next_page"])

    def test_history_says_whether_the_list_is_whole(self):
        meta = self._meta("history", _HISTORY)
        self.assertEqual(meta["returned"], 1)
        self.assertEqual(meta["total_results"], 1)
        self.assertIs(meta["has_more"], False)
        self.assertIs(meta["result_set_complete"], True)

    def test_a_further_page_is_reported_as_a_page_number(self):
        body = {
            "data": _HISTORY["data"],
            "metadata": dict(
                _HISTORY["metadata"],
                next_page=2,
                next_page_url="https://dailymed.example/history.json?page=2",
                total_elements=150,
                total_pages=2,
            ),
        }
        meta = self._meta("history", body)
        self.assertEqual(meta["next_page"], 2)
        self.assertIs(meta["has_more"], True)
        self.assertIs(meta["result_set_complete"], False)
        self.assertEqual(meta["total_results"], 150)


if __name__ == "__main__":
    unittest.main()
