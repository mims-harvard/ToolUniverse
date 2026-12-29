"""``Tool_Finder_LLM`` must not answer a failed search with "no tools".

``find_tools_llm`` returns ``{"success": False, "error": ...}`` when the model
is unavailable, rate-limited or answers with something that is not JSON.
``find_tools`` threw that away and returned ``[]``, ``""`` or ``("", [])``; the
shipped config sets ``return_list_only``, so ``run`` handed back a bare ``[]``.
A caller with no LLM credential was told that none of the 2940 loaded tools
does what they asked, with the reason discarded.

On origin/main ``test_an_unavailable_model_is_reported`` fails with
``result == []``.
"""

import pytest

from tooluniverse.tool_finder_llm import ToolFinderLLM


class _Universe:
    all_tool_dict = {f"tool_{index}": {"name": f"tool_{index}"} for index in range(200)}

    def return_all_loaded_tools(self, copy_tools=False):
        return list(self.all_tool_dict.values())

    def get_tool_specification_by_names(self, names):
        return [
            self.all_tool_dict[name] for name in names if name in self.all_tool_dict
        ]

    def prepare_tool_prompts(self, tools):
        return list(tools)


@pytest.fixture
def finder(monkeypatch):
    monkeypatch.setattr(
        "tooluniverse.tool_finder_llm.AgenticTool",
        lambda config: type("Stub", (), {"is_available": lambda self: False})(),
    )
    return ToolFinderLLM(
        {
            "name": "Tool_Finder_LLM",
            "type": "ToolFinderLLM",
            "configs": {"return_list_only": True},
        },
        tooluniverse=_Universe(),
    )


def test_an_unavailable_model_is_reported_not_answered_with_nothing(
    finder, monkeypatch
):
    monkeypatch.setattr(
        finder,
        "find_tools_llm",
        lambda **kwargs: {
            "success": False,
            "error": "Tool selection failed: GEMINI_API_KEY not found",
            "selected_tools": [],
        },
    )
    result = finder.run({"description": "find a protein sequence", "limit": 5})
    assert isinstance(result, dict), f"a failed search answered with {result!r}"
    assert result.get("status") == "error", result
    assert "GEMINI_API_KEY" in result["error"], result
    assert result.get("tools") == []


def test_a_search_that_really_found_nothing_still_says_so(finder, monkeypatch):
    """An empty answer from a working model stays an empty answer."""
    monkeypatch.setattr(
        finder,
        "find_tools_llm",
        lambda **kwargs: {"success": True, "selected_tools": []},
    )
    result = finder.run({"description": "something nothing does", "limit": 5})
    assert result == [], result


def test_a_successful_search_is_unchanged(finder, monkeypatch):
    monkeypatch.setattr(
        finder,
        "find_tools_llm",
        lambda **kwargs: {"success": True, "selected_tools": ["tool_7", "tool_8"]},
    )
    result = finder.run({"description": "anything", "limit": 5})
    assert [tool["name"] for tool in result] == ["tool_7", "tool_8"], result
