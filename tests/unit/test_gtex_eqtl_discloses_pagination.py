"""GTEx_query_eqtl dropped the upstream paging block.

GTEx v2 answers ``paging_info`` ({numberOfPages, page, maxItemsPerPage,
totalNumberOfItems}) next to ``data`` on /association/singleTissueEqtl. The
wrapper returned only the page of eQTLs and no total, so a caller received
5 of TP53's 33 eQTLs with nothing saying 28 more existed -- a page reported
as the whole set. The sibling GTExV2Tool already surfaces paging_info; this
guards that GTEx_query_eqtl discloses the same window.
"""

from unittest.mock import patch

import pytest

from tooluniverse.gtex_tool import GTExEQTLTool

pytestmark = pytest.mark.unit

# A page-one response: 5 rows of 33, 7 pages at size 5 (page is 0-based upstream).
_PAGED = {
    "data": [{"snpId": f"rs{i}", "pValue": 1e-5} for i in range(5)],
    "paging_info": {
        "numberOfPages": 7,
        "page": 0,
        "maxItemsPerPage": 5,
        "totalNumberOfItems": 33,
    },
}

# The final page: 3 rows, page index 6 of 7.
_LAST = {
    "data": [{"snpId": f"rs{i}", "pValue": 1e-5} for i in range(3)],
    "paging_info": {
        "numberOfPages": 7,
        "page": 6,
        "maxItemsPerPage": 5,
        "totalNumberOfItems": 33,
    },
}


def _run(body, arguments):
    tool = GTExEQTLTool({"name": "GTEx_query_eqtl"})
    with (
        patch("tooluniverse.gtex_tool._resolve_gene_id", return_value="ENSG1.1"),
        patch("tooluniverse.gtex_tool._http_get", return_value=body),
    ):
        return tool.run(arguments)


def test_first_page_reports_the_total_and_more_pages():
    data = _run(_PAGED, {"gene_symbol": "TP53", "size": 5, "page": 1})["data"]
    # The dropped total: a caller must be able to tell 5 from 33.
    assert data["total_results"] == 33
    assert data["returned"] == 5
    assert data["total_pages"] == 7
    assert data["page"] == 1  # surfaced 1-based, matching the input param
    assert data["items_per_page"] == 5
    assert data["has_more"] is True
    assert data["truncated"] is True
    assert data["next_page"] == 2
    assert data["result_set_complete"] is False
    # Raw upstream block is passed through for parity with GTExV2Tool.
    assert data["paging_info"]["totalNumberOfItems"] == 33


def test_last_page_says_there_is_no_more():
    data = _run(_LAST, {"gene_symbol": "TP53", "size": 5, "page": 7})["data"]
    assert data["total_results"] == 33
    assert data["returned"] == 3
    assert data["has_more"] is False
    assert data["truncated"] is False
    assert data["next_page"] is None
