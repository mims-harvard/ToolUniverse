"""KEGG_get_pathway_genes names the genes and takes the ids KEGG search returns.

A KEGG pathway search returns reference ids (map04910); asking for their genes
was "HTTP error: 400". The answer listed numbers only (hsa:3643), no symbols.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.kegg_ext_tool import KEGGExtTool

pytestmark = pytest.mark.unit

ENTRY = """ENTRY       hsa04910                    Pathway
NAME        Insulin signaling pathway - Homo sapiens (human)
GENE        10000  AKT3; RAC-gamma serine/threonine-protein kinase [KO:K04456]
            3643  INSR; insulin receptor [KO:K04527]
            999  uncharacterized protein [KO:K00001]
COMPOUND    C00076  Calcium cation
///
"""


def _run(arguments, status=200, text=ENTRY):
    tool = KEGGExtTool({"name": "t", "fields": {"endpoint": "get_pathway_genes"}})
    with patch("tooluniverse.kegg_ext_tool.requests.get") as get:
        get.return_value = MagicMock(status_code=status, text=text)
        return tool.run(arguments), get


def test_genes_come_with_their_symbols():
    result, get = _run({"pathway_id": "hsa04910"})
    assert result["data"]["genes"] == ["hsa:10000", "hsa:3643", "hsa:999"]
    assert result["data"]["gene_symbols"] == ["AKT3", "INSR", None]
    assert result["data"]["pathway_name"].startswith("Insulin signaling")
    assert get.call_count == 1


@pytest.mark.parametrize(
    "arguments,asked",
    [
        ({"pathway_id": "map04910"}, "hsa04910"),
        ({"pathway_id": "path:map04910", "organism": "mmu"}, "mmu04910"),
        ({"pathway_id": "04910"}, "hsa04910"),
        ({"pathway_id": "path:HSA04910"}, "hsa04910"),
    ],
)
def test_a_reference_id_is_answered_for_an_organism(arguments, asked):
    result, get = _run(arguments)
    assert get.call_args.args[0].endswith(f"/get/{asked}")
    assert result["data"]["pathway_id"] == asked
    assert ("reference pathway" in str(result["metadata"])) == (
        "HSA" not in arguments["pathway_id"]
    )


def test_a_pathway_the_organism_lacks_is_said_so():
    result, _ = _run({"pathway_id": "map00195"}, status=404, text="")
    assert result["status"] == "error"
    assert "does not have this pathway" in result["error"]


def test_a_name_is_not_sent_to_kegg():
    result, get = _run({"pathway_id": "insulin"})
    assert "kegg_search_pathway" in result["error"]
    get.assert_not_called()


@pytest.mark.parametrize(
    "pathway_id,member", [("hsa01100", "hsa:10"), ("ko00010", "ko:K00001")]
)
def test_an_entry_without_a_gene_section_is_not_an_empty_pathway(pathway_id, member):
    """hsa01100 has 1,589 genes and ko00010 109 orthologs, in the link table only."""
    entry = MagicMock(status_code=200, text=f"ENTRY       {pathway_id}\n///\n")
    link = MagicMock(status_code=200, text=f"path:{pathway_id}\t{member}\n")
    tool = KEGGExtTool({"name": "t", "fields": {"endpoint": "get_pathway_genes"}})
    with patch(
        "tooluniverse.kegg_ext_tool.requests.get", side_effect=[entry, link]
    ) as get:
        result = tool.run({"pathway_id": pathway_id})
    assert get.call_args.args[0].endswith(f"/link/{member.split(':')[0]}/{pathway_id}")
    assert result["data"]["pathway_id"] == pathway_id
    assert result["data"]["genes"] == [member]
    assert result["data"]["gene_symbols"] == [None]
    assert "no symbols" in result["metadata"]["symbols_note"]
