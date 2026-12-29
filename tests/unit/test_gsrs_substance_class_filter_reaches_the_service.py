"""FDAGSRS_search_substances: the substance_class filter must reach GSRS.

The wrapper narrowed a search with ``fdim=substanceClass:<class>``. GSRS has no
such dimension: the search endpoint answers HTTP 500 for it, so *every* call
that passed the declared ``substance_class`` failed, whatever the class.

    $ curl -o /dev/null -w '%{http_code}' \
        'https://gsrs.ncats.nih.gov/api/v1/substances/search?q=aspirin&top=3\
&view=full&fdim=substanceClass:chemical'
    500

GSRS narrows by facet instead, and the facet is named "Substance Class":

    facet=Substance Class/protein   -> total 82 for q=insulin
    facet=Substance Class/chemical  -> total  4 for q=insulin
    (no filter)                     -> total 106

Both measured live on 2026-12-29.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.fda_gsrs_tool import FDAGSRSTool

    return FDAGSRSTool(
        {
            "name": "FDAGSRS_search_substances",
            "type": "FDAGSRSTool",
            "fields": {"operation": "search_substances"},
        }
    )


def _resp(body):
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    r.json.return_value = body
    return r


_PAGE = {
    "total": 82,
    "content": [
        {
            "uuid": "u1",
            "approvalID": "1Y17CTI5SR",
            "_name": "INSULIN HUMAN",
            "substanceClass": "protein",
            "status": "approved",
        }
    ],
}


class TestSubstanceClassReachesGSRS(unittest.TestCase):
    def _params(self, arguments):
        with patch("tooluniverse.fda_gsrs_tool.requests.get") as get:
            get.return_value = _resp(_PAGE)
            answer = self._answer = _tool().run(arguments)
        self.assertEqual(answer["status"], "success", answer)
        return get.call_args.kwargs["params"]

    def test_class_is_sent_as_the_substance_class_facet(self):
        params = self._params(
            {"query": "insulin", "substance_class": "protein", "limit": 1}
        )
        self.assertEqual(params.get("facet"), "Substance Class/protein")

    def test_the_rejected_fdim_dimension_is_not_sent(self):
        params = self._params(
            {"query": "insulin", "substance_class": "protein", "limit": 1}
        )
        self.assertNotIn("fdim", params)

    def test_class_spelling_is_normalised_to_the_facet_value(self):
        params = self._params(
            {"query": "insulin", "substance_class": "Nucleic Acid", "limit": 1}
        )
        self.assertEqual(params.get("facet"), "Substance Class/nucleicAcid")

    def test_no_class_sends_no_facet(self):
        params = self._params({"query": "insulin", "limit": 1})
        self.assertNotIn("facet", params)

    def test_an_unknown_class_is_an_error_not_an_empty_result(self):
        with patch("tooluniverse.fda_gsrs_tool.requests.get") as get:
            get.return_value = _resp({"total": 0, "content": []})
            answer = _tool().run(
                {"query": "insulin", "substance_class": "smallMolecule", "limit": 1}
            )
        self.assertEqual(answer["status"], "error", answer)
        self.assertIn("smallMolecule", answer["error"])
        self.assertIn("nucleicAcid", answer["error"])
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
