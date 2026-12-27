"""Every skill's leading `---` block must be YAML, because hosts parse it as YAML.

Ten descriptions held an unquoted ": " ("... decisions: which kit ..."), which YAML reads as a nested
mapping and rejects. A host with a strict parser then drops the skill, or its description, so it is
never offered. Skills served over MCP must also list these fields exactly as a YAML parser reads them.
"""

from pathlib import Path

import pytest
import yaml

pytestmark = pytest.mark.unit

REPO = Path(__file__).resolve().parents[2]
TREES = ("skills", "plugin/skills", "plugins/tooluniverse/skills")


def _frontmatter(path):
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "---"
    return yaml.safe_load("\n".join(lines[1 : lines.index("---", 1)]))


@pytest.mark.parametrize("tree", TREES)
def test_frontmatter_parses_and_names_its_folder(tree):
    problems = []
    skills = sorted((REPO / tree).glob("*/SKILL.md"))
    assert skills
    for path in skills:
        try:
            fields = _frontmatter(path)
        except (yaml.YAMLError, ValueError, AssertionError) as error:
            problems.append(f"{path.parent.name}: {str(error).splitlines()[0]}")
            continue
        if fields.get("name") != path.parent.name or not fields.get("description"):
            problems.append(
                f"{path.parent.name}: name or description is missing or wrong"
            )
    assert not problems, "quote the value:\n" + "\n".join(problems)
