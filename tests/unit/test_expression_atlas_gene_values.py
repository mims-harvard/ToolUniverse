"""Expression Atlas gene searches return the gene's own values.

The tools listed every experiment of the species, whatever the gene, and said
the service could not search by gene. The website's own searches can:
/json/baseline_experiments and /json/search/differential_results.
"""

import json
import threading
from unittest.mock import patch

import pytest

from tooluniverse import expression_atlas_tool as gxa

pytestmark = pytest.mark.unit

CATALOGUE = {
    "experiments": [
        {
            "experimentAccession": "E-GTEX-8",
            "rawExperimentType": "RNASEQ_MRNA_BASELINE",
            "experimentDescription": "The Genotype-Tissue Expression project v8",
            "species": "Homo sapiens",
            "numberOfAssays": 17350,
            "experimentalFactors": ["organism part"],
        },
        {
            "experimentAccession": "E-MTAB-9",
            "rawExperimentType": "RNASEQ_MRNA_DIFFERENTIAL",
            "experimentDescription": "Airway cells in asthma",
            "species": "Homo sapiens",
            "numberOfAssays": 10,
        },
    ]
}
BASELINE = {
    "columnHeaders": [{"factorValue": t} for t in ("brain", "liver", "testis")],
    "profiles": {
        "rows": [
            {
                "id": "E-MTAB-4840 - Carnegie Stage 13",
                "name": "HDBR developing brain - Carnegie Stage 13",
                "experimentType": "RNASEQ_MRNA_BASELINE",
                "expressions": [{"value": 3.0}, {}, {}],
                "expressionUnit": "tpms",
            },
            {
                "id": "E-GTEX-8",
                "name": "GTEX - organism part",
                "experimentType": "RNASEQ_MRNA_BASELINE",
                "expressions": [{"value": 2.0}, {"value": 0.0}, {}],
                "expressionUnit": "tpms",
            },
        ]
    },
}


def contrast(accession, fold_change):
    return {
        "experimentAccession": accession,
        "experimentType": "RNASEQ_MRNA_DIFFERENTIAL",
        "experimentName": f"Study {accession}",
        "species": "homo sapiens",
        "bioentityName": "TP53",
        "comparison": "'tumor' vs 'normal'",
        "foldChange": fold_change,
        "pValue": 0.001,
        "regulation": "UP" if fold_change > 0 else "DOWN",
    }


DIFFERENTIAL = {
    "results": [contrast("E-1", 1.2), contrast("E-2", -3.4), contrast("E-1", 2.0)]
}


class Answer:
    def __init__(self, payload, status=200):
        self.payload, self.status_code = payload, status

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise gxa.requests.exceptions.HTTPError(response=self)


@pytest.fixture
def atlas(monkeypatch):
    """The service, knowing one gene: TP53, synonym p53."""
    monkeypatch.setattr(gxa, "_CATALOGUE", gxa._Catalogue())
    monkeypatch.setattr(gxa, "CATALOGUE_EXTRA_WAIT", 5)
    gxa._ROWS.clear()
    asked = []
    failing = set()

    def get(url, params=None, **_):
        path = url.split("/json/")[1]
        asked.append((path, params))
        if path in failing:
            raise gxa.requests.exceptions.ReadTimeout("slow")
        if path == "experiments":
            return Answer(CATALOGUE)
        gene = json.loads(params["geneQuery"])[0]
        known = gene in (
            {"value": "TP53", "category": "symbol"},
            {"value": "p53", "category": "synonym"},
            {"value": "AT3G18780"},
        )
        if path == "baseline_experiments":
            return Answer(BASELINE) if known else Answer({"error": "Missing"}, 400)
        return Answer(DIFFERENTIAL if known else {"results": []})

    def run(operation, **arguments):
        tool = gxa.ExpressionAtlasTool(
            {"name": "x", "fields": {"operation": operation}}
        )
        return tool.run(arguments)

    run.asked, run.failing = asked, failing
    with patch.object(gxa.requests, "get", get):
        yield run


def test_baseline_gives_the_level_of_the_gene_per_tissue(atlas):
    """An unmeasured tissue is absent, a measured zero is kept."""
    result = atlas("get_baseline_expression", gene="TP53")
    assert "below the Atlas cutoff" in result["note"]
    data = result["data"]
    first, second = data["baseline_experiments"]
    assert first["experiment_accession"] == "E-GTEX-8"
    assert first["expression"] == {"brain": 2.0, "liver": 0.0}
    assert first["expression_unit"] == "tpms"
    assert first["num_assays"] == 17350
    assert second["experiment_accession"] == "E-MTAB-4840"
    assert second["expression"] == {"brain": 3.0}
    assert data["total_baseline"] == 2


def test_an_arabidopsis_locus_is_asked_without_a_category(atlas):
    """With any category the baseline search refuses it."""
    result = atlas(
        "get_baseline_expression", gene="AT3G18780", species="arabidopsis thaliana"
    )
    assert result["data"]["total_baseline"] == 2


def test_baseline_values_do_not_need_the_experiment_list(atlas):
    """The slow list of all experiments only adds detail."""
    atlas.failing.add("experiments")
    result = atlas("get_baseline_expression", gene="TP53")
    assert result["data"]["total_baseline"] == 2
    assert result["data"]["baseline_experiments"][0]["num_assays"] is None


def test_an_unknown_gene_does_not_get_the_list_of_all_experiments(atlas):
    """It used to be answered like a real gene."""
    assert atlas("get_baseline_expression", gene="NOSUCH")["status"] == "error"
    data = atlas("search_differential_experiments", gene="NOSUCH")["data"]
    assert data["experiments"] == []
    assert "NOSUCH" in data["warning"]


def test_differential_results_are_grouped_and_strongest_first(atlas):
    """Every contrast keeps its fold change and p-value."""
    data = atlas(
        "search_differential_experiments", gene="TP53", condition="breast cancer"
    )["data"]
    assert [e["experiment_accession"] for e in data["experiments"]] == ["E-2", "E-1"]
    changes = [c["log2_fold_change"] for c in data["experiments"][1]["comparisons"]]
    assert changes == [2.0, 1.2]
    assert data["contrast_count"] == 3
    # The catalogue download is started first and carries no params, so find
    # the gene search itself rather than taking the first request.
    search = next(
        params
        for path, params in atlas.asked
        if path == "search/differential_results" and params
    )
    assert json.loads(search["conditionQuery"]) == [{"value": "breast cancer"}]


def test_a_gene_synonym_is_found(atlas):
    """p53 is no symbol; the row names the gene that was found."""
    data = atlas("search_differential_experiments", gene="p53")["data"]
    assert data["experiments"][0]["comparisons"][0]["gene"] == "TP53"


def test_the_next_page_does_not_search_again(atlas):
    """A gene search takes up to a minute."""
    first = atlas("search_differential_experiments", gene="TP53", limit=1)["data"]
    asked = len(atlas.asked)
    second = atlas(
        "search_differential_experiments",
        gene="TP53",
        limit=1,
        offset=first["next_offset"],
    )["data"]
    assert second["experiments"][0]["experiment_accession"] == "E-1"
    assert len(atlas.asked) == asked


def test_a_condition_alone_searches_the_descriptions(atlas):
    """That search needs no gene and keeps its fields."""
    data = atlas("search_differential_experiments", condition="Asthma")["data"]
    assert [e["experiment_accession"] for e in data["experiments"]] == ["E-MTAB-9"]
    assert "warning" not in data
    data = atlas("search_experiments", condition="tissue")["data"]
    assert [e["experiment_accession"] for e in data["experiments"]] == ["E-GTEX-8"]


def test_experiments_of_a_gene_come_from_both_searches(atlas):
    """A failed half is reported and the other half still arrives."""
    data = atlas("search_experiments", gene="TP53")["data"]
    kinds = {e["experiment_accession"]: e["gene_data"] for e in data["experiments"]}
    assert kinds == {
        "E-1": "differential",
        "E-2": "differential",
        "E-GTEX-8": "baseline",
        "E-MTAB-4840": "baseline",
    }
    assert data["gene_specific_count"] == 4
    atlas.failing.add("baseline_experiments")
    gxa._ROWS.clear()
    data = atlas("search_experiments", gene="TP53")["data"]
    assert data["total_count"] == 2
    assert data["warning"].startswith("INCOMPLETE")


def test_a_slow_experiment_list_keeps_downloading_for_the_next_call(monkeypatch):
    """The list is fetched once, also when the first caller stops waiting."""
    monkeypatch.setattr(gxa, "_CATALOGUE", gxa._Catalogue())
    monkeypatch.setattr(gxa, "CATALOGUE_WAIT", 0.05)
    release, calls = threading.Event(), []

    def get(url, **_):
        calls.append(url)
        release.wait(10)
        return Answer(CATALOGUE)

    tool = gxa.ExpressionAtlasTool(
        {"name": "x", "fields": {"operation": "search_experiments"}}
    )
    with patch.object(gxa.requests, "get", get):
        first = tool.run({"condition": "asthma"})
        assert first["status"] == "error" and "still downloading" in first["error"]
        release.set()
        monkeypatch.setattr(gxa, "CATALOGUE_WAIT", 10)
        second = tool.run({"condition": "asthma"})
        tool.run({"condition": "tissue"})
    assert second["data"]["total_count"] == 1
    assert len(calls) == 1
