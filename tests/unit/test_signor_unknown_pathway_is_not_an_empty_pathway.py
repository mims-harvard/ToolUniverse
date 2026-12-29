"""SIGNOR_get_pathway reported a pathway id SIGNOR does not have as an empty one.

getPathwayData.php answers an unknown pathway with its header row and nothing
else -- HTTP 200, 308 bytes -- so the wrapper's "not found" branch, which tested
for an empty body, never fired. Live on origin/main,
``{"pathway_id": "SIGNOR-NOPE"}`` returned ``status: success`` with
``data: []`` and ``total_interactions: 0``, which is exactly what a real pathway
holding no curated relations would return. SIGNOR's own pathway list (148 ids)
tells the two apart; it is now consulted, and only when the answer is empty.
"""

from unittest.mock import MagicMock

from tooluniverse.signor_tool import SIGNORTool

_RELATION_HEADER = "\t".join(
    [
        "pathway_id",
        "pathway_name",
        "entitya",
        "regulator_location",
        "typea",
        "ida",
        "databasea",
        "entityb",
        "target_location",
        "typeb",
        "idb",
        "databaseb",
        "effect",
        "mechanism",
        "residue",
        "sequence",
        "tax_id",
        "cell_data",
        "tissue_data",
        "modulator_complex",
        "target_complex",
        "modificationa",
        "modaseq",
        "modificationb",
        "modbseq",
        "pmid",
        "direct",
        "annotator",
        "sentence",
        "notes",
        "signor_id",
        "score",
    ]
)

_PATHWAY_LIST = (
    "sig_id\tpath_name\tpath_description\tpath_curator\n"
    "SIGNOR-AD\tAlzheimer disease\tCurated\tlperfetto\n"
    "SIGNOR-EMPTY\tA listed pathway\tCurated\tlperfetto\n"
)


def _tool():
    return SIGNORTool(
        {
            "name": "SIGNOR_get_pathway",
            "fields": {"operation": "get_pathway", "pagination": "local_limit_offset"},
        }
    )


def _responder(relations_text):
    """Answer the relations request, then the pathway-list request."""

    def get(url, params=None, timeout=None):
        response = MagicMock()
        response.status_code = 200
        response.text = relations_text if "pathway" in (params or {}) else _PATHWAY_LIST
        return response

    return get


def test_an_id_signor_does_not_list_is_an_error_not_an_empty_pathway():
    tool = _tool()
    tool.session.get = MagicMock(side_effect=_responder(_RELATION_HEADER + "\n"))

    result = tool.run({"pathway_id": "SIGNOR-NOPE"})

    assert result["status"] == "error"
    assert "no pathway 'SIGNOR-NOPE'" in result["error"]
    assert "SIGNOR_list_pathways" in result["error"]


def test_a_listed_pathway_with_no_relations_is_still_a_success_and_says_so():
    tool = _tool()
    tool.session.get = MagicMock(side_effect=_responder(_RELATION_HEADER + "\n"))

    result = tool.run({"pathway_id": "SIGNOR-EMPTY"})

    assert result["status"] == "success"
    assert result["data"] == []
    assert "not an unknown id" in result["metadata"]["note"]


def test_the_pathway_list_is_only_asked_for_when_the_answer_is_empty():
    tool = _tool()
    row = (
        _RELATION_HEADER
        + "\n"
        + "\t".join(["SIGNOR-AD", "Alzheimer disease"] + [""] * 30)
    )
    tool.session.get = MagicMock(side_effect=_responder(row))

    result = tool.run({"pathway_id": "SIGNOR-AD"})

    assert result["status"] == "success"
    assert len(result["data"]) == 1
    assert tool.session.get.call_count == 1
