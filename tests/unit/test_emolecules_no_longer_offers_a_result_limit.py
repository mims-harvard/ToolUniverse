"""eMolecules_search declared max_results over an answer that has no results.

eMolecules has no public search API, so both search tools answer with a browse
URL and nothing else -- their own descriptions say so. A declared
"Maximum results (default: 20)" over that answer is a limit that cannot do
anything, and reads as a promise of a result list.
"""

import json
import unittest
from importlib.resources import files

import pytest

pytestmark = pytest.mark.unit

_CONFIGS = {
    c["name"]: c
    for c in json.loads(
        (files("tooluniverse.data") / "emolecules_tools.json").read_text(
            encoding="utf-8"
        )
    )
}


class NoResultLimitIsDeclaredTest(unittest.TestCase):
    def test_neither_search_tool_declares_max_results(self):
        for name in ("eMolecules_search", "eMolecules_search_smiles"):
            with self.subTest(tool=name):
                props = _CONFIGS[name]["parameter"]["properties"]
                self.assertNotIn("max_results", props)

    def test_the_search_parameters_that_remain_still_work(self):
        from tooluniverse.emolecules_tool import EMoleculesTool

        tool = EMoleculesTool(_CONFIGS["eMolecules_search"])
        out = tool.run({"operation": "search", "query": "aspirin"})
        self.assertEqual(out["status"], "success")
        self.assertIn("q=aspirin", out["data"]["search_url"])


if __name__ == "__main__":
    unittest.main()
