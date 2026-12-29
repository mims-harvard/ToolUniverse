"""RCSBGraphQL_get_polymer_entity answered about entity 1 when asked about an entry.

Given only ``pdb_id``, the tool silently appended ``_1`` and returned that one
entity as the whole answer. PDB entities are not ordered protein-first:
measured live on 2026-12-28, 1TUP (the p53-DNA complex) has three polymer
entities, 1 and 2 being 21-nucleotide DNA strands and the 219-residue p53
protein being entity 3. A caller asking for the sequence of 1TUP got
``TTTCCTAGACTTGCCCAATTA`` -- the wrong molecule, with nothing in the answer
saying two more entities existed.

The fake below replays both GraphQL shapes from the live
https://data.rcsb.org/graphql endpoint, so the old code still gets its
one-entity answer and the test can show what that answer was.
"""

from unittest.mock import Mock

import pytest

from tooluniverse.rcsb_graphql_tool import RCSBGraphQLTool

pytestmark = pytest.mark.unit


def _dna(suffix, chain, sequence):
    return {
        "rcsb_id": f"1TUP_{suffix}",
        "rcsb_polymer_entity": {"pdbx_description": f"DNA strand {suffix}"},
        "entity_poly": {
            "pdbx_strand_id": chain,
            "rcsb_entity_polymer_type": "DNA",
            "type": "polydeoxyribonucleotide",
            "pdbx_seq_one_letter_code_can": sequence,
        },
        "rcsb_polymer_entity_annotation": None,
        "rcsb_entity_source_organism": None,
    }


_P53 = {
    "rcsb_id": "1TUP_3",
    "rcsb_polymer_entity": {"pdbx_description": "PROTEIN (P53 TUMOR SUPPRESSOR )"},
    "entity_poly": {
        "pdbx_strand_id": "A,B,C",
        "rcsb_entity_polymer_type": "Protein",
        "type": "polypeptide(L)",
        "pdbx_seq_one_letter_code_can": "S" * 219,
    },
    "rcsb_polymer_entity_annotation": [
        {"annotation_id": "PF00870", "type": "Pfam", "description": None}
    ],
    "rcsb_entity_source_organism": [
        {"scientific_name": "Homo sapiens", "ncbi_taxonomy_id": 9606}
    ],
}

_ENTITIES = {
    "1TUP_1": _dna(1, "E", "TTTCCTAGACTTGCCCAATTA"),
    "1TUP_2": _dna(2, "F", "ATAATTGGGCAAGTCTAGGAA"),
    "1TUP_3": _P53,
}


def _fake_post(monkeypatch):
    """Answer either GraphQL query shape the way RCSB does."""
    seen = {}

    def post(url, json=None, headers=None, timeout=None):
        query = (json or {})["query"]
        seen["query"] = query
        if "polymer_entities(entity_ids:" in query:
            ids = [i for i in _ENTITIES if f'"{i}"' in query]
            payload = {
                "data": {"polymer_entities": [_ENTITIES[i] for i in ids]},
            }
        else:
            # entries(entry_ids: [...]) { polymer_entities { ... } }
            # RCSB returns them in its own order, not entity order.
            payload = {
                "data": {
                    "entries": [
                        {
                            "rcsb_id": "1TUP",
                            "polymer_entities": [
                                _ENTITIES["1TUP_3"],
                                _ENTITIES["1TUP_2"],
                                _ENTITIES["1TUP_1"],
                            ],
                        }
                    ]
                }
            }
        response = Mock(status_code=200)
        response.raise_for_status.return_value = None
        response.json.return_value = payload
        return response

    monkeypatch.setattr("tooluniverse.rcsb_graphql_tool.requests.post", post)
    return seen


def _tool():
    return RCSBGraphQLTool({"fields": {"endpoint": "polymer_entity"}})


def test_pdb_id_alone_returns_every_polymer_entity_of_the_entry(monkeypatch):
    _fake_post(monkeypatch)

    result = _tool().run({"pdb_id": "1TUP"})

    assert result["status"] == "success"
    assert [e["entity_id"] for e in result["data"]] == [
        "1TUP_1",
        "1TUP_2",
        "1TUP_3",
    ]
    assert result["metadata"]["entity_count"] == 3
    # The molecule the entry is known for must be in the answer.
    protein = [e for e in result["data"] if e["polymer_type"] == "Protein"]
    assert len(protein) == 1
    assert protein[0]["sequence_length"] == 219
    assert protein[0]["source_organisms"] == [
        {"scientific_name": "Homo sapiens", "ncbi_taxonomy_id": 9606}
    ]


def test_entity_num_still_fetches_exactly_that_entity(monkeypatch):
    seen = _fake_post(monkeypatch)

    result = _tool().run({"pdb_id": "1TUP", "entity_num": 3})

    assert [e["entity_id"] for e in result["data"]] == ["1TUP_3"]
    assert "polymer_entities(entity_ids:" in seen["query"]


def test_entity_ids_still_fetches_exactly_those_entities(monkeypatch):
    _fake_post(monkeypatch)

    result = _tool().run({"entity_ids": "1TUP_1,1TUP_2"})

    assert [e["entity_id"] for e in result["data"]] == ["1TUP_1", "1TUP_2"]
    assert result["metadata"]["returned"] == 2
