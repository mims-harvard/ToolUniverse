from unittest.mock import MagicMock, patch

import pytest

from tooluniverse.pharos_tool import PharosTool


def _tool(operation):
    return PharosTool({"name": operation, "fields": {"operation": operation}})


def _response(data):
    response = MagicMock()
    response.raise_for_status.return_value = None
    response.json.return_value = {"data": data}
    return response


def _page(pages, operation, arguments):
    """Run against a list of answers; return the result and the bodies sent."""
    sent = []

    def fake_post(_url, json, **_kwargs):
        sent.append(json)
        return _response(pages[min(len(sent), len(pages)) - 1])

    with patch("tooluniverse.pharos_tool.requests.post", side_effect=fake_post):
        return _tool(operation).run(arguments), sent


def test_targets_are_paged_on_the_field_that_honours_it():
    """Pharos takes top/skip on the inner field and ignores them on the outer."""
    page = {"count": 482, "targets": [{"sym": "CYCS"}, {"sym": "CELF1"}]}
    result, sent = _page(
        [{"targets": page}],
        "get_disease_targets",
        {"disease": "Alzheimer disease", "top": 2, "skip": 100, "tdl": "Tchem"},
    )
    query = " ".join(sent[0]["query"].split())
    assert "facets: $facets}) { count targets(top: $top, skip: $skip)" in query
    assert sent[0]["variables"] == {
        "value": "Alzheimer disease",
        "top": 2,
        "skip": 100,
        "facets": [{"facet": "Target Development Level", "values": ["Tchem"]}],
    }
    assert result["data"]["count"] == 482
    assert result["metadata"]["next_skip"] == 102
    assert "skip=102" in result["data"]["note"]


def test_last_page_has_no_note():
    page = {"count": 4, "targets": [{"sym": "A"}] * 4}
    result, _ = _page([{"targets": page}], "search_targets", {"query": "rare"})
    assert "note" not in result["data"]
    assert result["metadata"]["result_set_complete"] is True


def test_unmatched_disease_lists_the_names_pharos_uses():
    names = [{"name": "Alzheimer disease", "associationCount": 482}]
    result, sent = _page(
        [{"targets": {"count": 0, "targets": []}}, {"diseases": {"diseases": names}}],
        "get_disease_targets",
        {"disease": "alzheimers"},
    )
    assert sent[1]["variables"] == {"term": "alzheimer"}
    assert result["data"]["similar_disease_names"] == names


@pytest.mark.parametrize(
    "operation,arguments,answer",
    [
        ("get_target_expression", {"gene": "DRD2"}, {"target": {"gtex": None}}),
        ("search_targets", {"query": "x"}, {"targets": None}),
        ("get_tdl_summary", {}, {"targets": None}),
        ("get_ligand_targets", {"ligid": "x"}, {"ligand": {"activities": None}}),
        (
            "get_target_ligands",
            {"gene": "DRD2"},
            {"target": {"ligands": None, "ligandCounts": None}},
        ),
    ],
)
def test_a_section_pharos_left_out_is_not_an_empty_result(operation, arguments, answer):
    """Measured: after 30 s Pharos sent gtex null, reported as 0 tissues."""
    result, _ = _page([answer], operation, arguments)
    assert result["status"] == "error"
    assert "not an empty result" in result["error"]


def test_an_answer_pharos_cached_with_a_hole_is_asked_past_the_cache():
    """Measured: "target: null" for DRD2 as long as the query text was the same."""
    rows = {"target": {"sym": "DRD2", "gtex": [{"tissue": "Pituitary", "tpm": 89.7}]}}
    result, sent = _page(
        [{"target": None}, {"target": {"sym": "DRD2"}}, rows],
        "get_target_expression",
        {"gene": "DRD2"},
    )
    assert result["data"]["count"] == 1
    assert sent[2]["query"] != sent[0]["query"]
    assert sent[2]["query"].startswith(sent[0]["query"])


def test_a_known_target_without_an_answer_is_not_called_unknown():
    result, _ = _page(
        [{"target": None}, {"target": {"sym": "DRD2"}}, {"target": None}],
        "get_target_ligands",
        {"gene": "DRD2"},
    )
    assert result["status"] == "error"
    assert "not an empty result" in result["error"]


def test_an_unknown_target_is_still_not_found():
    result, sent = _page([{"target": None}], "get_target", {"gene": "NOTAGENE"})
    assert result["status"] == "success" and result["data"] is None
    assert len(sent) == 2


def test_a_partial_target_survives_a_failed_second_try():
    partial = {"sym": "DRD2", "diseaseCounts": None, "ligands": [], "diseases": []}
    result, _ = _page([{"target": partial}], "get_target", {"gene": "DRD2"})
    assert result["data"]["sym"] == "DRD2"
    assert result["data"]["disease_count"] is None
    assert "diseaseCounts" in result["data"]["missing_sections"]


@pytest.mark.parametrize(
    "disease,term",
    [
        ("Crohn's disease", "Crohn"),
        ("Parkinson\u2019s disease", "Parkinson"),
        ("lung cancer", "lung"),
        ("cancer", "cancer"),
    ],
)
def test_similar_names_are_searched_by_the_telling_word(disease, term):
    """Crohn's disease was searched as "disease": every disease matched."""
    _, sent = _page(
        [{"targets": {"count": 0, "targets": []}}, {"diseases": {"diseases": []}}],
        "get_disease_targets",
        {"disease": disease},
    )
    assert sent[1]["variables"] == {"term": term}


def test_a_target_with_no_expression_rows_stays_empty():
    result, _ = _page(
        [{"target": {"sym": "X", "gtex": []}}], "get_target_expression", {"gene": "X"}
    )
    assert result["data"]["count"] == 0


def test_target_ligands_uses_native_skip_and_ligand_count_as_exact_total():
    captured = {}

    def fake_post(_url, json, **_kwargs):
        captured["query"] = json["query"]
        captured.update(json["variables"])
        return _response(
            {
                "target": {
                    "sym": "DRD2",
                    "ligandCounts": [
                        {"name": "ligand", "value": 3210},
                        {"name": "drug", "value": 81},
                    ],
                    "ligands": [{"name": "A"}, {"name": "B"}],
                }
            }
        )

    with patch("tooluniverse.pharos_tool.requests.post", side_effect=fake_post):
        result = _tool("get_target_ligands").run({"gene": "DRD2", "top": 2, "skip": 2})

    assert "ligands(top: $top, skip: $skip)" in captured["query"]
    assert captured["skip"] == 2
    assert result["metadata"]["total_results"] == 3210
    assert result["metadata"]["next_skip"] == 4


def test_invalid_pharos_pages_fail_before_network():
    with patch("tooluniverse.pharos_tool.requests.post") as post:
        assert (
            _tool("search_targets").run({"query": "x", "top": True})["status"]
            == "error"
        )
        assert (
            _tool("get_disease_targets").run({"disease": "x", "top": 101})["status"]
            == "error"
        )
        assert (
            _tool("get_target_ligands").run({"gene": "DRD2", "top": 51})["status"]
            == "error"
        )
    post.assert_not_called()
