"""MaveDB: search totals, residue filters and the effect matrix."""

from unittest.mock import MagicMock

import pytest

from tooluniverse.mavedb_tool import MaveDBTool, _check_numbering

pytestmark = pytest.mark.unit

SEQUENCE = "MKTAYIAKQRQISFVKSHFSRQLEERLGLIEVQ"


def _tool(operation, **session):
    tool = MaveDBTool(
        {"name": "t", "parameter": {}, "fields": {"operation": operation}}
    )
    tool.session = MagicMock(**session)
    return tool


def _csv_tool(operation, csv_text):
    def get(url, **_):
        text = f">P\n{SEQUENCE}\n" if "uniprot" in url else csv_text
        return MagicMock(status_code=200, text=text)

    return _tool(operation, get=get)


def test_search_pages_past_one_hundred_and_reports_the_real_total():
    def post(url, json, timeout):
        assert json["limit"] <= 100
        urns = range(json["offset"], min(json["offset"] + json["limit"], 1450))
        body = {"scoreSets": [{"urn": f"u{i}"} for i in urns], "numScoreSets": 1450}
        return MagicMock(status_code=200, json=lambda: body)

    result = _tool("search", post=post).run({"query": "human", "limit": 150})
    assert [r["urn"] for r in result["data"]] == [f"u{i}" for i in range(150)]
    assert result["metadata"]["total_results"] == 1450
    assert result["metadata"]["next_offset"] == 150


def test_a_page_past_the_end_reports_the_real_total():
    """An empty page says nothing about the total; asking from 0 does."""
    asked = []

    def post(url, json, timeout):
        asked.append(json)
        if json["offset"] == 0:
            body = {"scoreSets": [{"urn": "u0"}], "numScoreSets": 62}
        else:
            # What the service really answers past the end: the offset.
            body = {"scoreSets": [], "numScoreSets": json["offset"]}
        return MagicMock(status_code=200, json=lambda: body)

    result = _tool("search", post=post).run({"query": "BRCA1", "offset": 500})
    assert result["data"] == []
    assert result["metadata"]["total_results"] == 62
    assert [a["offset"] for a in asked] == [500, 0]


def test_experiment_search_returns_a_page_and_the_total():
    body = [{"urn": f"urn:{i}"} for i in range(759)] + [{"urn": "tmp:x"}]
    post = MagicMock(return_value=MagicMock(status_code=200, json=lambda: body))
    data = _tool("search_experiments", post=post).run({"query": "human"})["data"]
    assert data["total_experiments"] == 759
    assert (len(data["experiments"]), data["next_offset"]) == (20, 20)


CSV = (
    "accession,hgvs_nt,hgvs_splice,hgvs_pro,score,SE\n"
    "a,NA,NA,p.Lys2Arg,1.0,0.1\n"
    "b,NA,NA,p.Lys2Glu,NA,0.2\n"
    "c,NA,NA,p.Thr3Ala,2.0,0.3\n"
    "d,NA,NA,p.Thr3Ala,4.0,0.3\n"
    "e,NA,NA,p.Ser20Ala,5.0,0.3\n"
)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Lys2", 2),
        ("K2", 2),
        ("K2R", 1),
        ("p.K2R", 1),
        ("p.(k2r)", 1),
        ("k2r", 1),
        ("p.Lys2Arg", 1),
        ("Ser2", 0),
        ("arg", 1),
    ],
)
def test_residue_filter(text, expected):
    tool = _csv_tool("get_variant_scores", CSV)
    assert tool.run({"urn": "u", "hgvs_pro": text})["data"]["returned"] == expected


def test_matrix_uses_one_column_and_averages_repeats():
    data = _csv_tool("get_effect_matrix", CSV).run({"urn": "u"})["data"]
    row = {aa: data["matrix"][i] for i, aa in enumerate(data["amino_acid_order"])}
    at = {pos: i for i, pos in enumerate(data["positions"])}
    assert row["R"][at[2]] == 1.0
    assert row["E"][at[2]] is None  # no score; its SE of 0.2 is not a score
    assert row["A"][at[3]] == 3.0
    assert (data["n_without_score"], data["n_cells_averaged"]) == (1, 1)


def test_unknown_score_field_is_an_error():
    result = _csv_tool("get_effect_matrix", CSV).run({"urn": "u", "score_field": "ddG"})
    assert result["status"] == "error"
    assert "score, SE" in result["error"]


def test_numbering_offset_needs_most_residues_to_agree():
    shifted = {i + 1: aa for i, aa in enumerate(SEQUENCE[4:])}
    assert _check_numbering(shifted, SEQUENCE, "P")[0] == 4
    as_is = {i + 1: aa for i, aa in enumerate(SEQUENCE)}
    assert _check_numbering(as_is, SEQUENCE, "P")[0] == 0
    other = {i + 1: aa for i, aa in enumerate("GGWWPPCCNNDDGGWWPPCC")}
    offset, check = _check_numbering(other, SEQUENCE, "P")
    assert offset is None
    assert "do not line up" in check["warning"]
