"""NIAGADS Alzheimer's genetics tools.

Payloads are trimmed from live answers recorded on 2026-12-27.
"""

import copy
import json
from pathlib import Path
from unittest.mock import patch

import jsonschema
import pytest
import requests

from tooluniverse.niagads_tool import MAX_TRACKS, MAX_UPSTREAM_PAGES, NIAGADSTool

pytestmark = pytest.mark.unit

CONFIG_PATH = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "tooluniverse"
    / "data"
    / "niagads_tools.json"
)
CONFIGS = {tool["name"]: tool for tool in json.loads(CONFIG_PATH.read_text("utf-8"))}

AD = {"disease": [{"curie": "DOID:10652", "term": "Alzheimer's disease"}]}
RESILIENCE = {
    "derived_phenotype": [
        {"curie": "NIAGADS:0000002", "term": "residual cognitive resilience"}
    ]
}


def _association(track, position, neg_log10, traits=AD):
    return {
        "variant": f"19:{position}:T:C",
        "chromosome": "19",
        "position": position,
        "ref": "T",
        "alt": "C",
        "neg_log10_pvalue": neg_log10,
        "pvalue": f"1e-{neg_log10}",
        "effect_direction": "+",
        "test_allele": "C",
        "traits": traits,
        "track": track,
    }


# NIAGADS orders by track and then position, not by significance.
ASSOCIATIONS = [
    _association("NG00166_A", 100, 3.4),
    _association("NG00166_A", 200, 169.7),
    _association("NG00166_A", 300, 5.0),
    _association("NG00161_B", 150, 61.2, RESILIENCE),
]

VARIANT = {
    "id": "19:44908684:T:C",
    "ref_snp_id": "rs429358",
    "chromosome": "19",
    "position": 44908684,
    "most_severe_consequence": {"consequence_terms": ["missense variant"]},
    "functional_annotation": {
        "predictor_scores": {"cadd_phred": 16.6},
        "predicted_consequences": {
            "transcript_consequences": [{"impact": "MODERATE"}, {"impact": "LOW"}],
            "regulatory_consequences": None,
        },
    },
}


def _response(body, status=200, headers=None):
    response = requests.Response()
    response.status_code = status
    response._content = (body if isinstance(body, str) else json.dumps(body)).encode()
    response.headers.update(headers or {})
    return response


def _page(data, page=1, total_pages=1, total=None):
    return _response(
        {
            "pagination": {
                "page": page,
                "total_pages": total_pages,
                "total_records": len(data) if total is None else total,
            },
            "data": data,
        }
    )


APOE = {"id": "ENSG00000130203", "gene_symbol": "APOE"}


def _answers(associations, records):
    """Answer an association request and a record request differently."""

    def answer(_method, url, **_kwargs):
        return _page(associations if url.endswith("/associations") else records)

    return answer


def _http_500(*_args, **_kwargs):
    return _response({"detail": "Unexpected Error: [SQL: SELECT ...]"}, 500)


@pytest.fixture
def request_mock():
    with (
        patch("tooluniverse.http_utils.time.sleep"),
        patch("tooluniverse.niagads_tool.requests.request") as mock,
    ):
        yield mock


def _run(name, **arguments):
    result = NIAGADSTool(copy.deepcopy(CONFIGS[name])).run(arguments)
    if result["status"] == "success":
        jsonschema.validate(result["data"], CONFIGS[name]["return_schema"])
    return result


def _url(mock):
    return mock.call_args.args[1]


def test_gene_record(request_mock):
    request_mock.return_value = _page([{"id": "ENSG00000130203"}])

    result = _run("NIAGADS_get_gene", gene=" ENSG00000130203.14 ")

    assert result["data"] == {"id": "ENSG00000130203"}
    assert result["metadata"]["genome_build"] == "GRCh38"
    assert "Cite NIAGADS" in result["metadata"]["citation"]
    assert _url(request_mock).endswith("/api/record/gene/ENSG00000130203")


@pytest.mark.parametrize(
    "given",
    ["19:44908684:T:C", "chr19:44908684:t:c", "19-44908684-T-C", "CHR19-44908684-T-C"],
)
def test_positional_variants_reach_the_api_in_its_own_spelling(request_mock, given):
    request_mock.return_value = _page([copy.deepcopy(VARIANT)])

    assert _run("NIAGADS_get_variant", variant=given)["status"] == "success"
    assert _url(request_mock).endswith("/record/variant/19:44908684:T:C")


def test_variant_reports_the_consequences_it_leaves_out(request_mock):
    request_mock.return_value = _page([copy.deepcopy(VARIANT)])

    result = _run("NIAGADS_get_variant", variant="RS429358")

    assert _url(request_mock).endswith("/record/variant/rs429358")
    annotation = result["data"]["variants"][0]["functional_annotation"]
    assert annotation == {"predictor_scores": {"cadd_phred": 16.6}}
    assert result["metadata"]["omitted_consequences"] == {"transcript_consequences": 2}


def test_variant_can_return_every_consequence(request_mock):
    request_mock.return_value = _page([copy.deepcopy(VARIANT)])

    result = _run(
        "NIAGADS_get_variant", variant="rs429358", include_all_consequences=True
    )

    assert result["data"] == {"variants": [VARIANT], "count": 1}
    assert result["metadata"]["omitted_consequences"] == {}


@pytest.mark.parametrize(
    "name, arguments",
    [
        ("NIAGADS_get_gene", {"gene": "APOE"}),
        # A well-formed variant that is not held answers 200 with no rows, and
        # so do the associations of any unknown gene or variant.
        ("NIAGADS_get_variant", {"variant": "2:127135234:C:CA"}),
        ("NIAGADS_get_gene_associations", {"gene": "ENSG00000999999"}),
        ("NIAGADS_get_variant_associations", {"variant": "2:127135234:C:CA"}),
    ],
)
def test_no_record_is_an_error(request_mock, name, arguments):
    request_mock.return_value = _page([])

    result = _run(name, **arguments)

    assert result["status"] == "error"
    assert "has no" in result["error"]


def test_every_allele_of_an_rsid_is_returned(request_mock):
    # rs328: C>G is the LPL S447X variant, and NIAGADS lists C>A first.
    alleles = [
        {"id": f"8:19962213:C:{alt}", "ref_snp_id": "rs328", "alt": alt}
        for alt in ("A", "G")
    ]
    request_mock.return_value = _page(alleles)

    data = _run("NIAGADS_get_variant", variant="rs328")["data"]

    assert data == {"variants": alleles, "count": 2}


CAP1 = [
    {"id": "ENSG00000052344", "gene_symbol": "PRSS8"},
    {"id": "ENSG00000131236", "gene_symbol": "CAP1"},
]


def test_an_official_symbol_wins_over_an_alias(request_mock):
    request_mock.side_effect = _answers(ASSOCIATIONS, CAP1)

    assert _run("NIAGADS_get_gene", gene="cap1")["data"] == CAP1[1]
    query = _run("NIAGADS_get_gene_associations", gene="CAP1")["data"]["query"]
    assert query == {"gene": "ENSG00000131236", "flank": 0, "gene_symbol": "CAP1"}
    assert "/record/gene/ENSG00000131236/associations" in _url(request_mock)


@pytest.mark.parametrize("name", ["NIAGADS_get_gene", "NIAGADS_get_gene_associations"])
def test_an_alias_of_several_genes_is_not_guessed(request_mock, name):
    request_mock.side_effect = _answers(ASSOCIATIONS, CAP1)

    error = _run(name, gene="P40")["error"]

    assert "2 genes: PRSS8 (ENSG00000052344), CAP1 (ENSG00000131236)" in error


@pytest.mark.parametrize(
    "name", ["NIAGADS_get_variant", "NIAGADS_get_variant_associations"]
)
def test_a_position_on_x_is_pointed_to_what_works(request_mock, name):
    request_mock.side_effect = _http_500

    error = _run(name, variant="chrX:147303051:A:G")["error"]

    assert "even ones it holds" in error
    assert "'X:147303051-147303051'" in error


def test_associations_are_ranked_before_they_are_cut(request_mock):
    request_mock.side_effect = _answers(ASSOCIATIONS, [APOE])

    result = _run("NIAGADS_get_gene_associations", gene="APOE", flank=500, limit=2)
    data = result["data"]

    assert [r["neg_log10_pvalue"] for r in data["associations"]] == [169.7, 61.2]
    assert data["query"] == {
        "gene": "ENSG00000130203",
        "flank": 500,
        "gene_symbol": "APOE",
    }
    assert (data["total_count"], data["returned_count"]) == (4, 2)
    assert (data["has_more"], data["next_offset"]) == (True, 2)
    # Counted over every match, including the ones not returned.
    assert data["tracks"] == [
        {"track": "NG00166_A", "num_associations": 3, "traits": AD},
        {"track": "NG00161_B", "num_associations": 1, "traits": RESILIENCE},
    ]
    assert all("traits" not in row for row in data["associations"])
    assert "p <= 0.001" in result["metadata"]["note"]
    assert "incomplete" not in result["metadata"]
    assert request_mock.call_args.kwargs["params"] == {"flank": 500, "page": 1}


def test_the_last_page_of_associations(request_mock):
    request_mock.return_value = _page(ASSOCIATIONS)

    data = _run(
        "NIAGADS_get_variant_associations", variant="rs429358", limit=2, offset=2
    )["data"]

    assert [r["neg_log10_pvalue"] for r in data["associations"]] == [5.0, 3.4]
    assert (data["has_more"], data["next_offset"]) == (False, None)


@pytest.mark.parametrize(
    "name, arguments, record",
    [
        ("NIAGADS_get_gene_associations", {"gene": "OR4F5"}, {"id": "ENSG00000186092"}),
        ("NIAGADS_get_variant_associations", {"variant": "rs429358"}, VARIANT),
    ],
)
def test_no_associations_is_a_success_that_says_what_it_means(
    request_mock, name, arguments, record
):
    request_mock.side_effect = _answers([], [record])

    result = _run(name, **arguments)

    assert result["data"]["associations"] == result["data"]["tracks"] == []
    assert result["data"]["total_count"] == 0
    assert "may have been tested" in result["metadata"]["note"]
    assert "few studies" in result["metadata"]["note"]


def test_ranking_covers_every_upstream_page(request_mock):
    request_mock.side_effect = [
        _page(ASSOCIATIONS[:1], 1, 2, total=4),
        _page(ASSOCIATIONS[1:], 2, 2, total=4),
    ]

    result = _run("NIAGADS_get_region_associations", region="chr19:100-400", limit=1)

    assert result["data"]["associations"][0]["neg_log10_pvalue"] == 169.7
    assert "incomplete" not in result["metadata"]
    assert _url(request_mock).endswith("/record/region/19:100-400/associations")


def test_a_result_too_large_to_rank_in_full_says_so(request_mock):
    request_mock.side_effect = lambda *_, **kwargs: _page(
        ASSOCIATIONS[:1], kwargs["params"]["page"], 9, total=9
    )

    result = _run("NIAGADS_get_region_associations", region="19:100-400")

    assert request_mock.call_count == MAX_UPSTREAM_PAGES
    assert f"first {MAX_UPSTREAM_PAGES} of 9" in result["metadata"]["incomplete"]


def test_region_spelling_is_normalized(request_mock):
    request_mock.return_value = _page([])

    _run("NIAGADS_get_region_associations", region="chrmt:1,000-2,000")

    assert "/record/region/M:1000-2000/" in _url(request_mock)


def test_the_widest_region_the_api_accepts(request_mock):
    request_mock.return_value = _page([])

    assert _run("NIAGADS_get_region_associations", region="1:1-99999")["status"] == (
        "success"
    )


def test_tracks_report_what_was_not_found(request_mock):
    request_mock.return_value = _response(
        {"data": {"NG_B": [{"id": "NG_B"}], "NG_A": [{"id": "NG_A"}], "NOPE": []}}
    )

    data = _run("NIAGADS_get_tracks", track_ids=["NG_A", "NOPE", "NG_B", "NG_A"])[
        "data"
    ]

    assert [track["id"] for track in data["tracks"]] == ["NG_A", "NG_B"]
    assert data["not_found"] == ["NOPE"]
    assert request_mock.call_args.kwargs["params"] == {"ids": "NG_A,NOPE,NG_B"}


def test_only_unknown_tracks_is_an_error(request_mock):
    request_mock.return_value = _response({"data": {"NOPE": []}})

    assert "NOPE" in _run("NIAGADS_get_tracks", track_ids="NOPE")["error"]


@pytest.mark.parametrize(
    "name, arguments, message",
    [
        ("NIAGADS_get_gene", {}, "'gene' is required"),
        ("NIAGADS_get_gene", {"gene": "348"}, "Entrez"),
        ("NIAGADS_get_gene", {"gene": "../track"}, "not a gene symbol"),
        ("NIAGADS_get_variant", {"variant": "APOE"}, "not a supported variant"),
        # Structural variant lookups time out upstream, so they are not offered.
        ("NIAGADS_get_variant", {"variant": "DUP_CHR1_4AE4CDB8"}, "not a supported"),
        ("NIAGADS_get_region_associations", {"region": "APOE"}, "not a region"),
        ("NIAGADS_get_region_associations", {"region": "chr99:1-100"}, "not a region"),
        ("NIAGADS_get_region_associations", {"region": "19:200-100"}, "start <= end"),
        ("NIAGADS_get_region_associations", {"region": "1:1-100000"}, "100,000 bp"),
        ("NIAGADS_get_gene_associations", {"gene": "APOE", "flank": -1}, "between 0"),
        ("NIAGADS_get_gene_associations", {"gene": "APOE", "limit": "x"}, "integer"),
        ("NIAGADS_get_gene_associations", {"gene": "APOE", "offset": -1}, "at least 0"),
        ("NIAGADS_get_tracks", {}, "'track_ids' is required"),
        ("NIAGADS_get_tracks", {"track_ids": ["a/b"]}, "Not track IDs"),
        (
            "NIAGADS_get_tracks",
            {"track_ids": [f"T{i}" for i in range(MAX_TRACKS + 1)]},
            "at most",
        ),
    ],
)
def test_bad_arguments_are_explained_without_a_request(
    request_mock, name, arguments, message
):
    result = _run(name, **arguments)

    assert result["status"] == "error"
    assert message in result["error"]
    request_mock.assert_not_called()


@pytest.mark.parametrize(
    "response, attempts, message",
    [
        (_response({"detail": "Gene not found"}, 404), 1, "no record"),
        (_response("", 429, {"Retry-After": "7"}), 2, "Retry after 7s"),
        (_response("<html>Proxy Error</html>", 502), 1, "HTTP 502"),
    ],
)
def test_http_failures(request_mock, response, attempts, message):
    request_mock.return_value = response

    result = _run("NIAGADS_get_gene", gene="APOE")

    assert result["status"] == "error"
    assert message in result["error"]
    assert request_mock.call_count == attempts


def test_http_500_is_neither_retried_quoted_nor_read_as_absence(request_mock):
    # What NIAGADS answers for an rsID it does not hold.
    request_mock.side_effect = _http_500

    error = _run("NIAGADS_get_variant_associations", variant="rs99999999999")["error"]

    assert "unknown rsIDs" in error
    assert "do not read this as evidence" in error
    assert "SQL" not in error
    assert request_mock.call_count == 1


@pytest.mark.parametrize(
    "exception, message",
    [
        (
            requests.exceptions.ReadTimeout(),
            "did not answer within 65s (after 2 attempts",
        ),
        (requests.exceptions.ConnectionError(), "Could not connect"),
        (requests.exceptions.TooManyRedirects(), "TooManyRedirects"),
    ],
)
def test_connection_failures(request_mock, exception, message):
    request_mock.side_effect = exception

    assert message in _run("NIAGADS_get_gene", gene="APOE")["error"]


@pytest.mark.parametrize("body", ["not json", {"unexpected": True}])
def test_an_unexpected_body_is_an_error(request_mock, body):
    request_mock.return_value = _response(body)

    result = _run("NIAGADS_get_gene_associations", gene="APOE")

    assert "unexpected format" in result["error"]


def test_an_unknown_operation_is_an_error():
    assert "Unknown operation" in NIAGADSTool({"name": "x"}).run({})["error"]
