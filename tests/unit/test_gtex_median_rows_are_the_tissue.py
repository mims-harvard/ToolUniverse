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
                "ENSG00000141510.16" if gene == "TP53" else gene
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


def test_the_rows_are_tissue_median_and_ontology_only():
    result = _median(TP53_ROWS)

    assert result["data"] == [
        {
            "median": 22.459,
            "tissueSiteDetailId": "Adipose_Subcutaneous",
            "ontologyId": "UBERON:0002190",
        },
        {
            "median": 9.142,
            "tissueSiteDetailId": "Liver",
            "ontologyId": "UBERON:0001114",
        },
        {
            "median": 17.03,
            "tissueSiteDetailId": "Brain_Cortex",
            "ontologyId": "UBERON:0001870",
        },
    ]


def test_what_left_the_rows_is_still_in_the_envelope():
    result = _median(TP53_ROWS)

    assert result["metadata"]["same_in_every_row"] == {
        "datasetId": "gtex_v8",
        "gencodeId": "ENSG00000141510.16",
        "geneSymbol": "TP53",
        "unit": "TPM",
    }
    # Without `unit` a median is a bare number.
    assert result["metadata"]["same_in_every_row"]["unit"] == "TPM"


def test_the_resolved_gencode_id_is_recorded_whatever_the_rows_say():
    # The caller asked with the symbol TP53; only this answer says which
    # versioned id gtex_v8 matched, so it is in the envelope either way.
    result = _median(TP53_ROWS)

    assert result["metadata"]["query"]["gencode_ids"] == ["ENSG00000141510.16"]
    assert result["metadata"]["query"]["dataset_id"] == "gtex_v8"


def test_the_answer_says_which_fields_it_reported_once():
    note = _median(TP53_ROWS)["metadata"]["fields_reported_once"]

    for field in ("datasetId", "gencodeId", "geneSymbol", "unit"):
        assert field in note
    assert "same_in_every_row" in note or "reported here once" in note


def test_a_two_gene_query_keeps_the_gene_on_every_row():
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
    lifted = result["metadata"].get("same_in_every_row", {})
    assert "gencodeId" not in lifted and "geneSymbol" not in lifted
    # The dataset and the unit still agree, so those still move.
    assert lifted == {"datasetId": "gtex_v8", "unit": "TPM"}


def test_paging_info_and_num_results_are_untouched():
    result = _median(TP53_ROWS)

    assert result["num_results"] == 3
    assert result["paging_info"]["totalNumberOfItems"] == 3
