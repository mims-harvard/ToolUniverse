"""One search of any kind leaves nothing of the index to be made by the next one."""

from functools import cached_property

from tooluniverse import ToolUniverse
from tooluniverse.tool_finder_keyword import ToolFinderKeyword, _ToolIndex


def search(tu, text):
    call = {"name": "Tool_Finder_Keyword", "arguments": {"description": text}}
    return tu.run_one_function(call, use_cache=False)


def test_the_first_search_completes_the_index():
    tu = ToolUniverse()
    tu.load_tools()
    search(tu, "protein")  # one word needs less of the index than several
    index = tu._get_tool_instance("Tool_Finder_Keyword")._tool_index
    parts = {
        name for name, v in vars(_ToolIndex).items() if isinstance(v, cached_property)
    }
    assert len(parts) >= 5
    assert parts <= set(vars(index))

    before = {name: vars(index)[name] for name in parts}
    assert search(tu, "protein structure of an enzyme")
    assert all(vars(index)[name] is before[name] for name in parts)


def test_word_counts_set_after_the_build_are_used(monkeypatch):
    """The hosted service weighs words in its own way and sets the counts to match."""
    build = ToolFinderKeyword._build_tool_index

    def build_and_weigh(self, tools):
        build(self, tools)
        for entry in self._tool_index.values():
            entry["raw_token_count"] = 7

    monkeypatch.setattr(ToolFinderKeyword, "_build_tool_index", build_and_weigh)
    tu = ToolUniverse()
    tu.load_tools(tool_type=["uniprot", "tool_finder", "ChEMBL", "opentarget"])
    search(tu, "protein")
    index = tu._get_tool_instance("Tool_Finder_Keyword")._tool_index
    assert set(index.lengths.values()) == {7}
