import ast
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from tooluniverse.mgnify_expanded_tool import MGnifyExpandedTool


pytestmark = pytest.mark.unit
_ROOT = Path(__file__).parents[2]


def _config(name):
    path = _ROOT / "src/tooluniverse/data/mgnify_expanded_tools.json"
    return next(item for item in json.loads(path.read_text()) if item["name"] == name)


@pytest.mark.parametrize("page", [0, -1, True, "2", 1.5])
def test_analysis_pagination_rejects_invalid_page_before_network(page):
    with patch("tooluniverse.mgnify_expanded_tool.requests.get") as get:
        result = MGnifyExpandedTool(_config("MGnify_get_go_terms")).run(
            {"analysis_id": "MGYA00585482", "page": page}
        )

    assert result["status"] == "error"
    assert result["parameter"] == "page"
    get.assert_not_called()


@pytest.mark.parametrize("page_size", [0, 101, -1, True, "25", 1.5])
def test_analysis_pagination_rejects_invalid_page_size_without_clamping(page_size):
    with patch("tooluniverse.mgnify_expanded_tool.requests.get") as get:
        result = MGnifyExpandedTool(_config("MGnify_get_interpro")).run(
            {"analysis_id": "MGYA00585482", "page_size": page_size}
        )

    assert result["status"] == "error"
    assert result["parameter"] == "page_size"
    get.assert_not_called()


def test_taxonomy_rejects_invalid_rna_type_instead_of_silently_using_ssu():
    with patch("tooluniverse.mgnify_expanded_tool.requests.get") as get:
        result = MGnifyExpandedTool(_config("MGnify_get_taxonomy")).run(
            {"analysis_id": "MGYA00585482", "rna_type": "16s"}
        )

    assert result["status"] == "error"
    assert result["parameter"] == "rna_type"
    get.assert_not_called()


@pytest.mark.parametrize(
    "name,expected_defaults",
    [
        ("MGnify_get_taxonomy", ["ssu", 1, 25]),
        ("MGnify_get_go_terms", [1, 25]),
        ("MGnify_get_interpro", [1, 25]),
        ("MGnify_list_analysis_downloads", [1, 100]),
    ],
)
def test_generated_wrappers_expose_page_controls(name, expected_defaults):
    path = _ROOT / f"src/tooluniverse/tools/{name}.py"
    module = ast.parse(path.read_text())
    function = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == name
    )
    names = [argument.arg for argument in function.args.args]
    assert "page" in names
    assert "page_size" in names
    assert [
        ast.literal_eval(value) for value in function.args.defaults
    ] == expected_defaults
