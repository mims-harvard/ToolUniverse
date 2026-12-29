"""RxClass_get_class_hierarchy: the source value its own description names.

The parameter description said "Default: ATC (the API default when omitted)",
and the wrapper passed whatever it was given straight through. RxNav's
classGraph endpoint names its vocabularies by CLASS TYPE, not by the relaSource
names the other RxClass operations take, so the documented value is refused:

    $ curl 'https://rxnav.nlm.nih.gov/REST/rxclass/classGraph.json\
?classId=C10AA&source=ATC'
    Path or Query Parameter error      (HTTP 400)

    $ curl '...classGraph.json?classId=C10AA&source=ATC1-4'
    {"rxclassGraph":{"rxclassMinConceptItem":[{"classId":"0", ...

Accepted on 2026-12-29: ATC1-4, CHEM, DISEASE, DISPOS, EPC, MESHPA, MOA, PE,
PK, SCHEDULE, STRUCT, TC, VA. Refused with HTTP 400: ATC, atc, MESH, CDC.
"""

import unittest
from unittest.mock import MagicMock, patch

import pytest

pytestmark = pytest.mark.unit


def _tool():
    from tooluniverse.rxclass_tool import RxClassTool

    return RxClassTool(
        {
            "name": "RxClass_get_class_hierarchy",
            "type": "RxClassTool",
            "fields": {"operation": "get_class_hierarchy"},
        }
    )


_GRAPH = {
    "rxclassGraph": {
        "rxclassMinConceptItem": [
            {"classId": "C10AA", "className": "HMG CoA...", "classType": "ATC1-4"},
            {"classId": "C10A", "className": "LIPID...", "classType": "ATC1-4"},
        ],
        "rxclassEdge": [{"classId1": "C10AA", "rela": "isa", "classId2": "C10A"}],
    }
}


def _resp():
    r = MagicMock()
    r.status_code = 200
    r.raise_for_status.return_value = None
    r.json.return_value = _GRAPH
    return r


class TestHierarchySource(unittest.TestCase):
    def _params(self, arguments):
        with patch("tooluniverse.rxclass_tool.requests.get") as get:
            get.return_value = _resp()
            answer = _tool().run(arguments)
        self.assertEqual(answer["status"], "success", answer)
        return get.call_args.kwargs["params"], answer

    def test_atc_is_translated_to_the_class_type_classgraph_accepts(self):
        params, answer = self._params({"class_id": "C10AA", "source": "ATC"})
        self.assertEqual(params.get("source"), "ATC1-4")
        self.assertEqual(answer["metadata"]["source"], "ATC1-4")

    def test_the_refused_value_is_never_sent(self):
        params, _ = self._params({"class_id": "C10AA", "source": "atc"})
        self.assertNotEqual(params.get("source"), "atc")
        self.assertEqual(params.get("source"), "ATC1-4")

    def test_a_class_type_source_is_passed_through(self):
        params, _ = self._params({"class_id": "N0000175605", "source": "EPC"})
        self.assertEqual(params.get("source"), "EPC")

    def test_omitting_source_sends_none(self):
        params, _ = self._params({"class_id": "C10AA"})
        self.assertNotIn("source", params)

    def test_an_unknown_source_is_refused_before_the_request(self):
        with patch("tooluniverse.rxclass_tool.requests.get") as get:
            get.return_value = _resp()
            answer = _tool().run({"class_id": "C10AA", "source": "FMTSME"})
        self.assertEqual(answer["status"], "error", answer)
        self.assertIn("ATC1-4", answer["error"])
        get.assert_not_called()


if __name__ == "__main__":
    unittest.main()
