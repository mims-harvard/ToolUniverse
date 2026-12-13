"""NCATSTranslator_query_associations surfaces per-edge knowledge facets.

A one-hop "treats" query returns a mix of edges: some are curated
knowledge_assertions that a chemical is approved_for_condition, others are
logical_entailments or literature co-occurrences. The old row reported only
score, knowledge source and a publication count, so an FDA-approved treatment
was indistinguishable from an inferred association.

Mocked against the real Aragorn/TRAPI response shape captured live on
2026-12-12 (shepherd.transltr.io/aragorn/query).
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.ncats_translator_tool import NCATSTranslatorTool

pytestmark = pytest.mark.unit


def _edge(predicate, knowledge_level, approval=None, phase=None):
    attrs = [{"attribute_type_id": "biolink:knowledge_level", "value": knowledge_level}]
    if approval:
        attrs.append(
            {"attribute_type_id": "biolink:clinical_approval_status", "value": approval}
        )
    if phase:
        attrs.append(
            {"attribute_type_id": "biolink:max_research_phase", "value": phase}
        )
    return {
        "subject": "chem",
        "object": "dis",
        "predicate": predicate,
        "sources": [
            {
                "resource_role": "primary_knowledge_source",
                "resource_id": "infores:drugcentral",
            }
        ],
        "attributes": attrs,
    }


_PAYLOAD = {
    "message": {
        "results": [
            {
                "node_bindings": {"n1": [{"id": "CHEBI:145499"}]},
                "analyses": [{"score": 0.9, "edge_bindings": {"e0": [{"id": "ea"}]}}],
            },
            {
                "node_bindings": {"n1": [{"id": "CHEBI:9999"}]},
                "analyses": [{"score": 0.4, "edge_bindings": {"e0": [{"id": "eb"}]}}],
            },
        ],
        "knowledge_graph": {
            "nodes": {
                "CHEBI:145499": {
                    "name": "Donepezil",
                    "categories": ["biolink:ChemicalEntity"],
                },
                "CHEBI:9999": {
                    "name": "Inferred chemical",
                    "categories": ["biolink:ChemicalEntity"],
                },
            },
            "edges": {
                "ea": _edge(
                    "biolink:treats",
                    "knowledge_assertion",
                    approval="approved_for_condition",
                    phase="clinical_trial_phase_4",
                ),
                "eb": _edge("biolink:treats", "logical_entailment"),
            },
        },
    }
}


def _run():
    resp = MagicMock()
    resp.status_code = 200
    resp.json.return_value = _PAYLOAD
    resp.raise_for_status = MagicMock()
    tool = NCATSTranslatorTool(
        {"name": "t", "fields": {"operation": "query_associations"}}
    )
    with patch(
        "tooluniverse.ncats_translator_tool.requests.post", return_value=resp
    ):
        return tool.run(
            {
                "entity_id": "MONDO:0004975",
                "target_category": "ChemicalEntity",
                "predicate": "treats",
            }
        )


def test_approved_treatment_is_distinguishable_from_inference():
    result = _run()
    by_name = {r["name"]: r for r in result["data"]}

    approved = by_name["Donepezil"]
    assert approved["clinical_approval_status"] == ["approved_for_condition"]
    assert approved["knowledge_levels"] == ["knowledge_assertion"]
    assert approved["max_research_phase"] == ["clinical_trial_phase_4"]

    inferred = by_name["Inferred chemical"]
    assert inferred["clinical_approval_status"] == []
    assert inferred["knowledge_levels"] == ["logical_entailment"]


def test_rows_carry_the_actual_predicate():
    result = _run()
    assert all(r["predicates"] == ["biolink:treats"] for r in result["data"])
