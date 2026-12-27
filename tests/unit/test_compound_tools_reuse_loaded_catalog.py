"""A tool that calls other tools must use the catalogue already loaded, not load it again."""

from unittest.mock import patch

import pytest

from tooluniverse import ToolUniverse

pytestmark = pytest.mark.unit

CALLS = [
    ("gather_disease_profile", {"disease": "cystic fibrosis"}),
    ("gather_drug_profile", {"drug": "imatinib"}),
    ("gather_gene_disease_associations", {"gene": "CFTR"}),
    ("gather_target_profile", {"target": "EGFR"}),
    ("annotate_variant_multi_source", {"variant": "BRAF V600E"}),
    ("resolve_identifier_for_gene_or_protein", {"identifier": "TP53"}),
]


@pytest.fixture(scope="module")
def tu():
    instance = ToolUniverse()
    instance.load_tools()
    return instance


@pytest.mark.parametrize("name, arguments", CALLS)
def test_sub_tools_run_on_the_loaded_catalogue(tu, name, arguments):
    tool = tu.init_tool(tu.all_tool_dict[name], add_to_cache=False)
    asked = []

    def answer(call, *_args, **_kwargs):
        asked.append(call["name"])
        return {"status": "error", "error": "not asked in this test"}

    with (
        patch.object(tu, "run_one_function", side_effect=answer),
        patch.object(
            ToolUniverse,
            "load_tools",
            side_effect=AssertionError("loaded the catalogue again"),
        ),
    ):
        tool.run(dict(arguments))
    assert asked


def test_a_tool_missing_from_a_partial_catalogue_is_still_found():
    partial = ToolUniverse()
    partial.load_tools()
    config = partial.all_tool_dict["gather_drug_profile"]
    partial.all_tool_dict = {"gather_drug_profile": config}
    tool = partial.init_tool(config, add_to_cache=False)
    asked = []

    def answer(self, call, *_args, **_kwargs):
        asked.append((self is partial, call["name"] in self.all_tool_dict))
        return {"status": "error", "error": "not asked in this test"}

    with patch.object(ToolUniverse, "run_one_function", answer):
        tool.run({"drug": "imatinib"})
    assert asked and set(asked) == {(False, True)}
