"""FDA_search_drug_labels: 'indication' was dropped whenever drug_name was given.

``_search`` branched on drug_name and never looked at ``indication`` again, so
the request went out as the name query alone and the metadata named drug_name
as the only field. "lisinopril labels for hypertension" and "lisinopril labels
for glaucoma" therefore returned the same 230 labels. openFDA ANDs the two
clauses perfectly well; measured live on 2026-12-29:

    openfda.generic_name:"lisinopril"                                 -> 230
    ... AND (indications_and_usage:"hypertension")                    -> 230
    ... AND (indications_and_usage:"glaucoma")                        -> NOT_FOUND
"""

import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.fda_label_tool import FDALabelTool

    return FDALabelTool(
        {
            "name": "FDA_search_drug_labels",
            "type": "FDALabelTool",
            "fields": {"operation": "search_drug_labels"},
        }
    )


_LABEL = {
    "openfda": {
        "brand_name": ["Lisinopril"],
        "generic_name": ["LISINOPRIL"],
        "route": ["ORAL"],
    },
    "indications_and_usage": ["INDICATIONS AND USAGE Hypertension ..."],
}


class _Upstream:
    """Answers only queries that carry the indication clause, when one is asked."""

    def __init__(self, require=None):
        self.require = require
        self.queries = []

    def __call__(self, query, limit, **kwargs):
        self.queries.append(query)
        if self.require and self.require not in query:
            return {"error": {"code": "NOT_FOUND", "message": "No matches found!"}}
        return {"meta": {"results": {"total": 230}}, "results": [_LABEL]}


class TestIndicationIsSentWithTheDrugName(unittest.TestCase):
    def _run(self, arguments, upstream):
        with patch.object(_tool().__class__, "_ask", side_effect=upstream):
            return _tool().run(arguments)

    def test_the_indication_clause_reaches_openfda(self):
        upstream = _Upstream()
        answer = self._run(
            {"drug_name": "lisinopril", "indication": "hypertension", "limit": 1},
            upstream,
        )
        self.assertEqual(answer["status"], "success", answer)
        self.assertTrue(
            any('indications_and_usage:"hypertension"' in q for q in upstream.queries),
            upstream.queries,
        )

    def test_the_answer_names_both_fields_and_the_query_sent(self):
        answer = self._run(
            {"drug_name": "lisinopril", "indication": "hypertension", "limit": 1},
            _Upstream(),
        )
        meta = answer["metadata"]
        self.assertEqual(meta["query_field"], "drug_name+indication")
        self.assertEqual(meta["indication"], "hypertension")
        self.assertIn('indications_and_usage:"hypertension"', meta["matched_query"])

    def test_an_indication_the_drug_does_not_carry_returns_nothing(self):
        # Upstream answers only the hypertension clause, as openFDA does.
        upstream = _Upstream(require='indications_and_usage:"hypertension"')
        answer = self._run(
            {"drug_name": "lisinopril", "indication": "glaucoma", "limit": 1},
            upstream,
        )
        self.assertEqual(answer["status"], "success", answer)
        self.assertEqual(answer["metadata"]["total"], 0)
        self.assertEqual(answer["data"], [])
        self.assertIn("glaucoma", answer["suggestion"])

    def test_a_drug_name_alone_still_sends_only_the_name_query(self):
        upstream = _Upstream()
        answer = self._run({"drug_name": "lisinopril", "limit": 1}, upstream)
        self.assertEqual(answer["metadata"]["query_field"], "drug_name")
        self.assertNotIn("indications_and_usage", upstream.queries[0])

    def test_an_indication_alone_still_searches_the_indication_field(self):
        upstream = _Upstream()
        answer = self._run({"indication": "hypertension", "limit": 1}, upstream)
        self.assertEqual(answer["metadata"]["query_field"], "indication")
        self.assertIn('indications_and_usage:"hypertension"', upstream.queries[0])


if __name__ == "__main__":
    unittest.main()
