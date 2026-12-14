"""Disclosure guard for the disease->gene direction of
CompoundGeneDiseaseAssociationTool's OpenTargets sub-query.

`OpenTargets_get_disease_id_description_by_name` is a fuzzy free-text search,
so any disease string still comes back with a full, relevance-ranked hit list.
`_opentargets_disease_genes` took `hits[0]["id"]` (the top fuzzy hit) and fed
it straight into `OpenTargets_get_associated_targets_by_disease_efoId`, so the
genes returned were those of whatever disease the search ranked first --
labelled under the caller's requested disease, with nothing signalling the
substitution. This is the disease-direction twin of the gene-direction defect
already fixed by Fix-R28D-2 (see test_gene_disease_no_wrong_target_substitution).

Disease names are free text, so an exact-name-or-error rule (as used for gene
symbols) would reject ordinary queries like "CF" or "alzheimer". The fix keeps
resolving to the closest hit but, whenever the chosen record's name is not an
exact (case-insensitive) match for the query, discloses which disease was
actually used -- its name and OpenTargets id -- plus the other candidates, so
the caller can tell the genes are for that disease and re-query if it is wrong.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent.parent / "src"))

from tooluniverse.compound_gene_disease_tool import CompoundGeneDiseaseAssociationTool

pytestmark = pytest.mark.unit


SEARCH_TOOL = "OpenTargets_get_disease_id_description_by_name"
TARGETS_TOOL = "OpenTargets_get_associated_targets_by_disease_efoId"


# Live-shaped hit list for diseaseName="CF": the exact string "CF" is not the
# name of any hit; the top hit is the full disease name "cystic fibrosis".
_FUZZY_SEARCH_RESPONSE = {
    "status": "success",
    "data": {
        "search": {
            "hits": [
                {
                    "id": "MONDO_0009061",
                    "name": "cystic fibrosis",
                    "description": "...",
                },
                {
                    "id": "MONDO_0100233",
                    "name": "CFTR-related disorder",
                    "description": "...",
                },
                {
                    "id": "MONDO_0015075",
                    "name": "CFTR mutation carrier status",
                    "description": "...",
                },
            ]
        }
    },
}

# Hit list for an exact query diseaseName="cystic fibrosis".
_EXACT_SEARCH_RESPONSE = {
    "status": "success",
    "data": {
        "search": {
            "hits": [
                {
                    "id": "MONDO_0009061",
                    "name": "cystic fibrosis",
                    "description": "...",
                },
                {
                    "id": "MONDO_0100233",
                    "name": "CFTR-related disorder",
                    "description": "...",
                },
            ]
        }
    },
}

# The associated targets (genes) for cystic fibrosis (MONDO_0009061).
_CF_TARGETS = {
    "status": "success",
    "data": {
        "disease": {
            "id": "MONDO_0009061",
            "name": "cystic fibrosis",
            "associatedTargets": {
                "count": 2,
                "rows": [
                    {
                        "target": {"id": "ENSG00000001626", "approvedSymbol": "CFTR"},
                        "score": 0.918,
                    },
                    {
                        "target": {"id": "ENSG00000010704", "approvedSymbol": "HFE"},
                        "score": 0.41,
                    },
                ],
            },
        }
    },
}


def _tool():
    return CompoundGeneDiseaseAssociationTool({"name": "gather_test"})


def _fake_tu(responses):
    tu = MagicMock()
    tu.run_one_function.side_effect = lambda call: responses[call["name"]]
    return tu


def _called(tu):
    return [c.args[0] for c in tu.run_one_function.call_args_list]


class TestDiseaseIdDisclosure:
    def test_exact_disease_name_resolves_without_a_note(self):
        tu = _fake_tu({SEARCH_TOOL: _EXACT_SEARCH_RESPONSE, TARGETS_TOOL: _CF_TARGETS})
        sources_failed, notes = [], []

        result = _tool()._opentargets_disease_genes(
            tu, "cystic fibrosis", sources_failed, notes
        )

        # Resolved to the exact-name hit and fetched its targets.
        assert result == _CF_TARGETS
        targets_call = next(c for c in _called(tu) if c["name"] == TARGETS_TOOL)
        assert targets_call["arguments"] == {"efoId": "MONDO_0009061"}
        # An exact name match carries no fabrication risk, so nothing is noted.
        assert notes == []
        assert sources_failed == []

    def test_fuzzy_disease_name_discloses_the_chosen_record(self):
        tu = _fake_tu({SEARCH_TOOL: _FUZZY_SEARCH_RESPONSE, TARGETS_TOOL: _CF_TARGETS})
        sources_failed, notes = [], []

        result = _tool()._opentargets_disease_genes(tu, "CF", sources_failed, notes)

        # It still contributes genes (so the source is not needlessly lost)...
        assert result == _CF_TARGETS
        targets_call = next(c for c in _called(tu) if c["name"] == TARGETS_TOOL)
        assert targets_call["arguments"] == {"efoId": "MONDO_0009061"}
        # ...but it must disclose that "CF" was resolved to a DIFFERENTLY-named
        # record, naming it and its id so the caller can verify or re-query.
        assert len(notes) == 1
        note = notes[0]
        assert "CF" in note
        assert "cystic fibrosis" in note
        assert "MONDO_0009061" in note

    def test_fuzzy_note_names_the_other_candidates(self):
        tu = _fake_tu({SEARCH_TOOL: _FUZZY_SEARCH_RESPONSE, TARGETS_TOOL: _CF_TARGETS})
        notes = []

        _tool()._opentargets_disease_genes(tu, "CF", [], notes)

        note = notes[0]
        assert "CFTR-related disorder" in note

    def test_no_hits_reports_a_failure_and_no_targets_lookup(self):
        empty = {"status": "success", "data": {"search": {"hits": []}}}
        tu = _fake_tu({SEARCH_TOOL: empty, TARGETS_TOOL: _CF_TARGETS})
        sources_failed, notes = [], []

        result = _tool()._opentargets_disease_genes(
            tu, "not a disease", sources_failed, notes
        )

        assert result["status"] == "error"
        assert TARGETS_TOOL not in [c["name"] for c in _called(tu)]
        assert len(sources_failed) == 1
        assert notes == []
