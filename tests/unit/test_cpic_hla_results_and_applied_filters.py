"""CPIC answers for HLA genes, and filters that were accepted but not applied."""

from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.cpic_search_pairs_tool import (
    CPICGetAllelesTool,
    CPICGetRecommendationsTool,
    CPICSearchPairsTool,
)

pytestmark = pytest.mark.unit

GET = "tooluniverse.cpic_search_pairs_tool.requests.get"
DRUGS = [
    {"name": "erythromycin", "guidelineid": None, "drugid": "RxNorm:4053"},
    {"name": "codeine", "guidelineid": 100416, "drugid": "RxNorm:2670"},
    {"name": "tramadol", "guidelineid": 100416, "drugid": "RxNorm:10689"},
    {"name": "abacavir", "guidelineid": 100421, "drugid": "RxNorm:190521"},
    {"name": "warfarin", "guidelineid": 100425, "drugid": "RxNorm:11289"},
    {"name": "gentamicin", "guidelineid": 826283, "drugid": "ATC:D06AX07"},
]


def _abacavir(row_id, result, text):
    # The shape CPIC's /recommendation really has for an HLA gene.
    return {
        "id": row_id,
        "guidelineid": 100421,
        "drugid": "RxNorm:190521",
        "phenotypes": {},
        "activityscore": {},
        "allelestatus": {"HLA-B": f"HLA-B*57:01 {result}"},
        "lookupkey": {"HLA-B": f"*57:01 {result}"},
        "drugrecommendation": text,
    }


def _opioid(row_id, drugid):
    return {
        "id": row_id,
        "guidelineid": 100416,
        "drugid": drugid,
        "phenotypes": {"CYP2D6": "Poor Metabolizer"},
        "lookupkey": {"CYP2D6": "0.0"},
        "drugrecommendation": "Avoid",
    }


ROWS = [
    _opioid(1, "RxNorm:10689"),
    _opioid(2, "RxNorm:2670"),
    _abacavir(3, "negative", "Use abacavir per standard dosing guidelines"),
    _abacavir(4, "positive", "Abacavir is not recommended"),
]


def _cpic(url, params=None, headers=None, timeout=None):
    """The part of CPIC's PostgREST service these tools use."""
    params = params or {}
    if url.endswith("/drug"):
        wanted = params["name"][len("ilike.*") : -1].lower()
        rows = [d for d in DRUGS if wanted in d["name"]]
    else:
        rows = [
            row
            for row in ROWS
            if f"eq.{row['guidelineid']}" == params["guidelineid"]
            and params.get("drugid") in (None, f"eq.{row['drugid']}")
        ]
        rows = rows[params.get("offset") or 0 :][: params.get("limit")]
    answer = MagicMock()
    answer.json.return_value = rows
    answer.headers = {}
    return answer


def _recommend(**arguments):
    with patch(GET, side_effect=_cpic):
        return CPICGetRecommendationsTool({"name": "CPIC_get_recommendations"}).run(
            arguments
        )


def _ids(result):
    return [row["id"] for row in result["data"]["recommendations"]]


@pytest.mark.parametrize(
    "arguments, expected",
    [
        ({"gene": "HLA-B"}, [3, 4]),
        ({"gene": "hla-b", "phenotype": "HLA-B*57:01 positive"}, [4]),
        ({"phenotype": "*57:01 positive"}, [4]),
    ],
)
def test_hla_results_can_be_filtered(arguments, expected):
    assert _ids(_recommend(drug="abacavir", **arguments)) == expected


def test_an_unknown_hla_result_lists_the_real_ones():
    note = _recommend(drug="abacavir", gene="HLA-B", phenotype="carrier")["data"][
        "note"
    ]
    assert "HLA-B*57:01 positive" in note


def test_a_gene_outside_the_guideline_names_the_genes_inside():
    note = _recommend(drug="abacavir", gene="CYP2D6")["data"]["note"]
    assert "HLA-B" in note


def test_a_drug_given_with_a_guideline_narrows_it():
    # Row 1 is tramadol: it used to be the first answer for codeine.
    assert _ids(_recommend(guideline_id=100416, drug="codeine")) == [2]


def test_a_drug_from_another_guideline_is_an_error():
    result = _recommend(guideline_id=100416, drug="abacavir")
    assert result["status"] == "error"
    assert "100421" in result["error"]


def test_a_drug_without_a_guideline_is_not_called_unknown():
    result = _recommend(drug="erythromycin")
    assert result["status"] == "error"
    assert "no dosing guideline" in result["error"]
    assert "generic" not in result["error"]


def test_a_partial_name_skips_drugs_without_a_guideline():
    assert _recommend(drug="cin")["data"]["resolved_drug"] == "gentamicin"


def test_filtering_reads_the_whole_guideline():
    many = [_opioid(n, "RxNorm:2670") for n in range(1074)]
    with patch(f"{__name__}.ROWS", many):
        result = _recommend(guideline_id=100416, gene="CYP2D6", limit=5)
    assert result["data"]["total_count"] == 1074


def _pairs(endpoint):
    return CPICSearchPairsTool(
        {"name": "pairs", "parameter": {}, "fields": {"endpoint": endpoint}}
    )


def test_gene_and_level_match_whatever_their_case():
    tool = _pairs("https://api.cpicpgx.org/v1/pair")
    params = tool._build_params({"gene": "cyp2d6", "cpiclevel": "b/c"})
    assert (params["genesymbol"], params["cpiclevel"]) == ("eq.CYP2D6", "eq.B/C")
    assert tool._build_params({"gene": "c8orf34"})["genesymbol"] == "eq.C8orf34"
    by_path = _pairs("https://api.cpicpgx.org/v1/pair?genesymbol=eq.{genesymbol}")
    assert by_path._build_url({"gene": "cyp2d6"}).endswith("eq.CYP2D6")


def test_pairs_of_a_gene_need_the_gene():
    tool = _pairs("https://api.cpicpgx.org/v1/pair?genesymbol=eq.{genesymbol}")
    result = tool.run({})
    assert result["status"] == "error"
    assert "genesymbol" in result["error"]


def test_no_alleles_says_the_gene_may_be_wrong():
    answer = MagicMock(headers={"Content-Range": "*/0"}, url="u")
    answer.json.return_value = []
    with patch(GET, return_value=answer):
        result = CPICGetAllelesTool({"name": "a"}).run({"genesymbol": "CYP2D66"})
    assert "CPIC_list_pgx_genes" in result["note"]


def test_a_guideline_without_a_table_does_not_deny_its_genes():
    # The warfarin guideline covers CYP2C9 with a dosing algorithm, not rows.
    note = _recommend(drug="warfarin", gene="CYP2C9")["data"]["note"]
    assert "dosing algorithm" in note
    assert "Available phenotype values" not in note
