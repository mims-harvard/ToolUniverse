"""An identifier typed in another case, or with its version, finds its record.

Databases compare identifiers as plain strings, so ``p04637`` answered
"0 structures" and ``ENSG00000141510.18`` "0 genes" -- a success that reads as
"nothing on record".
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse import ToolUniverse
from tooluniverse.identifier_spelling import (
    canonical_spelling,
    without_ensembl_version,
)

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "parameter,given,expected",
    [
        ("uniprot_accession", "p04637", "P04637"),
        ("accession", " p04637-2 ", "P04637-2"),
        ("uniprot_ids", ["p04637", "a0a024r1r8"], ["P04637", "A0A024R1R8"]),
        ("target_chembl_id__exact", "chembl203", "CHEMBL203"),
        ("ensemblId", "ensg00000141510", "ENSG00000141510"),
        ("gencode_id", "ENSG00000141510.18", "ENSG00000141510.18"),
        ("rsid", "RS429358", "rs429358"),
        # Not identifiers, or not certainly so: left alone.
        ("gene_symbol", "P2ry12", "P2ry12"),
        ("query", "chembl25 binding", "chembl25 binding"),
        ("accession", "gse12345", "gse12345"),
        ("limit", 5, 5),
    ],
)
def test_canonical_spelling(parameter, given, expected):
    assert canonical_spelling(parameter, given) == expected


def test_version_is_removed_only_from_an_ensembl_id():
    assert without_ensembl_version("ENSG00000141510.18") == "ENSG00000141510"
    assert without_ensembl_version("NM_000546.6") == "NM_000546.6"
    assert without_ensembl_version(None) is None


def _reply(payload):
    reply = MagicMock(status_code=200, headers={}, text="")
    reply.json.return_value = payload
    return reply


def test_a_lower_case_accession_reaches_the_database_in_upper_case():
    tu = ToolUniverse()
    tu.load_tools(include_tools=["PDBeSIFTS_get_best_structures"])
    with patch("tooluniverse.pdbe_sifts_tool.requests.get") as get:
        get.return_value = _reply({"P04637": [{"pdb_id": "8dc8"}]})
        result = tu.run_one_function(
            {
                "name": "PDBeSIFTS_get_best_structures",
                "arguments": {"uniprot_accession": "p04637"},
            },
            use_cache=False,
        )
    assert "P04637" in get.call_args.args[0]
    assert result["data"]["total_structures"] == 1


@pytest.mark.parametrize(
    "tool,arguments,where",
    [
        (
            "MyGene_get_gene_annotation",
            {"gene_id": "ENSG00000141510.18"},
            "tooluniverse.mygene_tool.requests.get",
        ),
        (
            "MyGene_query_genes",
            {"query": "ENSG00000141510.18"},
            "tooluniverse.mygene_tool.requests.get",
        ),
        (
            "ensembl_lookup_gene",
            {"gene_id": "ENSG00000141510.18"},
            "tooluniverse.ensembl_tool.request_with_retry",
        ),
        (
            "ensembl_get_xrefs",
            {"id": "ENSG00000141510.18"},
            "tooluniverse.ensembl_tool.request_with_retry",
        ),
        (
            "HPA_get_gene_basic_info_by_ensembl_id",
            {"ensembl_id": "ENSG00000141510.18"},
            "tooluniverse.hpa_tool.requests.get",
        ),
        (
            "Bgee_get_gene_expression",
            {"gene_id": "ENSG00000141510.18", "species_id": "9606"},
            "tooluniverse.bgee_tool.requests.get",
        ),
        (
            "BridgeDb_xrefs",
            {"identifier": "ENSG00000141510.18", "source": "Ensembl"},
            "tooluniverse.bridgedb_tool.requests.Session.get",
        ),
        (
            "Ensembl_get_cross_references",
            {"ensembl_id": "ENSG00000141510.18"},
            "tooluniverse.ensembl_xrefs_tool.requests.get",
        ),
        (
            "Ensembl_get_gene_overlapping_features",
            {"gene_id": "ENSG00000141510.18"},
            "tooluniverse.ensembl_overlap_tool.requests.get",
        ),
        (
            "APPRIS_get_principal_isoform",
            {"gene_id": "ENSG00000141510.18"},
            "tooluniverse.appris_tool.request_with_retry",
        ),
    ],
)
def test_the_version_is_not_sent_to_a_service_that_indexes_plain_ids(
    tool, arguments, where
):
    tu = ToolUniverse()
    tu.load_tools(include_tools=[tool])
    with patch(where) as get:
        get.return_value = _reply({})
        tu.run_one_function({"name": tool, "arguments": arguments}, use_cache=False)
    sent = str(get.call_args_list)
    assert "ENSG00000141510" in sent
    assert "ENSG00000141510.18" not in sent


def test_the_archive_is_asked_about_the_version_given():
    tu = ToolUniverse()
    tu.load_tools(include_tools=["ensembl_get_archive"])
    with patch("tooluniverse.ensembl_tool.request_with_retry") as get:
        get.return_value = _reply({})
        tu.run_one_function(
            {
                "name": "ensembl_get_archive",
                "arguments": {"id": "ENSG00000141510.18"},
            },
            use_cache=False,
        )
    assert "ENSG00000141510.18" in str(get.call_args_list)
