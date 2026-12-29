"""KEGG_get_gene_pathways answered for genes KEGG does not hold.

``/link/pathway/<gene>`` answers HTTP 200 with an empty body both for a gene
KEGG files in no pathway and for a gene it does not hold at all, and the wrapper
read both as ``pathway_count: 0`` with ``status: success``. Live on origin/main:

    gene_id=hsa:99999999  -> success, pathway_count 0   (no such gene)
    gene_id=mmu:7157      -> success, pathway_count 0   (human TP53's Entrez id
                                                         under the mouse code)
    gene_id=hsa:79712     -> success, pathway_count 0   (real gene, no pathways)

The second is the species defect this answers: KEGG gene IDs are
organism-specific, so a human Entrez ID names nothing under 'mmu', and the
wrapper reported that as a mouse gene that takes part in no pathway. KEGG's
entry endpoint separates the three (404, 404, 200); it is now consulted, and
only when there are no pathway links.
"""

from unittest.mock import MagicMock, patch

from tooluniverse.kegg_ext_tool import KEGGExtTool


def _tool():
    return KEGGExtTool(
        {
            "name": "KEGG_get_gene_pathways",
            "fields": {"endpoint": "get_gene_pathways"},
            "parameter": {"type": "object", "properties": {}},
        }
    )


def _run(gene_id, entry_status, link_text="", entry_text="ENTRY       x\n"):
    calls = []

    def fake_get(url, timeout=None, **kwargs):
        calls.append(url)
        response = MagicMock()
        if "/link/pathway/" in url:
            response.status_code = 200
            response.text = link_text
        elif url.endswith(f"/get/{gene_id}"):
            response.status_code = entry_status
            response.text = entry_text if entry_status == 200 else ""
        else:
            response.status_code = 200
            response.text = ""
        return response

    with patch("tooluniverse.kegg_ext_tool.requests.get", side_effect=fake_get):
        return _tool().run({"gene_id": gene_id}), calls


def test_a_gene_kegg_does_not_hold_is_an_error():
    result, _ = _run("hsa:99999999", entry_status=404)

    assert result["status"] == "error"
    assert "no gene hsa:99999999" in result["error"]


def test_a_human_entrez_id_under_the_mouse_code_is_an_error_not_an_empty_answer():
    result, _ = _run("mmu:7157", entry_status=404)

    assert result["status"] == "error"
    assert "organism-specific" in result["error"]
    assert "gene_symbol" in result["error"]


def test_a_real_gene_in_no_pathway_stays_a_success_and_says_which_it_is():
    result, _ = _run("hsa:79712", entry_status=200)

    assert result["status"] == "success"
    assert result["data"]["pathway_count"] == 0
    assert "not an unknown gene" in result["metadata"]["note"]


def test_the_entry_is_only_fetched_when_there_are_no_pathway_links():
    result, calls = _run(
        "hsa:7157",
        entry_status=200,
        link_text="hsa:7157\tpath:hsa04115\n",
    )

    assert result["status"] == "success"
    assert result["data"]["pathway_count"] == 1
    assert not any(url.endswith("/get/hsa:7157") for url in calls)
