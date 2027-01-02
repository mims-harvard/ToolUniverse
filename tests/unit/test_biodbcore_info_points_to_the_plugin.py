"""What `get_biodbcore_info` tells an agent about the BioDbCoRe plugin.

BioDbCoRe adds its tools through the `tooluniverse.plugins` entry point, only
when it is installed with the extra `tooluniverse`. This entry is how an agent
finds out that the plugin exists, so its answer has to work without PyPI,
name the install command with the extra, and show only the tools it announces.
"""

import re
from typing import Any, Dict
from unittest.mock import patch

import pytest
import requests

from tooluniverse import ToolUniverse

pytestmark = pytest.mark.unit

TOOL = "get_biodbcore_info"


@pytest.fixture(scope="module")
def answer() -> Dict[str, Any]:
    """The answer through ToolUniverse, with PyPI unreachable."""
    tu = ToolUniverse()
    tu.load_tools(include_tools=[TOOL])
    with patch(
        "tooluniverse.package_tool.requests.get",
        side_effect=requests.exceptions.ConnectionError("PyPI is unreachable"),
    ):
        return tu.run(
            {"name": TOOL, "arguments": {"include_examples": True}}, use_cache=False
        )


def test_it_answers_from_its_own_record_when_pypi_is_unreachable(answer):
    assert answer["status"] == "success", answer
    assert answer["source"] == "local"
    assert "PyPI is unreachable" in answer["pypi_error"]
    assert answer["usage_example"] and answer["quick_start"]


def test_the_install_command_carries_the_extra_that_loads_the_plugin(answer):
    """Without `[tooluniverse]` the package installs, but no tool appears."""
    assert "biodbcore[tooluniverse]" in answer["installation"]["pip"]


def test_the_example_calls_only_the_tools_the_description_announces():
    tu = ToolUniverse()
    tu.load_tools(include_tools=[TOOL])
    config = tu.all_tool_dict[TOOL]
    announced = set(re.findall(r"BioDbCoRe_\w+", config["description"]))
    called = set(
        re.findall(
            r"['\"]name['\"]\s*:\s*['\"](\w+)['\"]",
            config["local_info"]["usage_example"],
        )
    )
    assert announced, "the description names no plugin tool"
    assert called, "the example calls no tool"
    assert called <= announced, f"not announced: {sorted(called - announced)}"
