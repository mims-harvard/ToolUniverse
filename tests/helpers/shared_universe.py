"""One loaded ToolUniverse per test class, for tests that only read it.

Loading the catalogue takes about half a second of processor time, and a class
that did it in ``setUp`` paid that for every test. A test that loads, clears,
adds or switches something takes ``fresh_universe()`` instead. If one forgets,
the class fails at the end, so the change cannot reach other tests unseen.
"""

from __future__ import annotations

import hashlib
import json

from tooluniverse import ToolUniverse


def catalogue_fingerprint(tu) -> str:
    """Changes when a tool is added, removed, reordered or edited."""
    state = [tu.all_tools, tu.all_tool_dict, tu.tool_category_dicts]
    text = json.dumps(state, default=lambda value: sorted(map(repr, value)))
    return hashlib.sha256(text.encode()).hexdigest()


def loaded_universe():
    """A new ToolUniverse with the default catalogue."""
    tu = ToolUniverse()
    tu.load_tools()
    return tu


class SharedUniverse:
    """Mix in before ``unittest.TestCase``; gives the tests ``self.tu``."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tu = loaded_universe()
        cls.addClassCleanup(cls.tu.close)
        cls._fingerprint = catalogue_fingerprint(cls.tu)

    @classmethod
    def tearDownClass(cls):
        assert catalogue_fingerprint(cls.tu) == cls._fingerprint, (
            f"a test in {cls.__name__} changed the shared ToolUniverse; "
            "use `self.tu = self.fresh_universe()` in that test"
        )
        super().tearDownClass()

    def fresh_universe(self):
        """This test's own instance, closed when the test ends."""
        tu = loaded_universe()
        self.addCleanup(tu.close)
        return tu
