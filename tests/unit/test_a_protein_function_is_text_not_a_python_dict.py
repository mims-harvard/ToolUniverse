"""annotate_variant_multi_source published a Python dict repr as the function.

UniProt_get_function_by_accession returns a list of DICTS, not of strings --
confirmed live for BRAF (P15056):
``[{"value": "Protein kinase involved in the transduction of mitogenic
signals...", "evidences": [...]}]``. The aggregator did ``str(fn_list[0])[:300]``,
so the published text opened with a literal ``{'value': '`` that spent 11 of the
300 characters on punctuation, ended mid-word with no closing quote, and dropped
the `evidences` the comment rests on.
"""

import tooluniverse.compound_variant_tool as module
from tooluniverse.compound_variant_tool import CompoundVariantAnnotationTool

BRAF_COMMENT = {
    "value": (
        "Protein kinase involved in the transduction of mitogenic signals from "
        "the cell membrane to the nucleus (Probable). Phosphorylates MAP2K1, and "
        "thereby activates the MAP kinase signal transduction pathway "
        "(PubMed:21441910, PubMed:29433126). Phosphorylates PFKFB2 "
        "(PubMed:36402789). May play a role in the postsynaptic responses of "
        "hippocampal neurons."
    ),
    "evidences": [{"evidenceCode": "ECO:0000269", "source": "PubMed"}],
}


class _FakeCatalog:
    """Answers UniProt the way the live service does, with no network."""

    def run_one_function(self, call):
        name = call["name"]
        if name == "UniProt_search":
            return {
                "status": "success",
                "data": {
                    "results": [
                        {
                            "accession": "P15056",
                            "protein_name": "Serine/threonine-protein kinase B-raf",
                            "gene_names": ["BRAF"],
                        }
                    ]
                },
            }
        if name == "UniProt_get_function_by_accession":
            # A list of dicts, which is what the live tool returns.
            return [BRAF_COMMENT]
        return {"status": "error", "error": "not part of this test"}


def _uniprot_block():
    tool = CompoundVariantAnnotationTool(
        {
            "name": "annotate_variant_multi_source",
            "type": "CompoundVariantAnnotationTool",
            "parameter": {"type": "object", "properties": {}},
        }
    )
    original = module.loaded_catalog
    module.loaded_catalog = lambda _tu: _FakeCatalog()
    try:
        result = tool.run({"gene": "BRAF"})
    finally:
        module.loaded_catalog = original
    return result["data"]["annotations"]["uniprot"]


def test_the_function_is_the_comments_text_and_not_its_repr():
    out = _uniprot_block()

    # The defect: the answer began with the dict's own punctuation.
    assert not out["function"].startswith("{")
    assert "'value'" not in out["function"]
    assert out["function"].startswith("Protein kinase involved in the transduction")


def test_the_evidence_behind_the_comment_is_not_dropped():
    out = _uniprot_block()
    assert out["function_evidences"] == BRAF_COMMENT["evidences"]


def test_a_cut_function_says_it_was_cut_and_does_not_end_mid_word():
    out = _uniprot_block()

    assert out["function_truncated"] is True
    assert out["function_full_length"] == len(BRAF_COMMENT["value"])
    assert out["function"].endswith("...")
    # Cut on a word boundary: the last real word must be whole.
    last_word = out["function"][: -len("...")].rsplit(" ", 1)[-1]
    assert last_word in BRAF_COMMENT["value"].split()


def test_a_short_comment_is_passed_through_untouched():
    out = module._uniprot_function({"value": "Short function."})
    assert out == {"function": "Short function."}


def test_a_plain_string_comment_still_works():
    out = module._uniprot_function("Already a string.")
    assert out["function"] == "Already a string."
