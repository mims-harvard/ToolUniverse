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
                "rows": [
                    {"drug": {"name": "TAMOXIFEN", "isApproved": True}},
                    {"drug": {"name": "PACLITAXEL", "isApproved": True}},
                ],
            },
        }
    },
}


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

    lead = results["lead_discovery"]
    assert "error" not in lead, lead
    assert lead["total_drugs"] == 2
    assert lead["approved_drugs"] == 2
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
