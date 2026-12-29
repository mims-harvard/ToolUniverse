"""FDA_OrangeBook_get_approval_history: an existing application reported missing.

Drugs@FDA stores an application number only in full -- NDA020702, ANDA078394,
BLA125514. This tool sent whatever it was given, so the Orange Book's own short
form was answered with "No application found", although the sibling tools
FDA_OrangeBook_get_patent_info and _get_exclusivity document exactly that form:

    before: application_number='N020702'   -> error "No application found for N020702"
    after : application_number='N020702'   -> NDA020702, sponsor UPJOHN, 56 submissions

Measured live on 2026-12-29; 'NDA020702', '020702', 'BLA125514' and
'ANDA078394' all resolve, and a value that is no application number at all is
refused instead of being sent on to be answered with HTTP 400.
"""

import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.fda_orange_book_tool import FDAOrangeBookTool

    return FDAOrangeBookTool(
        {
            "name": "FDA_OrangeBook_get_approval_history",
            "type": "FDAOrangeBookTool",
            "parameter": {
                "type": "object",
                "properties": {"operation": {"const": "get_approval_history"}},
            },
        }
    )


_STORED = {
    "NDA020702": {
        "application_number": "NDA020702",
        "sponsor_name": "UPJOHN",
        "submissions": [
            {
                "submission_type": "ORIG",
                "submission_number": "1",
                "submission_status": "AP",
                "submission_status_date": "19961217",
            }
        ],
        "products": [{"product_number": "001", "brand_name": "LIPITOR"}],
    },
    "BLA125514": {
        "application_number": "BLA125514",
        "sponsor_name": "MERCK SHARP DOHME",
        "submissions": [],
        "products": [],
    },
}


class _Upstream:
    def __init__(self):
        self.searches = []

    def __call__(self, params):
        search = params.get("search", "")
        self.searches.append(search)
        hits = [rec for num, rec in _STORED.items() if f'"{num}"' in search]
        return {"results": hits, "meta": {"results": {"total": len(hits)}}}


class TestApplicationNumberForms(unittest.TestCase):
    def _run(self, application_number):
        upstream = _Upstream()
        with patch.object(_tool().__class__, "_openfda_get", side_effect=upstream):
            answer = _tool().run(
                {
                    "operation": "get_approval_history",
                    "application_number": application_number,
                }
            )
        return answer, upstream

    def test_the_orange_books_own_short_form_resolves(self):
        answer, upstream = self._run("N020702")
        self.assertEqual(answer["status"], "success", answer)
        payload = answer.get("data", answer)
        self.assertEqual(payload["application_number"], "NDA020702")
        self.assertEqual(payload["requested_application_number"], "N020702")
        self.assertEqual(payload["sponsor_name"], "UPJOHN")
        self.assertIn('application_number:"NDA020702"', upstream.searches[0])

    def test_a_bare_number_asks_for_every_prefix_it_can_mean(self):
        answer, upstream = self._run("020702")
        self.assertEqual(answer["status"], "success", answer)
        for form in ("NDA020702", "ANDA020702", "BLA020702"):
            self.assertIn(f'application_number:"{form}"', upstream.searches[0])
        self.assertEqual(answer.get("data", answer)["application_number"], "NDA020702")

    def test_a_full_number_is_still_sent_as_itself(self):
        answer, upstream = self._run("BLA125514")
        self.assertEqual(answer["status"], "success", answer)
        self.assertEqual(upstream.searches[0], 'application_number:"BLA125514"')
        self.assertEqual(answer.get("data", answer)["application_number"], "BLA125514")

    def test_a_value_that_is_no_application_number_is_refused_not_sent(self):
        answer, upstream = self._run("garbage!")
        self.assertEqual(answer["status"], "error", answer)
        self.assertIn("NDA021695", answer["error"])
        self.assertEqual(upstream.searches, [])

    def test_a_number_nobody_holds_is_still_an_error(self):
        answer, _ = self._run("NDA999999")
        self.assertEqual(answer["status"], "error", answer)
        self.assertIn("NDA999999", answer["error"])


if __name__ == "__main__":
    unittest.main()
