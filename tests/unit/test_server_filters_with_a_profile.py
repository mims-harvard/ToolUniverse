"""A server's own filters hold when the workspace has a profile.yaml."""

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.smcp import SMCP

ENTRY = "UniProt_get_entry_by_accession"
FUNCTION = "UniProt_get_function_by_accession"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """A new workspace folder; the first ToolUniverse writes the default profile.yaml."""
    monkeypatch.delenv("TOOLUNIVERSE_PROFILE", raising=False)
    monkeypatch.setenv("TOOLUNIVERSE_HOME", str(tmp_path))
    return tmp_path


def serve(**filters):
    return set(
        SMCP(name="t", search_enabled=False, **filters).tooluniverse.all_tool_dict
    )


def test_only_the_chosen_categories_are_served(workspace):
    names = serve(tool_categories=["uniprot"])
    assert (workspace / "profile.yaml").exists()
    assert ENTRY in names
    assert "ChEMBL_get_molecule" not in names
    assert len(names) < 100


def test_compact_mode_keeps_its_own_tools(workspace):
    names = serve(tool_categories=["uniprot"], compact_mode=True)
    assert {ENTRY, "execute_tool", "get_tool_info"} <= names
    assert "ChEMBL_get_molecule" not in names


def test_an_excluded_tool_is_not_served(workspace):
    names = serve(exclude_tools=[ENTRY])
    assert ENTRY not in names
    assert {FUNCTION, "ChEMBL_get_molecule"} <= names


def test_an_excluded_category_is_not_served(workspace):
    names = serve(exclude_categories=["uniprot"])
    assert FUNCTION not in names
    assert "ChEMBL_get_molecule" in names


def test_what_the_profile_leaves_out_stays_out(workspace):
    (workspace / "profile.yaml").write_text(
        f"name: mine\nversion: '1.0'\ntools:\n  exclude_tools: [{FUNCTION}]\n"
    )
    names = serve(tool_categories=["uniprot"])
    assert ENTRY in names
    assert FUNCTION not in names
    assert "ChEMBL_get_molecule" not in names


@pytest.mark.parametrize(
    "in_profile",
    [f"exclude_tools: [{FUNCTION}]", "exclude_categories: [uniprot]"],
)
@pytest.mark.parametrize(
    "in_server",
    [{"exclude_tools": ["ChEMBL_get_molecule"]}, {"exclude_categories": ["ChEMBL"]}],
)
@pytest.mark.parametrize("given", [False, True])
def test_exclusions_of_both_sides_add_up(workspace, in_profile, in_server, given):
    text = f"name: mine\nversion: '1.0'\ntools:\n  {in_profile}\n"
    file = workspace / ("given.yaml" if given else "profile.yaml")
    file.write_text(text)
    names = serve(profile=str(file) if given else None, **in_server)
    assert FUNCTION not in names
    assert "ChEMBL_get_molecule" not in names
    assert len(names) > 1000


def test_categories_hold_with_a_profile_given_to_the_server(workspace, tmp_path):
    other = tmp_path / "other.yaml"
    other.write_text("name: other\nversion: '1.0'\ntools:\n  categories: []\n")
    names = serve(profile=str(other), tool_categories=["uniprot"])
    assert ENTRY in names
    assert "ChEMBL_get_molecule" not in names


def test_without_filters_the_profile_decides(workspace):
    assert len(serve()) > 1000


def test_a_tooluniverse_handed_over_is_left_alone(workspace):
    tu = ToolUniverse()
    before = list(tu.all_tool_dict)
    SMCP(
        name="t",
        tooluniverse_config=tu,
        tool_categories=["uniprot"],
        search_enabled=False,
    )
    assert list(tu.all_tool_dict)[: len(before)] == before
