"""Silent-failures guard for the InterPro entry/structure family.

Two sibling handlers over one API dropped the substance of what they are
named for, while the neighbouring handler in the same family kept it:

* ``InterPro_get_structures_for_entry`` (InterProMemberDBTool) is named
  "PDB structures whose chains contain an InterPro domain/family" but
  returned only ``pdb_id/title/experiment_type/resolution`` -- nothing
  about the containment. The ``/structure/pdb/entry/interpro/{id}``
  response carries, per structure, the matching chain(s), the residue
  ranges in both the UniProt and the PDB author frames, the UniProt
  protein the chain maps to, and the entry type. Its sibling
  ``InterPro_get_structures_for_domain`` already returns exactly this.

* ``InterPro_search_entries`` (InterProEntryTool) returned only
  ``accession/name/type`` plus three counts, dropping the entry's GO-term
  mapping and its integrated member-database signatures -- what an InterPro
  entry IS. Its sibling ``InterPro_get_entries_for_protein`` already
  returns both from the same ``/entry/interpro`` shape.

Each case below asserts, against a fixture that mirrors the live response,
that the dropped field now reaches the caller; a source anchor pins the
fix so a regression goes red.
"""

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import tooluniverse.interpro_entry_tool as entry_mod
import tooluniverse.interpro_member_db_tool as member_mod
from tooluniverse.interpro_entry_tool import InterProEntryTool
from tooluniverse.interpro_member_db_tool import InterProMemberDBTool

pytestmark = pytest.mark.unit


# A faithful slice of GET /structure/pdb/entry/interpro/IPR000719/ -- the
# `entries` block is what the tool is named for and used to drop entirely.
_STRUCTURE_PAYLOAD = {
    "count": 8373,
    "next": None,
    "results": [
        {
            "metadata": {
                "accession": "10bl",
                "name": "Crystal Structure of a kinase",
                "source_database": "pdb",
                "experiment_type": "x-ray",
                "resolution": 2.6,
            },
            "entries": [
                {
                    "accession": "IPR000719",
                    "entry_type": "domain",
                    "source_database": "interpro",
                    "protein": "q4e2l0",
                    "protein_length": 474,
                    "chain": "A",
                    "entry_protein_locations": [
                        {
                            "fragments": [
                                {"start": 130, "end": 395, "dc-status": "CONTINUOUS"}
                            ],
                            "model": None,
                            "score": None,
                            "representative": False,
                        }
                    ],
                    "entry_structure_locations": [
                        {
                            "fragments": [
                                {
                                    "start": 9,
                                    "end": 274,
                                    "auth_start": 130,
                                    "auth_end": 395,
                                    "dc-status": "CONTINUOUS",
                                }
                            ],
                            "model": None,
                            "score": None,
                            "representative": False,
                        }
                    ],
                },
                {
                    "accession": "IPR000719",
                    "entry_type": "domain",
                    "source_database": "interpro",
                    "protein": "q4e2l0",
                    "protein_length": 474,
                    "chain": "B",
                    "entry_protein_locations": [],
                    "entry_structure_locations": [],
                },
            ],
        }
    ],
}


# A faithful slice of GET /entry/interpro?search=kinase&extra_fields=counts.
_SEARCH_PAYLOAD = {
    "count": 120,
    "next": None,
    "results": [
        {
            "metadata": {
                "accession": "IPR000719",
                "name": "Protein kinase domain",
                "source_database": "interpro",
                "type": "domain",
                "integrated": None,
                "member_databases": {"pfam": {"PF00069": "Pkinase"}},
                "go_terms": [
                    {
                        "identifier": "GO:0004672",
                        "name": "protein kinase activity",
                        "category": {"code": "F", "name": "molecular_function"},
                    }
                ],
            },
            "extra_fields": {
                "counts": {"proteins": 100, "structures": 50, "taxa": 30}
            },
        }
    ],
}


def _json_response(payload):
    resp = MagicMock()
    resp.status_code = 200
    resp.content = b"{...}"
    resp.json.return_value = payload
    resp.raise_for_status.return_value = None
    return resp


class TestStructuresForEntryKeepsContainment:
    def test_chains_and_locations_reach_the_caller(self):
        tool = InterProMemberDBTool(
            {"fields": {"endpoint": "get_structures_for_entry"}}
        )
        with patch.object(
            member_mod.requests,
            "get",
            return_value=_json_response(_STRUCTURE_PAYLOAD),
        ):
            result = tool.run({"interpro_id": "IPR000719", "page_size": 5})

        assert result["status"] == "success"
        struct = result["data"]["structures"][0]
        # The original four fields are still there.
        assert struct["pdb_id"] == "10bl"
        assert struct["resolution"] == 2.6
        # The containment the tool is named for, previously dropped:
        assert struct["chains"] == ["A", "B"]
        assert struct["entry_type"] == "domain"
        assert struct["protein"] == "q4e2l0"
        assert struct["protein_length"] == 474
        assert struct["entries_matched"] == ["IPR000719"]
        # UniProt-frame residue range of the match.
        prot_frag = struct["protein_locations"][0]["fragments"][0]
        assert (prot_frag["start"], prot_frag["end"]) == (130, 395)
        # Structure/author-frame range with the PDB author numbering beside it.
        struct_frag = struct["structure_locations"][0]["fragments"][0]
        assert (struct_frag["start"], struct_frag["end"]) == (9, 274)
        assert (struct_frag["auth_start"], struct_frag["auth_end"]) == (130, 395)

    def test_source_anchor_present(self):
        src = Path(member_mod.__file__).read_text()
        # 0 in the parent commit; the fix reads both coordinate frames.
        assert src.count("entry_structure_locations") >= 1


class TestSearchEntriesKeepsGoTermsAndMemberDatabases:
    def test_go_terms_and_member_databases_reach_the_caller(self):
        tool = InterProEntryTool({"fields": {"endpoint": "search_entries"}})
        with patch.object(
            entry_mod.requests,
            "get",
            return_value=_json_response(_SEARCH_PAYLOAD),
        ):
            result = tool.run({"query": "kinase", "page_size": 5})

        assert result["status"] == "success"
        row = result["data"]["entries"][0]
        assert row["accession"] == "IPR000719"
        assert row["protein_count"] == 100  # existing field untouched
        # The defining attributes of an InterPro entry, previously dropped:
        assert row["member_databases"] == {"pfam": {"PF00069": "Pkinase"}}
        assert row["go_terms"] == [
            {
                "identifier": "GO:0004672",
                "name": "protein kinase activity",
                "category": "molecular_function",
            }
        ]

    def test_source_anchor_present(self):
        src = Path(entry_mod.__file__).read_text()
        # 2 occurrences in the parent commit (get_entries_for_protein only, which
        # both selects the key and reads it from `meta`); the fix makes
        # search_entries do the same, so both handlers now carry it: 4.
        assert src.count('"member_databases"') == 4
