"""PharmGKB drug-label annotations: one agency's labels passed off as the lot.

The listing defaulted to source=FDA, so a question about a drug was answered
with that drug's FDA annotations only -- and metadata.total_results reported
the FDA count as the total. PharmGKB/ClinPGx annotates four agencies' labels,
and most drugs appear in several. Measured live on 2026-12-29 through the tool:

    warfarin     -> FDA 2, EMA 0, HCSC 2, PMDA 0   (reported: 2)
    clopidogrel  -> FDA 1, EMA 1, HCSC 1, PMDA 1   (reported: 1)

Full listings per agency: FDA 542, HCSC 403, EMA 342, PMDA 52.
"""

import unittest
from unittest.mock import patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.pharmgkb_tool import PharmGKBTool

    return PharmGKBTool(
        {
            "name": "PharmGKB_get_drug_label_annotations",
            "type": "PharmGKBTool",
            "fields": {"operation": "drug_label_annotations"},
        }
    )


_BY_SOURCE = {
    "FDA": [
        {"id": "PA1", "name": "Annotation of FDA Drug Label for warfarin and CYP2C9"},
        {"id": "PA2", "name": "Annotation of FDA Drug Label for warfarin and PROC"},
        {"id": "PA9", "name": "Annotation of FDA Drug Label for bosutinib and ABL1"},
    ],
    "EMA": [
        {"id": "PA3", "name": "Annotation of EMA Drug Label for encorafenib and KRAS"},
    ],
    "HCSC": [
        {"id": "PA4", "name": "Annotation of HCSC Drug Label for warfarin and CYP2C9"},
        {"id": "PA5", "name": "Annotation of HCSC Drug Label for warfarin and PROC"},
    ],
    "PMDA": [
        {"id": "PA6", "name": "Annotation of PMDA Drug Label for abacavir and HLA-B"},
    ],
}


class _Recorder:
    def __init__(self):
        self.sources = []

    def __call__(self, url, params=None, **kwargs):
        source = (params or {}).get("source")
        self.sources.append(source)
        return 200, {"data": list(_BY_SOURCE.get(source, []))}, None


class TestLabelAnnotationsCoverEveryAgency(unittest.TestCase):
    def _run(self, arguments):
        recorder = _Recorder()
        with patch.object(
            _tool().__class__, "_request_json", side_effect=recorder, autospec=False
        ):
            answer = _tool().run(arguments)
        self.assertEqual(answer["status"], "success", answer)
        return answer, recorder

    def test_a_drug_question_covers_all_four_agencies(self):
        answer, recorder = self._run({"drug_name": "warfarin", "limit": 10})
        self.assertEqual(sorted(recorder.sources), ["EMA", "FDA", "HCSC", "PMDA"])
        self.assertEqual(answer["metadata"]["total_results"], 4)
        self.assertEqual(
            answer["metadata"]["matches_per_source"],
            {"FDA": 2, "EMA": 0, "HCSC": 2, "PMDA": 0},
        )

    def test_the_agency_the_answer_covers_is_named(self):
        answer, _ = self._run({"drug_name": "warfarin", "limit": 10})
        self.assertEqual(answer["metadata"]["source"], "ALL")
        self.assertEqual(
            answer["metadata"]["sources_searched"], ["FDA", "EMA", "HCSC", "PMDA"]
        )

    def test_an_explicit_agency_is_still_honoured_alone(self):
        answer, recorder = self._run(
            {"drug_name": "warfarin", "source": "FDA", "limit": 10}
        )
        self.assertEqual(recorder.sources, ["FDA"])
        self.assertEqual(answer["metadata"]["total_results"], 2)
        self.assertEqual(answer["metadata"]["source"], "FDA")

    def test_a_bare_listing_still_defaults_to_one_agency_and_says_which(self):
        answer, recorder = self._run({"limit": 2})
        self.assertEqual(recorder.sources, ["FDA"])
        self.assertEqual(answer["metadata"]["source"], "FDA")
        self.assertEqual(answer["metadata"]["total_results"], 3)

    def test_source_all_is_accepted(self):
        answer, recorder = self._run({"source": "all", "limit": 50})
        self.assertEqual(sorted(recorder.sources), ["EMA", "FDA", "HCSC", "PMDA"])
        self.assertEqual(answer["metadata"]["total_results"], 7)

    def test_an_unknown_agency_is_refused(self):
        recorder = _Recorder()
        with patch.object(
            _tool().__class__, "_request_json", side_effect=recorder, autospec=False
        ):
            answer = _tool().run({"drug_name": "warfarin", "source": "MHRA"})
        self.assertEqual(answer["status"], "error", answer)
        self.assertEqual(recorder.sources, [])


if __name__ == "__main__":
    unittest.main()
