"""Offline tests for four long-tail defects: a filter narrowed past what it
promises, a page reported as the whole result set, a length filter that is a
lower bound, and a program year answered with another year's payments.

Each test asserts on the request the wrapper builds (or the answer it returns
for a request it should refuse), so no network is touched.
"""

import json
import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

from tooluniverse.cms_open_payments_tool import (  # noqa: E402
    CMSOpenPaymentsTool,
)
from tooluniverse.dbaasp_tool import DBAASPSearchPeptidesTool  # noqa: E402
from tooluniverse.drug_pricing_tool import (  # noqa: E402
    CMSDrugSpendingTool,
    MedicaidNADACTool,
)


def _json_response(payload, status=200):
    resp = MagicMock()
    resp.status_code = status
    resp.json.return_value = payload
    resp.text = json.dumps(payload)
    return resp


class NADACDrugFilterMatchesSubstringTest(unittest.TestCase):
    """'drug' is documented as a substring of the NDC description.

    NADAC spells a combination product with its first ingredient first
    ('AMOX-CLAV 200-28.5 MG/5 ML SUS'), so an anchored 'CLAV%' pattern answers
    'no NADAC rows matched' for the 5,260 rows that do match.
    """

    def test_pattern_is_wildcarded_on_both_sides(self):
        tool = MedicaidNADACTool({"name": "MedicaidNADAC_get_acquisition_cost"})
        with patch(
            "tooluniverse.drug_pricing_tool.requests.post",
            return_value=_json_response({"results": [], "count": 0}),
        ) as post:
            tool.run({"drug": "clav"})
        body = post.call_args.kwargs["json"]
        condition = [
            c for c in body["conditions"] if c["property"] == "ndc_description"
        ][0]
        self.assertEqual(condition["operator"], "like")
        self.assertEqual(condition["value"], "%CLAV%")


class NADACSaysWhenLimitCutDistinctNDCsTest(unittest.TestCase):
    """A limit that drops NDCs has to say so, not just return fewer rows."""

    def _rows(self, n):
        return [
            {
                "ndc": f"{i:011d}",
                "ndc_description": "ATORVASTATIN 10 MG TABLET",
                "nadac_per_unit": "0.02258",
                "effective_date": "2026-12-23",
            }
            for i in range(n)
        ]

    def test_truncation_is_disclosed(self):
        tool = MedicaidNADACTool({"name": "MedicaidNADAC_get_acquisition_cost"})
        with patch(
            "tooluniverse.drug_pricing_tool.requests.post",
            return_value=_json_response({"results": self._rows(40), "count": 13683}),
        ):
            out = tool.run({"drug": "atorvastatin", "limit": 5})
        meta = out["metadata"]
        self.assertEqual(len(out["data"]), 5)
        self.assertEqual(meta["distinct_ndcs_found_in_scan"], 40)
        self.assertTrue(meta["truncated_by_limit"])
        self.assertIn("40 distinct NDCs", meta["completeness_note"])


# The CMS drug-spending page-as-total guard that stood here is gone: the
# same defect was repaired in parallel by the drugs and pharmacology band
# (#1579), whose mechanism main now carries, and whose own test file
# test_cms_drug_spending_discloses_how_many_rows_matched.py guards it.
# Two guards over one behaviour, asserting two different field names, is
# how a repair gets undone by the next person who reads only one of them.


class DBAASPExactLengthIsSentAsARangeTest(unittest.TestCase):
    """DBAASP's sequenceLength.value is a lower bound, not an exact match.

    sequenceLength.value=13 answers with every peptide of 13 residues or more
    (15,686 of 25,542 records, the first a 26-mer), so a caller asking for
    13-mers is answered about a different set. '13-13' is the exact filter.
    """

    def test_bare_integer_becomes_an_exact_range(self):
        tool = DBAASPSearchPeptidesTool({"name": "DBAASP_search_peptides"})
        with patch(
            "tooluniverse.dbaasp_tool.requests.get",
            return_value=_json_response({"totalCount": 1808, "data": []}),
        ) as get:
            tool.run({"sequence_length": 13})
        self.assertEqual(
            get.call_args.kwargs["params"]["sequenceLength.value"], "13-13"
        )

    def test_a_range_string_is_passed_through(self):
        tool = DBAASPSearchPeptidesTool({"name": "DBAASP_search_peptides"})
        with patch(
            "tooluniverse.dbaasp_tool.requests.get",
            return_value=_json_response({"totalCount": 13004, "data": []}),
        ) as get:
            tool.run({"sequence_length": "10-20"})
        self.assertEqual(
            get.call_args.kwargs["params"]["sequenceLength.value"], "10-20"
        )


class DBAASPDoesNotOfferTheBrokenUniprotFilterTest(unittest.TestCase):
    """uniprot.value is accepted upstream and matches nothing, ever.

    Peptide 500 cross-references P84868, yet uniprot.value=P84868 returns
    totalCount 0 -- so offering the filter means answering 'no peptides' for
    peptides that exist.
    """

    def test_uniprot_is_not_a_declared_parameter(self):
        from importlib.resources import files

        configs = json.loads(
            (files("tooluniverse.data") / "dbaasp_tools.json").read_text(
                encoding="utf-8"
            )
        )
        search = [c for c in configs if c["name"] == "DBAASP_search_peptides"][0]
        self.assertNotIn("uniprot", search["parameter"]["properties"])

    def test_a_uniprot_argument_is_refused_with_an_alternative(self):
        tool = DBAASPSearchPeptidesTool({"name": "DBAASP_search_peptides"})
        with patch("tooluniverse.dbaasp_tool.requests.get") as get:
            out = tool.run({"uniprot": "P84868"})
        get.assert_not_called()
        self.assertEqual(out["status"], "error")
        self.assertIn("never", out["error"])
        self.assertIn("sequence", out["error"])


class OpenPaymentsRefusesAnUnservedProgramYearTest(unittest.TestCase):
    """program_year=2018 used to be answered with 2024 payments, as a success."""

    def test_out_of_range_year_is_an_error_not_another_year(self):
        tool = CMSOpenPaymentsTool({"name": "CMSOpenPayments_search_payments"})
        with patch("tooluniverse.cms_open_payments_tool.requests.get") as get:
            out = tool.run({"npi": "1528271848", "program_year": 2018})
        get.assert_not_called()
        self.assertEqual(out["status"], "error")
        self.assertIn("2019", out["error"])

    def test_a_served_year_still_works(self):
        tool = CMSOpenPaymentsTool({"name": "CMSOpenPayments_search_payments"})
        payload = {
            "results": [
                {
                    "record_id": "1",
                    "covered_recipient_npi": "1528271848",
                    "program_year": "2021",
                }
            ],
            "count": 130,
        }
        response = _json_response(payload)
        response.raise_for_status.return_value = None
        with patch(
            "tooluniverse.cms_open_payments_tool.requests.get", return_value=response
        ):
            out = tool.run({"npi": "1528271848", "program_year": 2021})
        self.assertEqual(out["status"], "success")
        self.assertEqual(out["metadata"]["program_year"], 2021)


if __name__ == "__main__":
    unittest.main()
