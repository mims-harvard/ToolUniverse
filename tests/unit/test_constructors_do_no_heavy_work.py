"""Creating a tool does not do the work of a question that may never be asked."""

import importlib
import subprocess
import sys
import types

import pandas as pd
import pytest

from tooluniverse import dataset_tool, openfda_tool, package_discovery_tool
from tooluniverse.dataset_tool import DatasetTool

pytestmark = pytest.mark.unit

NAME_LIST = "tooluniverse.data.fda_drugs_with_brand_generic_names_for_tool"


# ---- DatasetTool -----------------------------------------------------------


def _config(path, **extra):
    return {
        "name": "fixture_tool",
        "description": "test",
        "type": "DatasetTool",
        "local_dataset_path": str(path),
        "query_schema": {"search_fields": ["name", "synonyms"], "limit": 2},
        "parameter": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {}, **extra},
        },
    }


@pytest.fixture
def table(tmp_path, monkeypatch):
    """A small CSV, and the list of times pandas read it."""
    path = tmp_path / "rows.csv"
    path.write_text(
        "name,id,synonyms\naspirin,1,ASA | acetylsalicylic acid\n"
        "aspirin lysine,2,\nbuffered aspirin,3,\nibuprofen,4,IBU\n",
        encoding="utf-8",
    )
    reads = []
    real = pd.read_csv
    monkeypatch.setattr(
        pd, "read_csv", lambda *a, **k: (reads.append(a), real(*a, **k))[1]
    )
    monkeypatch.setattr(dataset_tool, "_TABLES", {}, raising=False)
    return path, reads


def test_the_table_is_read_at_the_first_question_and_once(table):
    path, reads = table
    first, second = DatasetTool(_config(path)), DatasetTool(_config(path))
    assert reads == []
    assert first.run({"query": "ibuprofen"})["results"][0]["name"] == "ibuprofen"
    assert second.run({"query": "ibuprofen"})["results"][0]["name"] == "ibuprofen"
    assert len(reads) == 1
    assert first.dataset is second.dataset


def test_a_filter_leaves_the_shared_table_as_it_was(table):
    path, _ = table
    config = _config(path, field={}, condition={}, value={})
    tool = DatasetTool(config)
    ask = {"field": "name", "condition": "contains", "value": "aspirin"}
    before = tool.run(ask)
    tool.run({"query": "aspirin"})
    assert before["total_matches"] == 3
    assert tool.run(ask) == before


def test_a_failed_download_is_told_and_tried_again(table, monkeypatch):
    path, _ = table
    answers = [
        {"success": False, "error": "no route to host"},
        {"success": True, "local_path": str(path)},
    ]
    monkeypatch.setattr(dataset_tool, "download_from_hf", lambda c: answers.pop(0))
    config = _config(path)
    config["hf_dataset_path"] = {"repo_id": "x/y", "path_in_repo": "rows.csv"}
    tool = DatasetTool(config)
    assert "no route to host" in tool.run({"query": "aspirin"})["error"]
    assert tool.run({"query": "aspirin"})["results"]


def test_a_search_says_how_many_records_match(table):
    path, _ = table
    result = DatasetTool(_config(path)).run({"query": "aspirin"})
    assert result["total_results"] == 3
    assert result["returned_results"] == len(result["results"]) == 2


def test_an_exact_search_checks_each_synonym(table):
    path, _ = table
    result = DatasetTool(_config(path)).run({"query": "asa", "exact_match": True})
    assert [r["name"] for r in result["results"]] == ["aspirin"]
    assert result["results"][0]["matched_fields"] == ["synonyms"]


def test_a_search_in_fields_the_table_lacks_is_an_error(table):
    path, _ = table
    config = _config(path, search_fields={})
    result = DatasetTool(config).run({"query": "aspirin", "search_fields": ["Name"]})
    assert result["status"] == "error"
    assert "synonyms" in result["error"]


# ---- FDA brand and generic names -------------------------------------------


@pytest.fixture
def name_list(monkeypatch):
    stub = types.ModuleType(NAME_LIST)
    stub.drug_list = [
        {"brand_name": "Senna", "generic_name": "SENNOSIDES"},
        {"brand_name": "Senna-S", "generic_name": "DOCUSATE SODIUM AND SENNOSIDES"},
        {"brand_name": "Imdelltra", "generic_name": "tarlatamab"},
    ]
    maps = getattr(openfda_tool, "_brand_generic_maps", None)
    if maps:
        maps.cache_clear()
    monkeypatch.setitem(sys.modules, NAME_LIST, stub)
    yield stub
    if maps:
        maps.cache_clear()


def test_the_name_list_is_not_read_when_the_tool_is_made(monkeypatch):
    monkeypatch.setitem(sys.modules, NAME_LIST, None)  # importing it would raise
    openfda_tool.FDADrugLabelGetDrugGenericNameTool()


@pytest.mark.parametrize(
    "name, generic",
    [
        ("Senna-S", "DOCUSATE SODIUM AND SENNOSIDES"),
        ("Senna", "SENNOSIDES"),
        ("tarlatamab-dlle", "tarlatamab"),
    ],
)
def test_a_suffix_is_cut_only_from_an_unknown_name(name_list, name, generic):
    tool = openfda_tool.FDADrugLabelGetDrugGenericNameTool()
    assert tool.run({"drug_name": name})["openfda.generic_name"] == generic


@pytest.mark.parametrize(
    "rows,expected",
    [
        (
            [
                {
                    "openfda.generic_name": ["DOCUSATE AND X"],
                    "openfda.brand_name": ["Senna-X"],
                }
            ],
            {
                "openfda.generic_name": "DOCUSATE AND X",
                "openfda.brand_name": "Senna-X",
                "status": "success",
            },
        ),
        ([], None),
    ],
)
def test_another_product_is_asked_for_by_its_whole_name(
    name_list, monkeypatch, rows, expected
):
    """'Senna-X' is not in the list, so openFDA is asked; it is never Senna."""
    asked = []

    def run(_self, arguments):
        asked.append(arguments["drug_name"])
        return {"results": rows}

    monkeypatch.setattr(openfda_tool.FDADrugLabelTool, "run", run)
    tool = openfda_tool.FDADrugLabelGetDrugGenericNameTool()
    out = tool.run({"drug_name": "Senna-X"})
    assert asked == ["Senna-X"]
    if expected:
        assert out == expected
    else:
        assert out["status"] == "error" and "Senna-X" in out["error"]


def test_the_list_itself_is_not_kept(monkeypatch, tmp_path):
    monkeypatch.delitem(sys.modules, NAME_LIST, raising=False)
    stub = types.ModuleType(NAME_LIST)
    stub.drug_list = [{"brand_name": "A", "generic_name": "B"}]

    def fake_import(name):
        sys.modules[name] = stub
        return stub

    openfda_tool._brand_generic_maps.cache_clear()
    monkeypatch.setattr(
        openfda_tool, "importlib", types.SimpleNamespace(import_module=fake_import)
    )
    assert openfda_tool._brand_generic_maps() == ({"A": "B"}, {"B": "A"})
    assert NAME_LIST not in sys.modules
    openfda_tool._brand_generic_maps.cache_clear()


# ---- Web search ------------------------------------------------------------


def test_package_discovery_makes_the_web_search_tool_when_it_searches(monkeypatch):
    web_search = importlib.import_module("tooluniverse.web_search_tool")
    made = []

    class Fake:
        def __init__(self, config):
            made.append(config)

        def run(self, arguments):
            return {"status": "success", "results": []}

    monkeypatch.setattr(web_search, "WebSearchTool", Fake)
    tool = package_discovery_tool.DynamicPackageDiscovery({"name": "x"})
    assert made == []
    tool._search_pypi_via_web("numpy")
    tool._search_pypi_via_web("scipy")
    assert len(made) == 1


@pytest.mark.parametrize(
    "module, heavy",
    [
        ("web_search_tool", "tooluniverse.mcp_client_tool"),
        ("nhanes_tool", "pandas"),
    ],
)
def test_importing_the_module_leaves_the_heavy_library_out(module, heavy):
    code = (
        "import sys, tooluniverse\n"
        f"sys.modules.pop({heavy!r}, None)\n"
        f"sys.modules.pop('tooluniverse.{module}', None)\n"
        f"import tooluniverse.{module}\n"
        f"print({heavy!r} in sys.modules)"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert out.stdout.split()[-1:] == ["False"], out.stderr[-500:]
