"""DiseaseTargetScoreTool: Open Targets filters and sorts, the tool collects.

One request answers almost every disease. When a datasource has more scores
than one page holds, the rest comes in slices by Ensembl ID, because turning
pages drops targets whose scores are equal. Nothing here touches the live API.
"""

import json
import re
from unittest.mock import Mock

import pytest
import requests
from graphql.language import parse

import tooluniverse.graphql_tool as gqt
from tooluniverse.graphql_tool import DiseaseTargetScoreTool

pytestmark = pytest.mark.unit

# Recorded from Open Targets 26.09 for MONDO_0011996 / eva; of each row's other
# datasources only the first is kept.
EVA_CML = {
    "data": {
        "disease": {
            "id": "MONDO_0011996",
            "name": "chronic myeloid leukemia",
            "all": {"count": 4461},
            "scored": {
                "count": 4,
                "rows": [
                    {
                        "target": {"approvedSymbol": symbol, "id": target_id},
                        "datasourceScores": [
                            {"id": other, "score": other_score},
                            {"id": "eva", "score": score},
                        ],
                    }
                    for symbol, target_id, other, other_score, score in [
                        (
                            "ABL1",
                            "ENSG00000097007",
                            "europepmc",
                            0.9956248874851469,
                            0.8634395684036567,
                        ),
                        (
                            "BCR",
                            "ENSG00000186716",
                            "clinical_precedence",
                            0.9943131123265906,
                            0.2774325968833834,
                        ),
                        (
                            "TET2",
                            "ENSG00000168769",
                            "gene_burden",
                            0.8289057835393051,
                            0.2279740491043579,
                        ),
                        (
                            "ASXL1",
                            "ENSG00000171456",
                            "cancer_gene_census",
                            0.7219178221638001,
                            0.2279740491043579,
                        ),
                    ]
                ],
            },
        }
    }
}


def run_tool(datasource="eva", **arguments):
    tool = DiseaseTargetScoreTool(
        {
            "name": "disease_target_score",
            "type": "DiseaseTargetScoreTool",
            "query_schema": "query { disease { id } }",
            "parameter": {"type": "object", "properties": {}},
            "datasource_id": datasource,
        }
    )
    return tool.run({"efoId": "MONDO_0011996", **arguments})


def reply(payload):
    return Mock(ok=True, json=lambda: json.loads(json.dumps(payload)))


class FakeOpenTargets:
    """Answers ``requests.post`` from {target id: {datasource: score}}.

    Like the real API it cuts every page at ``size``. ``fail_from`` makes that
    request (counted from 1) and all later ones fail with ``failure``.
    """

    def __init__(self, targets, fail_from=None, failure=None):
        self.targets = targets
        self.fail_from = fail_from
        self.failure = failure
        self.sent = []

    def __call__(self, url, json, timeout):
        parse(json["query"])
        self.sent.append(json)
        if self.fail_from and len(self.sent) >= self.fail_from:
            if isinstance(self.failure, Exception):
                raise self.failure
            return reply(self.failure)
        variables = json["variables"]
        disease = {}
        if re.search(r"\bname\b", json["query"]):
            disease = {"id": "MONDO_0011996", "name": "test disease"}
        for alias, options in re.findall(
            r"(?:(\w+): )?associatedTargets\(((?:[^()])*)\)", json["query"]
        ):
            disease[alias or "associatedTargets"] = self.page(options, variables)
        return reply({"data": {"disease": disease}})

    def page(self, options, variables):
        found = dict(self.targets)
        if "datasources:" in options:
            wanted = variables["datasources"][0]["id"]
            _, direction = variables["order"].split()
            found = dict(
                sorted(
                    ((t, s) for t, s in found.items() if wanted in s),
                    key=lambda item: item[1][wanted],
                    reverse=direction == "desc",
                )
            )
        if prefix := re.search(r'BFilter: "(\w+)"', options):
            found = {t: s for t, s in found.items() if t.startswith(prefix[1])}
        size = variables["size"] if "$size" in options else 1
        return {
            "count": len(found),
            "rows": [
                {
                    "target": {"approvedSymbol": f"SYM{t[-3:]}", "id": t},
                    "datasourceScores": [
                        {"id": ds, "score": score} for ds, score in scores.items()
                    ],
                }
                for t, scores in list(found.items())[:size]
            ],
        }


@pytest.fixture
def serve(monkeypatch):
    def _serve(targets, **options):
        server = FakeOpenTargets(targets, **options)
        monkeypatch.setattr(gqt.requests, "post", server)
        monkeypatch.setattr(gqt, "_OT_MAX_PAGE_SIZE", 3)
        return server

    return _serve


def ensembl(number):
    return f"ENSG{number:011d}"


# Nine targets in four slices; the middle scores are all equal.
NINE = {
    ensembl(number): {"eva": score}
    for number, score in [
        (1001, 0.9),
        (1002, 0.8),
        (100001, 0.5),
        (100002, 0.5),
        (110001, 0.5),
        (110002, 0.5),
        (200001, 0.5),
        (200002, 0.1),
        (300001, 0),
    ]
}


def test_recorded_reply_is_answered_with_one_request(monkeypatch):
    post = Mock(return_value=reply(EVA_CML))
    monkeypatch.setattr(gqt.requests, "post", post)

    data = run_tool()["data"]

    assert post.call_count == 1
    assert [(r["target_symbol"], r["score"]) for r in data["target_scores"]] == [
        ("ABL1", 0.8634395684036567),
        ("BCR", 0.2774325968833834),
        ("TET2", 0.2279740491043579),
        ("ASXL1", 0.2279740491043579),
    ]
    assert data["target_scores"][0] == {
        "target_symbol": "ABL1",
        "target_id": "ENSG00000097007",
        "datasource": "eva",
        "score": 0.8634395684036567,
    }
    assert data["disease_info"] == {
        "disease_id": "MONDO_0011996",
        "disease_name": "chronic myeloid leukemia",
    }
    assert data["total_targets_with_scores"] == 4
    assert data["total_associated_targets"] == 4461
    assert data["targets_examined"] == 4461
    assert data["scan_complete"] is True
    assert "note" not in data and "coverage_warning" not in data


def test_page_size_does_not_cut_the_answer(serve):
    serve({ensembl(1): {"eva": 0.2}, ensembl(2): {"eva": 0.4}})
    assert run_tool(pageSize=1)["data"]["total_targets_with_scores"] == 2


@pytest.mark.parametrize(
    "datasource, propagate", [("eva", True), ("expression_atlas", False)]
)
def test_evidence_is_propagated_as_open_targets_does_by_default(
    serve, datasource, propagate
):
    server = serve({ensembl(1): {datasource: 0.2}})
    run_tool(datasource)
    (settings,) = server.sent[0]["variables"]["datasources"]
    assert settings["propagate"] is propagate


def test_two_pages_are_enough_up_to_twice_the_page_size(serve):
    server = serve({ensembl(n): {"eva": n / 10} for n in range(6)})
    data = run_tool()["data"]
    assert len(data["target_scores"]) == 6
    assert data["scan_complete"] is True
    assert len(server.sent) == 2


def test_longer_answer_is_complete_despite_equal_scores(serve):
    serve(NINE)
    data = run_tool()["data"]
    assert [r["target_id"] for r in data["target_scores"]] == list(NINE)
    assert data["total_targets_with_scores"] == 9
    assert data["scan_complete"] is True


def test_every_slice_is_asked_for_once(serve):
    server = serve(NINE)
    server.targets = {**NINE, "ENSG99999999999": {"eva": 0.3}}  # in no slice
    data = run_tool()["data"]

    asked = [p for s in server.sent for p in re.findall(r'"(ENSG\d*)"', s["query"])]
    assert asked == gqt._OT_TARGET_ID_SLICES
    # A target no slice covers is reported as missing, not forgotten.
    assert (len(data["target_scores"]), data["total_targets_with_scores"]) == (9, 10)
    assert data["scan_complete"] is False
    assert "9 of the 10" in data["coverage_warning"]


def test_time_budget_keeps_the_strongest_and_says_so(serve, monkeypatch):
    server = serve(NINE)
    clock = iter([0.0, 10.0, 30.0])
    monkeypatch.setattr(gqt.time, "monotonic", lambda: next(clock))

    data = run_tool()["data"]

    assert len(server.sent) == 2
    assert data["truncated"] is True
    assert data["scan_complete"] is False
    assert data["target_scores"][0]["score"] == 0.9
    assert data["total_targets_with_scores"] == 9
    assert data["targets_examined"] == len(data["target_scores"]) < 9
    assert "a missing target scores 0.5 or less" in data["coverage_warning"]
    assert "of 9 scores read" in data["note"]


@pytest.mark.parametrize(
    "failure", [requests.Timeout("slow"), {"errors": [{"message": "too expensive"}]}]
)
def test_failed_follow_up_keeps_what_was_read(serve, failure):
    server = serve(NINE, fail_from=2, failure=failure)
    result = run_tool()
    assert result["status"] == "success"
    assert len(server.sent) == 2
    assert len(result["data"]["target_scores"]) == 3
    assert result["data"]["scan_complete"] is False
    assert "request to Open Targets failed" in result["data"]["coverage_warning"]


def test_failed_first_request_is_an_error(serve):
    serve(NINE, fail_from=1, failure={"errors": [{"message": "down"}]})
    assert run_tool() == {"status": "error", "error": "No data returned from API"}


def test_unknown_disease_is_an_error(serve):
    serve(NINE, fail_from=1, failure={"data": {"disease": None}})
    result = run_tool()
    assert result["status"] == "error"
    assert "no disease for ID 'MONDO_0011996'" in result["error"]


def test_retired_datasource_id_is_remapped(serve):
    """Open Targets keeps no alias for the old name; it just matches nothing."""
    serve({ensembl(1): {"gwas_credible_sets": 0.5}})
    data = run_tool(datasourceId="ot_genetics_portal")["data"]
    assert data["datasource"] == "gwas_credible_sets"
    assert data["total_targets_with_scores"] == 1
    assert "ot_genetics_portal" in data["datasource_rename_note"]


def test_no_scores_reports_available_datasources(serve):
    serve({ensembl(1): {"europepmc": 0.5}, ensembl(2): {"impc": 0.1}})
    data = run_tool(datasourceId="not_a_source")["data"]
    assert data["total_targets_with_scores"] == 0
    assert data["target_scores"] == []
    assert data["scan_complete"] is True
    assert data["available_datasources"] == ["europepmc", "impc"]
    assert "the 2 most strongly associated" in data["note"]


def test_no_scores_survives_a_failed_datasource_lookup(serve):
    serve({ensembl(1): {"impc": 0.1}}, fail_from=2, failure=requests.ConnectionError())
    data = run_tool()["data"]
    assert "available_datasources" not in data
    assert "available_datasources" not in data["note"]


def test_disease_without_any_target(serve):
    server = serve({})
    data = run_tool()["data"]
    assert (data["total_associated_targets"], data["target_scores"]) == (0, [])
    assert len(server.sent) == 1
