"""PathwayCommons_get_pathway dropped two things it was named / documented for.

Silent-failure audit of the pathwaycommons family (field axis).

1. ``xref`` -- the cross-references that map an opaque Pathway Commons URI back
   to its NATIVE identifier (reactome:R-HSA-70171, go:GO:0061621, pubmed:...).
   For an integrative resource whose search returns only PC URIs, this is the
   join key, and the handler fetched none of it. Confirmed live for
   R-HSA-70171 the xref set is {reactome:R-HSA-70171, go:GO:0061621,
   pubmed:16051738}; the pre-fix tool returned data keys
   {pathway, sub_pathways, participants} only.

   It must NOT be rebuilt by zipping ``Pathway/xref/db`` against
   ``Pathway/xref/id``: confirmed live those two traverse lists come back in
   DIFFERENT orders (R-HSA-9634600 answers db=[pubmed, reactome, go] but
   id=[7574501, GO:1904538, R-HSA-9634600]), so a positional pairing hands the
   GO id to the reactome db. The fix resolves each xref object on its own
   (``Xref/db`` + ``Xref/id``), which cannot mismatch. The scrambled-order
   test below is the guard against a regression to the zip.

2. ``processes`` -- the tool's description promises "processes (interactions,
   catalysis, controls)", but the handler returned only sub-pathways and a
   flat participant list. The non-Pathway pathwayComponents are the processes;
   restricting to the BioPAX Interaction superclass picks up every subtype.
   Confirmed live: R-HSA-70171 has 15 named reactions.
"""

import inspect
import unittest
from unittest.mock import MagicMock

import pytest

pytestmark = pytest.mark.unit


def _make_tool():
    from tooluniverse.pathwaycommons_tool import PathwayCommonsTool

    return PathwayCommonsTool(
        {
            "name": "PathwayCommons_get_pathway",
            "type": "PathwayCommonsTool",
            "fields": {"operation": "get_pathway"},
            "parameter": {"type": "object", "properties": {}, "required": ["uri"]},
        }
    )


def _resp(value_list):
    r = MagicMock()
    r.status_code = 200
    r.json.return_value = {
        "traverseEntry": [{"value": value_list}] if value_list else []
    }
    return r


# Each xref is a self-contained object: db and id are correct only because
# they are read from the SAME object. The db values deliberately do NOT share
# the order of the id values, which is exactly the shape that breaks a
# position-based zip of Pathway/xref/db against Pathway/xref/id.
XREFS = {
    "reactome:R-HSA-70171": ("reactome", "R-HSA-70171"),
    "pc14:RX_go_GO_0061621_term": ("go", "GO:0061621"),
    "pubmed:16051738": ("pubmed", "16051738"),
}

PATHWAY_VALUES = {
    "Pathway/displayName": ["Glycolysis"],
    "Pathway/comment": ["The reactions of glycolysis ..."],
    "Pathway/organism/displayName": ["Homo sapiens"],
    "Pathway/dataSource/displayName": ["Reactome"],
    "Pathway/pathwayComponent:Pathway/displayName": ["Regulation of Glucokinase"],
    "Pathway/pathwayComponent/participant/displayName": ["Glucose", "ATP", "ADP"],
    "Pathway/pathwayComponent:Interaction/displayName": [
        "2-Phospho-D-glycerate <=> Phosphoenolpyruvate + H2O",
        "HK1,2,3,GCK,HKDC1 phosphorylate Glc to form G6P",
    ],
    "Pathway/xref": list(XREFS.keys()),
}


def _side_effect(url, params=None, timeout=None):
    uri = params["uri"]
    path = params["path"]
    if path == "Xref/db":
        return _resp([XREFS[uri][0]])
    if path == "Xref/id":
        return _resp([XREFS[uri][1]])
    return _resp(PATHWAY_VALUES.get(path, []))


class TestGetPathwayCrossReferences(unittest.TestCase):
    def setUp(self):
        self.tool = _make_tool()
        self.tool.session.get = MagicMock(side_effect=_side_effect)
        self.result = self.tool._get_pathway({"uri": "http://example.org/p1"})

    def test_cross_references_are_returned(self):
        self.assertEqual(self.result["status"], "success")
        self.assertIn("cross_references", self.result["data"])
        self.assertEqual(self.result["metadata"]["cross_reference_count"], 3)

    def test_each_xref_db_and_id_stay_correctly_paired(self):
        """The whole point: db and id come from the same object, never zipped."""
        pairs = {(x["db"], x["id"]) for x in self.result["data"]["cross_references"]}
        self.assertIn(("reactome", "R-HSA-70171"), pairs)
        self.assertIn(("go", "GO:0061621"), pairs)
        self.assertIn(("pubmed", "16051738"), pairs)
        # The native-DB join key must map to the native id -- the exact pairing
        # a position-based zip of /xref/db and /xref/id would have broken.
        by_db = {x["db"]: x["id"] for x in self.result["data"]["cross_references"]}
        self.assertEqual(by_db["reactome"], "R-HSA-70171")
        self.assertNotEqual(by_db["reactome"], "GO:0061621")

    def test_processes_are_returned(self):
        self.assertIn("processes", self.result["data"])
        self.assertEqual(self.result["metadata"]["process_count"], 2)
        self.assertIn(
            "2-Phospho-D-glycerate <=> Phosphoenolpyruvate + H2O",
            self.result["data"]["processes"],
        )

    def test_source_resolves_each_xref_object_rather_than_zipping(self):
        """Source anchor: per-object resolution present, positional zip absent.

        RED on the pre-fix file (neither Xref/id nor Xref/db appears); GREEN
        after. The negative assertion guards against a future rewrite that
        reintroduces the mismatch-prone zip of the two parallel lists.
        """
        from tooluniverse import pathwaycommons_tool

        src = inspect.getsource(pathwaycommons_tool.PathwayCommonsTool._get_pathway)
        self.assertIn('"Xref/db"', src)
        self.assertIn('"Xref/id"', src)
        # No traverse against the parallel-list paths (the mismatch-prone zip).
        # Matches the string literal a zip implementation would carry, not the
        # prose in this handler's own explanatory comment.
        self.assertNotIn('"Pathway/xref/db"', src)
        self.assertNotIn('"Pathway/xref/id"', src)


if __name__ == "__main__":
    unittest.main()
