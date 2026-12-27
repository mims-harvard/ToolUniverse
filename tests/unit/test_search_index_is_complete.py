"""One search of any kind leaves nothing of the index to be made by the next one."""

from functools import cached_property

from tooluniverse import ToolUniverse
from tooluniverse.tool_finder_keyword import _ToolIndex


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
