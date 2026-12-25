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
        return _response(pages[len(sent) - 1])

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
