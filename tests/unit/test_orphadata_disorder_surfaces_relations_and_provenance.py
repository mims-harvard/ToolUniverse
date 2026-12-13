"""Regression tests for Orphadata_get_disorder / get_phenotypes coverage.

``Orphadata_get_disorder`` is the cross-referencing detail tool, yet it dropped
three things the Orphanet record carries:

* ``DisorderDisorderAssociation`` -- the whole disorder-to-disorder relationship
  block, including "Moved to" / "Referred to", which is the only signal that a
  requested ORPHAcode has been deprecated or redirected (e.g. "Marfan syndrome
  type 1" is moved to "MASS syndrome", ORPHAcode 99715). The caller got a record
  with no sign of the move.
* ``DisorderMappingValidationStatus`` on each external reference -- the mapping's
  provenance ("Validated" vs "Not yet validated"), which the sibling
  Orphanet_get_icd_mapping tool does surface.
* ``DisorderMappingICDRefUrl`` -- the direct WHO ICD-11 browse link.

``Orphadata_get_phenotypes`` cut its list to a caller-supplied ``limit`` and
reported ``returned`` equal to the cap with no count of how many annotations
existed.

These tests mock the Orphadata HTTP layer and assert the widened output, so they
fail on origin/main and pass after the fix.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit

_DISORDER = {
    "ORPHAcode": 284963,
    "Preferred term": "Marfan syndrome type 1",
    "Synonym": [],
    "DisorderGroup": "Subtype of disorder",
    "Typology": "Clinical subtype",
    "SummaryInformation": [{"Definition": "A subtype."}],
    "OrphanetURL": "http://www.orpha.net/x",
    "Date": "2026-06-23 07:53:50",
    "ExternalReference": [
        {
            "Source": "ICD-11",
            "Reference": "LD28.01",
            "DisorderMappingRelation": "E (Exact mapping)",
            "DisorderMappingICDRelation": "Index term",
            "DisorderMappingValidationStatus": "Validated",
            "DisorderMappingICDRefUrl": "https://icd.who.int/browse/latest-release/mms/en#236564145",
        }
    ],
    "DisorderDisorderAssociation": [
        {
            "DisorderDisorderAssociationType": "Moved to",
            "RootDisorder": {"ORPHAcode": 99715, "Preferred term": "MASS syndrome"},
            "TargetDisorder": None,
        }
    ],
}

_PHENOTYPES = {
    "Disorder": [
        {
            "Preferred term": "Marfan syndrome",
            "HPODisorderAssociation": [
                {
                    "HPO": {"HPOId": f"HP:{i:07d}", "HPOTerm": f"term{i}"},
                    "HPOFrequency": "Very frequent (99-80%)",
                    "DiagnosticCriteria": None,
                }
                for i in range(1, 6)
            ],
        }
    ]
}


def _tool(operation):
    from tooluniverse.orphadata_tool import OrphadataTool

    return OrphadataTool(
        {
            "name": f"Orphadata_{operation}",
            "type": "OrphadataTool",
            "fields": {"operation": operation},
        }
    )


def _resp(payload):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {"data": {"results": [payload]}}
    r.raise_for_status.return_value = None
    return r


class TestOrphadataGetDisorder(unittest.TestCase):
    def test_disorder_relations_surface_the_moved_to_redirect(self):
        with patch(
            "tooluniverse.orphadata_tool.requests.get",
            return_value=_resp(_DISORDER),
        ):
            data = _tool("get_disorder").run({"orphacode": "284963"})["data"]
        rels = data["disorder_relations"]
        self.assertEqual(len(rels), 1)
        self.assertEqual(rels[0]["association_type"], "Moved to")
        self.assertEqual(rels[0]["root_orphacode"], 99715)
        self.assertEqual(rels[0]["root_preferred_term"], "MASS syndrome")

    def test_external_references_carry_validation_and_icd_url(self):
        with patch(
            "tooluniverse.orphadata_tool.requests.get",
            return_value=_resp(_DISORDER),
        ):
            data = _tool("get_disorder").run({"orphacode": "284963"})["data"]
        ref = data["external_references"][0]
        self.assertEqual(ref["validation_status"], "Validated")
        self.assertEqual(
            ref["icd_url"],
            "https://icd.who.int/browse/latest-release/mms/en#236564145",
        )


class TestOrphadataGetPhenotypes(unittest.TestCase):
    def test_limit_cut_discloses_total_available(self):
        with patch(
            "tooluniverse.orphadata_tool.requests.get",
            return_value=_resp(_PHENOTYPES),
        ):
            result = _tool("get_phenotypes").run(
                {"orphacode": "558", "limit": 2}
            )
        meta = result["metadata"]
        self.assertEqual(len(result["data"]), 2)
        self.assertEqual(meta["returned"], 2)
        self.assertEqual(meta["total_available"], 5)
        self.assertTrue(meta["has_more"])


if __name__ == "__main__":
    unittest.main()
