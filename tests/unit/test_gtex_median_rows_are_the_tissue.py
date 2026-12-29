"""A GTEx median-expression row is a tissue, not a restatement of the query.

Measured on origin/main with ``{"operation": "get_median_gene_expression",
"gencode_id": "TP53"}``: 54 rows of 7 fields, and four of the seven --
``datasetId``, ``gencodeId``, ``geneSymbol``, ``unit`` -- were the same in
every row. They were 4,752 of the 10,346 characters of rows, 46% of the answer
spent saying "gtex_v8", "ENSG00000141510.16", "TP53", "TPM" 54 times. There was
no envelope for them to live in: the answer carried only ``status``, ``data``,
``paging_info`` and ``num_results``.

They now live in ``metadata``. ``metadata.query`` always records which
versioned GENCODE id the caller's gene identifier resolved to -- the answer is
the only place that says ``TP53`` means ``ENSG00000141510.16`` in gtex_v8 --
and ``metadata.same_in_every_row`` holds the fields that left the rows. A query
whose rows disagree, such as one over two genes, keeps them on the rows.

The HTTP layer is mocked the way ``test_gtex_page_size_is_applied.py`` mocks
it: ``requests.get`` and the gene resolver. No network.
"""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.gtex_v2_tool import GTExV2Tool

pytestmark = pytest.mark.unit


def _row(tissue, ontology, median, gencode="ENSG00000141510.16", symbol="TP53"):
    """Shape mirrors /expression/clusteredMedianGeneExpression exactly."""
    return {
        "median": median,
        "tissueSiteDetailId": tissue,
        "ontologyId": ontology,
        "datasetId": "gtex_v8",
        "gencodeId": gencode,
        "geneSymbol": symbol,
        "unit": "TPM",
    }


TP53_ROWS = [
    _row("Adipose_Subcutaneous", "UBERON:0002190", 22.459),
    _row("Liver", "UBERON:0001114", 9.142),
    _row("Brain_Cortex", "UBERON:0001870", 17.03),
]


def _median(rows, arguments=None):
    response = MagicMock(status_code=200)
    response.json.return_value = {"clusters": {}, "medianGeneExpression": rows}
    tool = GTExV2Tool(
        {
            "name": "GTEx_get_median_gene_expression",
            "fields": {"operation": "get_median_gene_expression"},
        }
    )
    with (
        patch(
            "tooluniverse.gtex_v2_tool._resolve_gencode_id",
            side_effect=lambda gene, dataset: (
                # As the service does: strip the caller's version suffix and
                # answer with the one this dataset is annotated against.
                "ENSG00000141510.16"
                if gene.split(".")[0] in ("TP53", "ENSG00000141510")
                else gene
            ),
        ),
        patch("tooluniverse.gtex_v2_tool.requests.get", return_value=response),
    ):
        return tool.run(
            {
                "operation": "get_median_gene_expression",
                **(arguments or {"gencode_id": "TP53"}),
            }
        )


def test_the_rows_drop_only_what_every_call_fixes():
    """datasetId and unit go; the gene stays, however few genes were asked for.

    One call asks about one dataset and reports one unit, so those two are the
    same on every answer this tool gives -- a shape a caller can read off the
    schema. The gene is different: it is constant only when a single gene was
    asked for, and an agent holding one answer cannot see the arguments, so
    lifting it would hide which shape it got.
    """
    result = _median(TP53_ROWS)

    assert result["data"] == [
        {
            "median": 22.459,
            "tissueSiteDetailId": "Adipose_Subcutaneous",
            "ontologyId": "UBERON:0002190",
            "gencodeId": "ENSG00000141510.16",
            "geneSymbol": "TP53",
        },
        {
            "median": 9.142,
            "tissueSiteDetailId": "Liver",
            "ontologyId": "UBERON:0001114",
            "gencodeId": "ENSG00000141510.16",
            "geneSymbol": "TP53",
        },
        {
            "median": 17.03,
            "tissueSiteDetailId": "Brain_Cortex",
            "ontologyId": "UBERON:0001870",
            "gencodeId": "ENSG00000141510.16",
            "geneSymbol": "TP53",
        },
    ]


def test_what_left_the_rows_is_still_in_the_envelope():
    result = _median(TP53_ROWS)

    assert result["metadata"]["request_fixed_fields"] == {
        "datasetId": "gtex_v8",
        "unit": "TPM",
    }
    # Without `unit` a median is a bare number.
    assert result["metadata"]["request_fixed_fields"]["unit"] == "TPM"


def test_the_resolved_gencode_id_is_recorded_whatever_the_rows_say():
    # The caller asked with the symbol TP53; only this answer says which
    # versioned id gtex_v8 matched, so it is in the envelope either way.
    result = _median(TP53_ROWS)

    assert result["metadata"]["query"]["gene_ids_used"] == ["ENSG00000141510.16"]
    assert result["metadata"]["query"]["gene_ids_requested"] == ["TP53"]
    assert result["metadata"]["query"]["dataset_id"] == "gtex_v8"


def test_the_answer_says_which_fields_it_reported_once():
    note = _median(TP53_ROWS)["metadata"]["fields_reported_once"]

    for field in ("datasetId", "unit"):
        assert field in note
    assert "gene" in note, "the note says the gene stayed on the row"


def test_the_row_shape_does_not_change_with_the_number_of_genes():
    rows = [
        _row("Liver", "UBERON:0001114", 9.142),
        _row(
            "Liver", "UBERON:0001114", 3.5, gencode="ENSG00000012048.21", symbol="BRCA1"
        ),
    ]
    result = _median(rows, {"gencode_id": ["TP53", "ENSG00000012048.21"]})

    assert [row["geneSymbol"] for row in result["data"]] == ["TP53", "BRCA1"]
    assert [row["gencodeId"] for row in result["data"]] == [
        "ENSG00000141510.16",
        "ENSG00000012048.21",
    ]
    lifted = result["metadata"]["request_fixed_fields"]
    assert lifted == {"datasetId": "gtex_v8", "unit": "TPM"}
    # The point of the rule: one gene and two genes give the same row keys.
    one_gene = _median(TP53_ROWS)
    assert set(result["data"][0]) == set(one_gene["data"][0])


def test_paging_info_and_num_results_are_untouched():
    result = _median(TP53_ROWS)

    assert result["num_results"] == 3
    assert result["paging_info"]["totalNumberOfItems"] == 3


def test_a_rewritten_gene_version_is_not_echoed_as_the_callers_own():
    """Asking gtex_v8 for .18 answers about .16 -- and now says so.

    GTEx annotates each dataset against a different GENCODE release, so the
    resolver strips the caller's version suffix and re-resolves it. That is
    right: asking gtex_v8 for ENSG00000141510.18 returns an empty HTTP 200
    that reads as "no data for this gene". What was wrong was the reporting --
    `metadata.query.gencode_ids` held the rewritten value under the caller's
    own "query", telling them they had sent something they had not.
    """
    result = _median(TP53_ROWS, {"gencode_id": "ENSG00000141510.18"})

    query = result["metadata"]["query"]
    assert query["gene_ids_requested"] == ["ENSG00000141510.18"]
    assert query["gene_ids_used"] == ["ENSG00000141510.16"]
    assert "gencode_ids" not in query, "the ambiguous key is gone, not renamed"

    note = query["gene_id_resolution"]
    assert "ENSG00000141510.18 -> ENSG00000141510.16" in note
    assert "GENCODE v26" in note
    assert "HTTP 200" in note, "say why the substitution is better than an empty answer"


def test_an_id_that_needed_no_rewriting_claims_no_substitution():
    """The note is absent when nothing was changed, so it means something."""
    result = _median(TP53_ROWS, {"gencode_id": "ENSG00000141510.16"})

    query = result["metadata"]["query"]
    assert query["gene_ids_requested"] == query["gene_ids_used"]
    assert "gene_id_resolution" not in query
