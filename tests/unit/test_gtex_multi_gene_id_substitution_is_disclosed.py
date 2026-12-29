"""The GTEx endpoints that take several genes say which ids they asked about.

Each GTEx dataset is annotated against one GENCODE release and the API matches
only ids carrying that release's suffix, so the tool re-resolves whatever it is
given: ask gtex_v8 about ``ENSG00000141510.18`` and it queries ``.16``. The
five endpoints that accept a list of genes resolved the list and then dropped
the record of it. Each row they return does carry the resolved ``gencodeId``,
so while there were rows the substitution was at least visible -- but the
answer a version mismatch produces has no rows, and that one carried no gene id
at all.

Measured live on gtex_v8 before the change:
``GTEx_get_single_tissue_eqtls`` with ``ENSG00000141510.18`` in Kidney_Medulla
answered ``status: success, num_eqtls: 0`` with nothing anywhere in it to say
the question had been put as ``.16``. A caller reads that as "TP53 has no eQTL
in kidney medulla", not as "a different annotation version of TP53 does not".

The sibling ``GTEx_get_median_gene_expression`` already reported the pair, and
the three single-gene endpoints were given it in #1542; these five are the rest
of the same set.
"""

from unittest.mock import patch

import pytest

from tooluniverse.gtex_v2_tool import GTExV2Tool

pytestmark = pytest.mark.unit

_ASKED = "ENSG00000141510.18"
_HELD = "ENSG00000141510.16"


class _FakeResponse:
    status_code = 200

    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _empty_get(url, params=None, timeout=None):
    """Resolve to the version gtex_v8 holds, then answer every query with none.

    An empty answer is the one a version mismatch produces, and the one that
    carried no gene id at all.
    """
    if "/reference/gene" in url:
        return _FakeResponse({"data": [{"gencodeId": _HELD}]})
    return _FakeResponse({"data": [], "paging_info": {"totalNumberOfItems": 0}})


def _call(operation, get=_empty_get, **extra):
    tool = GTExV2Tool({"name": "GTEx_v2", "type": "GTExV2Tool"})
    arguments = {"operation": operation, "gencode_id": _ASKED, "dataset_id": "gtex_v8"}
    arguments.update(extra)
    with patch("tooluniverse.gtex_v2_tool.requests.get", get):
        return tool.run(arguments)


def _assert_discloses(answer, where):
    assert answer.get("status") == "success", f"{where}: {answer}"
    query = (answer.get("metadata") or {}).get("query")
    assert query, f"{where} says nothing about the query it ran: {sorted(answer)}"
    assert query.get("gene_ids_requested") == [_ASKED], (
        f"{where} answered about {_HELD} without saying the caller asked "
        f"about {_ASKED}: {query}"
    )
    assert query.get("gene_ids_used") == [_HELD], f"{where}: {query}"
    note = query.get("gene_id_resolution") or ""
    assert _ASKED in note and _HELD in note, f"{where} note: {note!r}"
    assert "GENCODE" in note, f"{where} does not name the release: {note!r}"


@pytest.mark.parametrize(
    "operation, extra",
    [
        ("get_gene_expression", {}),
        ("get_single_tissue_eqtls", {"tissue_site_detail_id": ["Kidney_Medulla"]}),
        ("get_single_tissue_sqtls", {"tissue_site_detail_id": ["Whole_Blood"]}),
        ("get_median_transcript_expression", {}),
        ("get_single_nucleus_expression", {"dataset_id": "gtex_snrnaseq_pilot"}),
    ],
)
def test_an_empty_answer_still_names_the_gene_id_it_asked_about(operation, extra):
    _assert_discloses(_call(operation, **extra), operation)


def test_an_id_that_needed_no_substitution_reports_the_pair_and_no_note():
    """The sentence appears only when something was changed."""
    answer = _call("get_single_tissue_eqtls", gencode_id=[_HELD])
    query = answer["metadata"]["query"]
    assert query["gene_ids_requested"] == [_HELD]
    assert query["gene_ids_used"] == [_HELD]
    assert "gene_id_resolution" not in query


def test_the_sgene_mode_asks_about_no_gene_and_says_so():
    """sgene lists a tissue's genes; there is no gene id to report."""
    answer = _call(
        "get_single_tissue_sqtls",
        result_type="sgene",
        tissue_site_detail_id=["Whole_Blood"],
    )
    query = answer["metadata"]["query"]
    assert query["gene_ids_requested"] == []
    assert query["result_type"] == "sgene"
