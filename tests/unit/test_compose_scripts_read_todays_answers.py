"""Compose scripts must read the shape their inner tools answer today.

Recorded 2026-12-25 against the live services:

* `OpenTargets_get_associated_drugs_by_disease_efoId` answers
  `data.disease.drugAndClinicalCandidates` -- `knownDrugs` is gone. The
  pipeline only read `knownDrugs`, so every disease, including breast cancer
  with its full list upstream, was recorded as "No drug data available".
* `OpenTargets_get_associated_targets_by_disease_efoId` returns
  `{"status": "error", "error": "OpenTargets migrated most disease IDs from
  EFO to MONDO ..."}` for a legacy EFO id -- the id the pipeline's own shipped
  example passes. Reading `result["data"]` off that raised KeyError and the
  pipeline reported `{"target_selection": {"error": "'data'"}}`, throwing away
  the one message that said what to do.
"""

import json
from pathlib import Path

import jsonschema
import pytest

import tooluniverse
from tooluniverse.compose_scripts.comprehensive_drug_discovery import (
    compose as drug_discovery_compose,
)
from tooluniverse.compose_scripts.tool_graph_generation import (
    compose as graph_compose,
)

pytestmark = pytest.mark.unit


_EFO_MIGRATION_ERROR = {
    "status": "error",
    "error": (
        "OpenTargets returned no disease for ID 'EFO_0000305'. OpenTargets "
        "migrated most disease IDs from EFO to MONDO, so many legacy EFO "
        "disease IDs now resolve to null. Pass a current MONDO ID."
    ),
}

_TARGETS_TODAY = {
    "status": "success",
    "data": {
        "disease": {
            "id": "MONDO_0007254",
            "name": "breast cancer",
            "associatedTargets": {
                "count": 4123,
                "returned": 25,
                "truncated": True,
                "rows": [
                    {
                        "target": {"id": "ENSG00000141510", "approvedSymbol": "TP53"},
                        "score": 0.83,
                    }
                ],
            },
        }
    },
}

_DRUGS_TODAY = {
    "status": "success",
    "data": {
        "disease": {
            "id": "MONDO_0007254",
            "name": "breast cancer",
            # The key OpenTargets uses now. The old name was knownDrugs.
            "drugAndClinicalCandidates": {
                "count": 2311,
                "returned": 2,
                # No `isApproved` key: OpenTargets reports clinical stages.
                "rows": [
                    {
                        "drug": {
                            "id": "CHEMBL83",
                            "name": "TAMOXIFEN",
                            "maximumClinicalStage": "APPROVAL",
                        },
                        "maxClinicalStage": "APPROVAL",
                    },
                    {
                        "drug": {
                            "id": "CHEMBL428647",
                            "name": "PKI-179",
                            "maximumClinicalStage": "PHASE_1",
                        },
                        "maxClinicalStage": "PHASE_1",
                    },
                    {
                        "drug": {
                            "id": "CHEMBL1201225",
                            "name": "IODINE",
                            "maximumClinicalStage": "APPROVAL",
                        },
                        "maxClinicalStage": "PHASE_3",
                    },
                ],
            },
        }
    },
}


_TARGETS_TOOL = "OpenTargets_get_associated_targets_by_disease_efoId"
_DRUGS_TOOL = "OpenTargets_get_associated_drugs_by_disease_efoId"


def _config(name):
    path = Path(tooluniverse.__file__).parent / "data" / "compose_tools.json"
    configs = json.loads(path.read_text(encoding="utf-8"))
    return next(config for config in configs if config["name"] == name)


class _FakeUniverse:
    def __init__(self, loaded=()):
        self.all_tool_dict = {name: object() for name in loaded}


def _recording_call_tool(answers):
    calls = []

    def call_tool(name, arguments):
        calls.append((name, arguments))
        if name in answers:
            return answers[name]
        return f"Invalid function call: Function name {name} not found in loaded tools."

    return call_tool, calls


def test_a_drug_list_upstream_is_not_reported_as_no_drug_data():
    """drugAndClinicalCandidates is the key the service answers with."""
    call_tool, _calls = _recording_call_tool(
        {
            "OpenTargets_get_associated_targets_by_disease_efoId": _TARGETS_TODAY,
            "OpenTargets_get_associated_drugs_by_disease_efoId": _DRUGS_TODAY,
        }
    )

    results = drug_discovery_compose(
        {"disease_efo_id": "MONDO_0007254"}, _FakeUniverse(), call_tool
    )

    # `size` is not a parameter of that tool, and asking for the whole list is
    # what it answers with anyway.
    assert _calls[1] == (
        "OpenTargets_get_associated_drugs_by_disease_efoId",
        {"efoId": "MONDO_0007254"},
    )

    lead = results["lead_discovery"]
    assert "error" not in lead, lead
    assert lead["total_drugs"] == 3
    # One drug is approved FOR breast cancer; two are approved for something.
    assert lead["approved_for_this_disease"] == 1
    assert lead["approved_for_any_indication"] == 2
    assert lead["total_drugs_upstream"] == 2311
    # And the targets phase names the targets it selected.
    assert results["targets_considered"][0]["symbol"] == "TP53"


def test_an_inner_tools_own_diagnosis_reaches_the_caller():
    """Not `{"error": "'data'"}`: the inner tool said what to pass instead."""
    call_tool, _calls = _recording_call_tool(
        {
            "OpenTargets_get_associated_targets_by_disease_efoId": _EFO_MIGRATION_ERROR,
        }
    )

    results = drug_discovery_compose(
        {"disease_efo_id": "EFO_0000305"}, _FakeUniverse(), call_tool
    )

    message = results["target_selection"]["error"]
    assert "MONDO" in message
    assert "OpenTargets_get_associated_targets_by_disease_efoId" in message
    assert message != "'data'"
    assert results["target_selection"]["disease_efo_id"] == "EFO_0000305"


def test_a_missing_inner_tool_is_named_with_the_key_it_needs():
    """An agentic step that is not loaded must say which key is missing."""
    from tooluniverse.compose_scripts.literature_tool import compose as lit_compose

    call_tool, _calls = _recording_call_tool(
        {
            "EuropePMC_search_articles": {"status": "success", "data": {"hits": []}},
            "openalex_literature_search": {"status": "success", "data": []},
            "PubTator3_LiteratureSearch": {"status": "success", "data": []},
        }
    )

    result = lit_compose({"research_topic": "statins"}, _FakeUniverse(), call_tool)

    assert result["success"] is False
    assert "MedicalLiteratureReviewer" in result["error"]
    assert "API_KEY" in result["error"]
    # The literature that was retrieved is not thrown away.
    assert set(result["literature"]) == {"pmc", "openalex", "pubtator"}


def test_the_graph_pipeline_writes_nothing_into_the_callers_directory(
    tmp_path, monkeypatch
):
    """No output_path means no file, and no stale file read back as a start."""
    monkeypatch.chdir(tmp_path)
    stale = tmp_path / "tool_relationship_graph.json"
    stale.write_text(
        json.dumps({"nodes": [{"id": "Ghost"}], "edges": [{"source": "Ghost"}]}),
        encoding="utf-8",
    )

    call_tool, calls = _recording_call_tool(
        {
            "ToolRelationshipDetector": {
                "status": "success",
                "data": {"related": False},
            }
        }
    )

    result = graph_compose(
        {
            "tool_configs": [
                {"name": "A", "description": "a", "type": "RESTTool"},
                {"name": "B", "description": "b", "type": "RESTTool"},
            ]
        },
        _FakeUniverse(("ToolRelationshipDetector",)),
        call_tool,
    )

    assert result["status"] == "success"
    assert result["output_file"] is None
    assert [node["id"] for node in result["graph"]["nodes"]] == ["A", "B"]
    # The stale file is untouched and no new file appeared next to it.
    assert json.loads(stale.read_text(encoding="utf-8"))["nodes"] == [{"id": "Ghost"}]
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "tool_relationship_graph.json"
    ]


def test_the_shipped_example_does_not_ask_for_a_file_in_the_callers_directory():
    """The config's own example wrote into whatever directory it ran in."""
    config_path = Path(tooluniverse.__file__).parent / "data" / "compose_tools.json"
    configs = json.loads(config_path.read_text(encoding="utf-8"))
    pipeline = next(
        cfg for cfg in configs if cfg["name"] == "ToolGraphGenerationPipeline"
    )
    for example in pipeline.get("test_examples", []):
        assert "output_path" not in example
    properties = pipeline["parameter"]["properties"]
    assert "default" not in properties["output_path"]


def test_no_tool_is_skipped_by_a_name_left_in_from_a_debugging_run():
    """Every pair is evaluated, whatever the tools are called."""
    names = ["get_em_3d_fitting_and_reconstruction_details", "A", "B"]
    call_tool, calls = _recording_call_tool(
        {"ToolRelationshipDetector": {"relationships": []}}
    )

    result = graph_compose(
        {"tool_configs": [{"name": name, "type": "RESTTool"} for name in names]},
        _FakeUniverse(("ToolRelationshipDetector",)),
        call_tool,
    )

    assert [node["id"] for node in result["graph"]["nodes"]] == names
    assert result["graph"]["stats"]["pairs_evaluated"] == 3
    asked = [json.loads(arguments["tool_a"])["name"] for _, arguments in calls]
    assert asked == names[:2]


def test_the_shipped_example_names_a_disease_open_targets_still_answers_for():
    """EFO_0001074 resolves to null today; the pipeline's example used it."""
    configs = json.loads(
        (Path(tooluniverse.__file__).parent / "data" / "compose_tools.json").read_text(
            encoding="utf-8"
        )
    )
    pipeline = next(
        cfg for cfg in configs if cfg["name"] == "ComprehensiveDrugDiscoveryPipeline"
    )
    for example in pipeline["test_examples"]:
        assert example["disease_efo_id"].startswith(("MONDO_", "HP_"))


def test_a_tool_that_is_not_loaded_is_named():
    """Its answer is a text, and the tool's own name contains "disease"."""
    call_tool, _calls = _recording_call_tool({})
    arguments = {"disease_efo_id": "MONDO_0007254"}
    results = drug_discovery_compose(arguments, _FakeUniverse(), call_tool)
    message = results["target_selection"]["error"]
    assert _TARGETS_TOOL in message and "not found in loaded tools" in message


@pytest.mark.parametrize(
    "answer, expected",
    [
        (None, "not found in loaded tools"),
        ({"status": "error", "error": "HTTP 503"}, "HTTP 503"),
        ({"status": "error", "error": "HTTP 503", "data": None}, "HTTP 503"),
        (
            {"status": "success", "data": {"disease": {"id": "MONDO_0007254"}}},
            "lists no drugs",
        ),
    ],
)
def test_a_failed_drug_list_is_not_an_empty_one(answer, expected):
    """And the later steps still run."""
    answers = {_TARGETS_TOOL: _TARGETS_TODAY}
    if answer is not None:
        answers[_DRUGS_TOOL] = answer
    call_tool, _calls = _recording_call_tool(answers)
    arguments = {"disease_efo_id": "MONDO_0007254"}
    results = drug_discovery_compose(arguments, _FakeUniverse(), call_tool)
    assert expected in results["lead_discovery"]["error"]


def test_the_answers_match_their_declared_schemas():
    """The new counts are declared, and a graph without a file is allowed."""
    call_tool, _calls = _recording_call_tool(
        {_TARGETS_TOOL: _TARGETS_TODAY, _DRUGS_TOOL: _DRUGS_TODAY}
    )
    arguments = {"disease_efo_id": "MONDO_0007254"}
    results = drug_discovery_compose(arguments, _FakeUniverse(), call_tool)
    schema = _config("ComprehensiveDrugDiscoveryPipeline")["return_schema"]
    lead = schema["properties"]["lead_discovery"]["properties"]
    assert set(results["lead_discovery"]) <= set(lead)
    for key in ("lead_discovery", "targets_considered"):
        jsonschema.validate(results[key], schema["properties"][key])

    pipeline = _config("ToolGraphGenerationPipeline")
    graph = graph_compose(
        pipeline["test_examples"][0],
        _FakeUniverse(("ToolRelationshipDetector",)),
        call_tool,
    )
    assert graph["output_file"] is None
    jsonschema.validate(graph, pipeline["return_schema"])
