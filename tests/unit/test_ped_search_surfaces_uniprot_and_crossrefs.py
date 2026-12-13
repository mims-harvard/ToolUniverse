"""Regression guard: PED_search_entries must surface the UniProt join key and
external cross-references, and must not report an always-null field.

WHY: PED_search_entries accepts a ``uniprot_acc`` filter and is described as a
way to "find all ensembles of a protein", yet each result row dropped the
UniProt accession it was matched on. The accession is carried live by the
search endpoint at ``result[].construct_chains[].fragments[].uniprot_acc`` --
confirmed against https://deposition.proteinensemble.org/v1/entries?uniprot_acc=P04637
where PED00037 maps to ['P04637', 'P45481'].

Worse, the row returned ``publication_identifier``: a key the SEARCH record
does not carry (only the full /entries/{id} record does). The live search
``description`` object holds only {authors, ensembles_type,
entry_cross_reference, experimental_cross_reference, ontology_terms, title} --
no ``publication_identifier`` -- so the field was null on every result ever
returned. A field that is present and always empty is worse than one that is
absent: the caller cannot tell "no DOI" from "never asked for".

The fix drops the always-null ``publication_identifier`` and surfaces what the
search payload actually answers -- the UniProt join key, the entry's external
cross-references (DisProt/BMRB), and the model count. Each field below is
asserted for a reason named in its comment.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.ped_tool import PEDTool

pytestmark = pytest.mark.unit


# A search row shaped like the live /v1/entries response for uniprot_acc=P04637
# (PED00037). The search record carries NO publication_identifier.
_SEARCH = {
    "count": 29,
    "limit": 3,
    "offset": 0,
    "result": [
        {
            "entry_id": "PED00037",
            "models_count": 20,
            "description": {
                "title": "Solution Structure of p53-TAD::Cbp-TAZ1",
                "authors": [{"name": "A. Example"}],
                "entry_cross_reference": [{"db": "disprot", "id": "DP00086"}],
                "experimental_cross_reference": [{"db": "bmrb", "id": "16659"}],
                "ontology_terms": [{"name": "NMR", "id": "00120"}],
            },
            "construct_chains": [
                {"chain_name": "A", "fragments": [{"uniprot_acc": "P04637"}]},
                {"chain_name": "B", "fragments": [{"uniprot_acc": "P45481"}]},
            ],
        }
    ],
}


def _resp(json_data):
    resp = MagicMock()
    resp.status_code = 200
    resp.json = MagicMock(return_value=json_data)
    resp.raise_for_status = MagicMock(side_effect=None)
    return resp


def _tool():
    return PEDTool(
        {
            "name": "PED_search_entries",
            "type": "PEDTool",
            "fields": {"operation": "search_entries"},
        }
    )


def test_search_row_carries_uniprot_join_key():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_SEARCH)):
        out = _tool().run({"uniprot_acc": "P04637", "limit": 3})
    assert out["status"] == "success"
    row = out["data"][0]
    # the join key the browse filtered on, distinct and in order
    assert row["uniprot_accessions"] == ["P04637", "P45481"]


def test_search_row_carries_cross_references():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_SEARCH)):
        out = _tool().run({"uniprot_acc": "P04637"})
    row = out["data"][0]
    refs = {(r["db"], r["id"]) for r in row["cross_references"]}
    # DisProt (disorder record) and BMRB (NMR data) the ensemble derives from
    assert ("disprot", "DP00086") in refs
    assert ("bmrb", "16659") in refs


def test_search_row_carries_model_count():
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_SEARCH)):
        out = _tool().run({"uniprot_acc": "P04637"})
    assert out["data"][0]["num_models"] == 20


def test_search_row_drops_always_null_publication_identifier():
    # The search record has no publication_identifier; the row must not carry
    # a field that is structurally null on every result.
    with patch("tooluniverse.ped_tool.requests.get", return_value=_resp(_SEARCH)):
        out = _tool().run({"uniprot_acc": "P04637"})
    assert "publication_identifier" not in out["data"][0]
